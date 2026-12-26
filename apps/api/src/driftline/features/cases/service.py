"""Reading cases, and writing a person's decision on one.

``record_decision`` is the gate between a person and the outside world. It runs
in one transaction with the case row locked, and it checks everything again
whatever the console showed: the case is still waiting, nobody else decided
first, the role may decide this case, and the option, after any edit, passes the
policy check and is within the role's limit. Only then does it write the
decision, with ``resume_with`` and a lease, so the runner delivers it even if
this process dies before the graph resumes.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Literal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from driftline.agents.policy import Context, Policy, Role
from driftline.agents.review import WAITING, Attempt, Refusal, review
from driftline.cases.tables import (
    OPEN_STATES,
    ActionRecord,
    Case,
    CaseStep,
    Decision,
    GuestRun,
    Proposal,
)
from driftline.core.errors import AppError
from driftline.events.tables import Shipment
from driftline.sim.outside import Effect, effects

StateGroup = Literal["open", "waiting", "closed", "all"]


class CaseNotFoundError(AppError):
    status_code = 404
    code = "not_found"


class DecisionConflictError(AppError):
    status_code = 409
    code = "conflict"


class DecisionForbiddenError(AppError):
    status_code = 403
    code = "forbidden"


class InvalidDecisionError(AppError):
    status_code = 422
    code = "invalid_decision"


class RunLimitError(AppError):
    status_code = 429
    code = "run_limit"


_REFUSALS: dict[str, type[AppError]] = {
    "conflict": DecisionConflictError,
    "forbidden": DecisionForbiddenError,
    "invalid": InvalidDecisionError,
}


@dataclass(frozen=True)
class Detail:
    case: Case
    shipment: Shipment
    steps: list[CaseStep]
    proposals: list[Proposal]
    decisions: list[Decision]
    actions: list[ActionRecord]
    effects: list[Effect]


async def list_cases(
    session: AsyncSession, epoch: int, group: StateGroup, limit: int
) -> tuple[int, list[Case]]:
    where: list[Any] = [Case.epoch == epoch]
    if group == "open":
        where.append(Case.state.in_(OPEN_STATES))
    elif group == "waiting":
        where.append(Case.state.in_(WAITING))
    elif group == "closed":
        where.append(Case.state.not_in(OPEN_STATES))
    total = len((await session.execute(select(Case.id).where(*where))).all())
    rows = (
        await session.execute(
            select(Case).where(*where).order_by(Case.opened_at.desc(), Case.id).limit(limit)
        )
    ).scalars()
    return total, list(rows)


async def case_detail(session: AsyncSession, case_id: str) -> Detail:
    found = (
        await session.execute(
            select(Case, Shipment)
            .join(
                Shipment,
                (Shipment.epoch == Case.epoch) & (Shipment.order_id == Case.order_id),
            )
            .where(Case.id == case_id)
        )
    ).first()
    if found is None:
        raise CaseNotFoundError("No such case.")
    case, shipment = found

    async def rows(model: Any, *order: Any) -> list[Any]:
        result = await session.execute(
            select(model).where(model.case_id == case_id).order_by(*order)
        )
        return list(result.scalars())

    return Detail(
        case=case,
        shipment=shipment,
        steps=await rows(CaseStep, CaseStep.id),
        proposals=await rows(Proposal, Proposal.position),
        decisions=await rows(Decision, Decision.id),
        actions=await rows(ActionRecord, ActionRecord.id),
        effects=await effects(session, case.epoch, case.order_id),
    )


@dataclass(frozen=True)
class DecisionInput:
    role: Role
    action: Literal["approve", "edit", "reject"]
    position: int | None
    actions: list[dict[str, Any]] | None
    reason: str | None
    visitor_id: str | None = None


async def record_decision(
    session: AsyncSession,
    case_id: str,
    decision: DecisionInput,
    policy: Policy,
    now: datetime,
    wall: datetime,
    lease_cutoff: datetime,
) -> int:
    """Validate and write a decision; returns its id. The caller then resumes the graph."""
    case = (
        await session.execute(select(Case).where(Case.id == case_id).with_for_update())
    ).scalar_one_or_none()
    if case is None:
        raise CaseNotFoundError("No such case.")
    leased = case.leased_at is not None and case.leased_at >= lease_cutoff
    if leased and case.state in WAITING and case.resume_with is None:
        raise DecisionConflictError("The agent is working on this case.", {"state": case.state})
    proposals = (
        await session.execute(select(Proposal).where(Proposal.case_id == case_id))
    ).scalars()
    promised_end = (
        await session.execute(
            select(Shipment.promised_end).where(
                Shipment.epoch == case.epoch, Shipment.order_id == case.order_id
            )
        )
    ).scalar_one()
    try:
        approved = review(
            Attempt(
                decision.action, decision.role, decision.position, decision.actions, decision.reason
            ),
            state=case.state,
            pending=case.resume_with is not None,
            proposals={p.position: p.actions for p in proposals},
            policy=policy,
            context=Context(now=now, promised_end=promised_end, order_id=case.order_id),
        )
    except Refusal as refusal:
        raise _REFUSALS[refusal.kind](refusal.message, dict(refusal.details)) from None
    reason = (decision.reason or "").strip()

    row = Decision(
        case_id=case_id,
        action=decision.action,
        actor_role=decision.role,
        proposal_position=None if decision.action == "reject" else decision.position,
        actions=approved,
        reason=reason or None,
        decided_at=now,
        visitor_id=decision.visitor_id,
    )
    session.add(row)
    await session.flush()
    case.resume_with = row.id
    case.leased_at = wall
    await session.commit()
    return row.id


@dataclass(frozen=True)
class Metrics:
    cases_investigated: int
    cases_proposed: int
    cases_blocked: int
    median_seconds_to_proposal: float | None
    p90_seconds_to_proposal: float | None
    model_calls: int
    model_calls_replayed: int
    provider_calls_last_24h: int
    input_tokens: int
    output_tokens: int
    estimated_cost_usd: float
    decisions: dict[str, int]


def _quantile(values: list[float], q: float) -> float | None:
    """The nearest-rank quantile: an observed value, never an interpolated one."""
    if not values:
        return None
    ordered = sorted(values)
    return round(ordered[max(0, min(len(ordered) - 1, int(q * len(ordered) + 0.5) - 1))], 3)


async def case_metrics(session: AsyncSession, epoch: int, wall: datetime) -> Metrics:
    """What the agent cost and how people received it, for one replay epoch.

    Time to proposal is wall time from the triage step to the policy check: how
    long a person waits for options once the agent picks a case up. Model calls
    answered from a recording are counted apart; they cost nothing.
    """
    in_epoch = CaseStep.case_id.in_(select(Case.id).where(Case.epoch == epoch))
    first = (
        select(CaseStep.case_id, CaseStep.node, func.min(CaseStep.started_at).label("at"))
        .where(in_epoch, CaseStep.node.in_(("triage", "policy_check")), CaseStep.kind != "model")
        .group_by(CaseStep.case_id, CaseStep.node)
    )
    starts: dict[str, dict[str, datetime]] = {}
    for row in await session.execute(first):
        starts.setdefault(row.case_id, {})[row.node] = row.at
    waits = [
        (s["policy_check"] - s["triage"]).total_seconds()
        for s in starts.values()
        if "triage" in s and "policy_check" in s
    ]
    model = (
        await session.execute(
            select(
                func.count(),
                func.count().filter(CaseStep.replayed.is_(True)),
                func.count().filter(
                    CaseStep.replayed.is_(False), CaseStep.started_at >= wall - timedelta(hours=24)
                ),
                func.coalesce(func.sum(CaseStep.input_tokens), 0),
                func.coalesce(
                    func.sum(
                        func.coalesce(CaseStep.output_tokens, 0)
                        + func.coalesce(CaseStep.thinking_tokens, 0)
                    ),
                    0,
                ),
                func.coalesce(func.sum(CaseStep.estimated_cost_usd), 0.0),
            ).where(in_epoch, CaseStep.kind == "model", CaseStep.model.is_not(None))
        )
    ).one()
    decisions = {
        row.action: int(row.n)
        for row in await session.execute(
            select(Decision.action, func.count().label("n"))
            .join(Case, Case.id == Decision.case_id)
            .where(Case.epoch == epoch)
            .group_by(Decision.action)
        )
    }
    blocked = await session.scalar(
        select(func.count()).where(Case.epoch == epoch, Case.blocked_reason.is_not(None))
    )
    return Metrics(
        cases_investigated=sum("triage" in s for s in starts.values()),
        cases_proposed=len(waits),
        cases_blocked=int(blocked or 0),
        median_seconds_to_proposal=_quantile(waits, 0.5),
        p90_seconds_to_proposal=_quantile(waits, 0.9),
        model_calls=int(model[0]),
        model_calls_replayed=int(model[1]),
        provider_calls_last_24h=int(model[2]),
        input_tokens=int(model[3]),
        output_tokens=int(model[4]),
        estimated_cost_usd=round(float(model[5]), 6),
        decisions=decisions,
    )


DAY = timedelta(hours=24)


async def live_runs_used(session: AsyncSession, visitor_id: str, wall: datetime) -> list[datetime]:
    """When the visitor started each live run in the last 24 hours, oldest first."""
    rows = await session.execute(
        select(GuestRun.started_at)
        .where(GuestRun.visitor_id == visitor_id, GuestRun.started_at > wall - DAY)
        .order_by(GuestRun.started_at)
    )
    return list(rows.scalars())


async def claim_live_run(
    session: AsyncSession, case_id: str, visitor_id: str, wall: datetime, limit: int
) -> None:
    """Let a visitor start the agent on a case now: only an unstarted case, within their limit.

    The case row is locked and leased in the same transaction that counts the
    run, so two visitors (or a visitor and the scheduler) cannot start it twice.
    The caller then runs the agent, which releases the lease.
    """
    case = (
        await session.execute(select(Case).where(Case.id == case_id).with_for_update())
    ).scalar_one_or_none()
    if case is None:
        raise CaseNotFoundError("No such case.")
    if case.state != "opened" or case.leased_at is not None or case.blocked_reason is not None:
        raise DecisionConflictError(
            "The agent has already started on this case.", {"state": case.state}
        )
    used = await live_runs_used(session, visitor_id, wall)
    if len(used) >= limit:
        again = used[0] + DAY if used else wall + DAY
        raise RunLimitError(
            f"You have started {limit} cases in the last 24 hours, the most a visitor may.",
            {"limit": limit, "next_run_at": again.isoformat()},
        )
    session.add(GuestRun(visitor_id=visitor_id, case_id=case_id, started_at=wall))
    case.leased_at = wall
    await session.commit()
