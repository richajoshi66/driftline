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
from datetime import datetime
from typing import Any, Literal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from driftline.agents.policy import Context, Policy, Role
from driftline.agents.review import WAITING, Attempt, Refusal, review
from driftline.cases.tables import (
    OPEN_STATES,
    ActionRecord,
    Case,
    CaseStep,
    Decision,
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
    )
    session.add(row)
    await session.flush()
    case.resume_with = row.id
    case.leased_at = wall
    await session.commit()
    return row.id
