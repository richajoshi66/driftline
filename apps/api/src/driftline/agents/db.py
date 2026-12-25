"""The graph's ports, backed by PostgreSQL and the simulated outside world.

Each call opens its own short transaction. The graph runs outside any request's
transaction, and a step that has been written stays written whatever happens to
the steps after it.
"""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any, cast

from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from driftline.agents.budget import Spent
from driftline.agents.memory import Past, Profile, recall
from driftline.agents.ports import (
    CaseFacts,
    Decided,
    ReadTool,
    StepKind,
    StepStatus,
    ToolFailedError,
    ToolTimeoutError,
)
from driftline.ai import Reply
from driftline.cases.tables import ActionRecord, Case, CaseStep, Decision, Proposal
from driftline.core.tracing import current_trace_id
from driftline.events.tables import Outbox, RiskScore, Shipment, ShipmentEvent
from driftline.sim import current, outside
from driftline.sim.carrier import CarrierError, CarrierTimeoutError, Faults, carrier_status

SELLER = (
    "seller_known_90d",
    "seller_late_rate_90d",
    "seller_orders_30d",
    "seller_handover_days_60d",
)
ROUTE = (
    "distance_km",
    "same_state",
    "lane_late_rate_90d",
    "dest_late_rate_30d",
    "global_late_rate_14d",
    "global_handover_hours_7d",
    "global_transit_days_14d",
    "global_orders_7d",
)

Sessions = async_sessionmaker[AsyncSession]


class DbStore:
    def __init__(self, sessions: Sessions) -> None:
        self._sessions = sessions

    async def load(self, case_id: str) -> CaseFacts:
        async with self._sessions() as session:
            case, shipment = (
                await session.execute(
                    select(Case, Shipment)
                    .join(
                        Shipment,
                        (Shipment.epoch == Case.epoch) & (Shipment.order_id == Case.order_id),
                    )
                    .where(Case.id == case_id)
                )
            ).one()
            # The latest score known when the case opened.
            score = (
                await session.execute(
                    select(RiskScore)
                    .where(
                        RiskScore.epoch == case.epoch,
                        RiskScore.order_id == case.order_id,
                        RiskScore.scored_at <= case.opened_at,
                    )
                    .order_by(RiskScore.event_seq.desc())
                    .limit(1)
                )
            ).scalar_one_or_none()
            status = await _status_at(session, case.epoch, case.order_id, case.opened_at)
            return CaseFacts(
                case_id=case.id,
                epoch=case.epoch,
                order_id=case.order_id,
                kind=case.kind,
                severity=case.severity,
                state=case.state,
                opened_at=case.opened_at,
                promised_end=shipment.promised_end,
                status=status,
                p_late=score.p_late if score else None,
                moment=score.moment if score else None,
                model_version=score.model_version if score else None,
                late_by_rule=case.kind == "late_handover",
                promise_passed=shipment.promised_end <= case.opened_at,
                customer_state=shipment.customer_state,
                seller_state=shipment.seller_state,
                category=shipment.category,
                total_price=shipment.total_price,
                top_factors=score.top_factors if score else [],
            )

    async def now(self) -> datetime:
        async with self._sessions() as session:
            position = await current(session)
        if position is None:
            raise RuntimeError("the replay has not started")
        return position[1]

    async def delivered_by(self, case: CaseFacts, at: datetime) -> bool:
        async with self._sessions() as session:
            found = await session.scalar(
                select(ShipmentEvent.id)
                .where(
                    ShipmentEvent.epoch == case.epoch,
                    ShipmentEvent.order_id == case.order_id,
                    ShipmentEvent.kind == "delivered",
                    ShipmentEvent.occurred_at <= at,
                )
                .limit(1)
            )
        return found is not None

    async def set_state(self, case_id: str, state: str, **fields: Any) -> None:
        async with self._sessions() as session:
            row = (
                await session.execute(
                    update(Case)
                    .where(Case.id == case_id)
                    .values(state=state, **fields)
                    .returning(Case.epoch, Case.order_id)
                )
            ).one()
            session.add(
                Outbox(
                    epoch=row.epoch,
                    kind="case.updated",
                    payload={"case_id": case_id, "order_id": row.order_id, "state": state},
                )
            )
            await session.commit()

    async def save_proposals(self, case_id: str, options: list[dict[str, Any]]) -> None:
        async with self._sessions() as session:
            await session.execute(delete(Proposal).where(Proposal.case_id == case_id))
            session.add_all(
                Proposal(
                    case_id=case_id,
                    position=i,
                    title=o["title"],
                    rationale=o["rationale"],
                    actions=o["actions"],
                    cost=o["cost"],
                    approver=o["approver"],
                    problems=o["problems"],
                    recommended=o["recommended"],
                )
                for i, o in enumerate(options)
            )
            await session.commit()

    async def decision(self, decision_id: int) -> Decided:
        async with self._sessions() as session:
            d = await session.get_one(Decision, decision_id)
            return Decided(
                action=cast(Any, d.action),
                role=d.actor_role,
                position=d.proposal_position,
                actions=d.actions,
                reason=d.reason,
                decided_at=d.decided_at,
            )

    async def begin_action(self, case_id: str, kind: str, payload: dict[str, Any], key: str) -> str:
        async with self._sessions() as session:
            await session.execute(
                insert(ActionRecord)
                .values(case_id=case_id, kind=kind, payload=payload, idempotency_key=key)
                .on_conflict_do_nothing(index_elements=["idempotency_key"])
            )
            status = (
                await session.execute(
                    update(ActionRecord)
                    .where(ActionRecord.idempotency_key == key)
                    .values(attempts=ActionRecord.attempts + 1)
                    .returning(ActionRecord.status)
                )
            ).scalar_one()
            await session.commit()
            return status

    async def finish_action(self, key: str, error: str | None) -> None:
        async with self._sessions() as session:
            await session.execute(
                update(ActionRecord)
                .where(ActionRecord.idempotency_key == key)
                .values(status="failed" if error else "done", error=error)
            )
            await session.commit()


async def _status_at(session: AsyncSession, epoch: int, order_id: str, at: datetime) -> str:
    kinds = (
        await session.execute(
            select(ShipmentEvent.kind).where(
                ShipmentEvent.epoch == epoch,
                ShipmentEvent.order_id == order_id,
                ShipmentEvent.occurred_at <= at,
            )
        )
    ).scalars()
    seen = set(kinds)
    for status in ("delivered", "handed_to_carrier", "approved"):
        if status in seen:
            return status
    return "ordered"


class DbToolbox:
    def __init__(self, sessions: Sessions, faults: Faults) -> None:
        self._sessions = sessions
        self._faults = faults

    async def read(self, tool: ReadTool, case: CaseFacts, attempt: int) -> dict[str, Any]:
        async with self._sessions() as session:
            if tool == "get_carrier_status":
                try:
                    status = await carrier_status(
                        session, case.epoch, case.order_id, case.opened_at, self._faults, attempt
                    )
                except CarrierTimeoutError as timeout:
                    raise ToolTimeoutError(str(timeout)) from None
                except CarrierError as error:
                    raise ToolFailedError(str(error)) from None
                return status.as_dict()
            if tool == "get_order":
                return await self._order(session, case)
            if tool == "find_similar_cases":
                return {"cases": await _similar(session, case)}
            features = await self._features(session, case)
            names = SELLER if tool == "get_seller_history" else ROUTE
            return {name: features.get(name) for name in names}

    async def _features(self, session: AsyncSession, case: CaseFacts) -> dict[str, Any]:
        found = (
            await session.execute(
                select(RiskScore.features)
                .where(
                    RiskScore.epoch == case.epoch,
                    RiskScore.order_id == case.order_id,
                    RiskScore.scored_at <= case.opened_at,
                )
                .order_by(RiskScore.event_seq.desc())
                .limit(1)
            )
        ).scalar()
        return found or {}

    async def _order(self, session: AsyncSession, case: CaseFacts) -> dict[str, Any]:
        events = (
            await session.execute(
                select(ShipmentEvent.kind, ShipmentEvent.occurred_at)
                .where(
                    ShipmentEvent.epoch == case.epoch,
                    ShipmentEvent.order_id == case.order_id,
                    ShipmentEvent.occurred_at <= case.opened_at,
                )
                .order_by(ShipmentEvent.seq)
            )
        ).all()
        return {
            "status": case.status,
            "promised_end_of_day": case.promised_end.isoformat(),
            "events": [{"kind": e.kind, "at": e.occurred_at.isoformat()} for e in events],
            "category": case.category,
            "total_price_brl": case.total_price,
        }

    async def perform(
        self, case: CaseFacts, kind: str, payload: dict[str, Any], key: str, at: datetime
    ) -> bool:
        async with self._sessions() as session:
            done = await outside.perform(
                session,
                epoch=case.epoch,
                order_id=case.order_id,
                kind=kind,
                payload=payload,
                key=key,
                at=at,
            )
            await session.commit()
            return done

    async def effects(self, case: CaseFacts) -> list[dict[str, Any]]:
        async with self._sessions() as session:
            found = await outside.effects(session, case.epoch, case.order_id)
        return [{"kind": e.kind, "key": e.idempotency_key, "payload": e.payload} for e in found]


class DbJournal:
    def __init__(
        self, sessions: Sessions, clock: Callable[[], datetime] = lambda: datetime.now(UTC)
    ) -> None:
        self._sessions = sessions
        self._clock = clock

    async def step(
        self,
        case_id: str,
        node: str,
        kind: StepKind,
        name: str,
        status: StepStatus,
        latency_ms: float,
        detail: dict[str, Any],
        reply: Reply | None = None,
    ) -> None:
        usage = reply.response.usage if reply else None
        async with self._sessions() as session:
            session.add(
                CaseStep(
                    case_id=case_id,
                    node=node,
                    kind=kind,
                    name=name,
                    status=status,
                    started_at=self._clock(),
                    latency_ms=round(latency_ms, 1),
                    detail=detail,
                    model=reply.response.provider_model if reply else None,
                    input_tokens=usage.input_tokens if usage else None,
                    output_tokens=usage.output_tokens if usage else None,
                    thinking_tokens=usage.thinking_tokens if usage else None,
                    estimated_cost_usd=reply.estimated_cost_usd if reply else None,
                    prompt_version=reply.prompt_version if reply else None,
                    replayed=reply.response.replayed if reply else None,
                    trace_id=current_trace_id(),
                )
            )
            await session.commit()


CANDIDATES = 200
"""How many of the most recent earlier decisions case memory scores."""


async def _similar(session: AsyncSession, case: CaseFacts, limit: int = 3) -> list[dict[str, Any]]:
    """What people decided on similar cases before this one opened, and why: a
    reviewer's rejection reason reaches the next planner.

    Similarity is structured (``driftline.agents.memory``): trigger, lane,
    destination, category and risk score. Only decisions made before this case
    opened, in dataset time, are candidates: the agent cannot learn from the
    future either. The newest ``CANDIDATES`` are scored, which bounds the cost.
    """
    rows = (
        await session.execute(
            select(
                Case.kind,
                Case.state,
                Case.p_late,
                Decision.action,
                Decision.reason,
                Decision.actions,
                Decision.decided_at,
                Shipment.seller_state,
                Shipment.customer_state,
                Shipment.category,
            )
            .join(Decision, Decision.case_id == Case.id)
            .join(
                Shipment,
                (Shipment.epoch == Case.epoch) & (Shipment.order_id == Case.order_id),
            )
            .where(
                Case.epoch == case.epoch,
                Case.id != case.case_id,
                Decision.action.in_(("approve", "edit", "reject")),
                Decision.decided_at < case.opened_at,
            )
            .order_by(Decision.decided_at.desc(), Decision.id.desc())
            .limit(CANDIDATES)
        )
    ).all()
    pasts = [
        Past(
            profile=Profile(r.kind, r.seller_state, r.customer_state, r.category, r.p_late),
            decided_at=r.decided_at,
            decision=r.action,
            reason=r.reason,
            actions=[str(a.get("kind")) for a in r.actions or []],
            final_state=r.state,
        )
        for r in rows
    ]
    profile = Profile(case.kind, case.seller_state, case.customer_state, case.category, case.p_late)
    return recall(profile, pasts, limit)


def model_calls_since(sessions: Sessions, window: timedelta = timedelta(hours=24)) -> Spent:
    """Count the model steps a provider answered (not a recording) within the window."""

    async def spent() -> int:
        since = datetime.now(UTC) - window
        async with sessions() as session:
            count = await session.scalar(
                select(func.count()).where(
                    CaseStep.kind == "model",
                    CaseStep.replayed.is_(False),
                    CaseStep.started_at >= since,
                )
            )
        return int(count or 0)

    return spent
