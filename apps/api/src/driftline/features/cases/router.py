"""``/api/v1/cases``: the cases the agent opened, each one's timeline, and decisions.

Writes need a guest session and its CSRF token (``driftline.core.sessions``).
Nobody signs in, so the role is the one the console says it acts as, and the
policy is enforced for that role whatever the page showed.
"""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Path, Query, Request
from pydantic import BaseModel, Field

from driftline.agents.runner import Agent
from driftline.cases.tables import Case
from driftline.core.db import DatabaseNotConfiguredError, Session
from driftline.core.sessions import Visitor, writing_visitor
from driftline.core.settings import Settings
from driftline.features.cases.service import (
    DecisionInput,
    Detail,
    StateGroup,
    case_detail,
    case_metrics,
    claim_live_run,
    list_cases,
    record_decision,
)
from driftline.sim import current

router = APIRouter(prefix="/api/v1/cases", tags=["cases"])
CaseId = Annotated[str, Path(min_length=1, max_length=36)]


class CaseSummary(BaseModel):
    id: str
    order_id: str
    kind: str
    severity: str
    state: str
    opened_at: datetime
    """Dataset local time, as are ``waiting_since`` and ``decided_at``."""
    review_day: date | None
    p_late: float | None
    model_version: str | None
    required_role: str | None
    waiting_since: datetime | None
    blocked_reason: str | None
    note: str | None


class CaseList(BaseModel):
    epoch: int
    dataset_time: datetime
    total: int
    items: list[CaseSummary]


class Step(BaseModel):
    id: int
    node: str
    kind: str
    name: str
    status: str
    started_at: datetime
    latency_ms: float
    detail: dict[str, Any]
    model: str | None
    input_tokens: int | None
    output_tokens: int | None
    thinking_tokens: int | None
    estimated_cost_usd: float | None
    prompt_version: str | None
    replayed: bool | None
    trace_id: str | None


class ProposalOut(BaseModel):
    position: int
    title: str
    rationale: str
    actions: list[dict[str, Any]]
    cost: Decimal
    approver: str | None
    problems: list[str]
    recommended: bool


class DecisionOut(BaseModel):
    action: str
    actor_role: str | None
    proposal_position: int | None
    actions: list[dict[str, Any]] | None
    reason: str | None
    decided_at: datetime


class ActionOut(BaseModel):
    kind: str
    payload: dict[str, Any]
    idempotency_key: str
    status: str
    attempts: int
    error: str | None


class EffectOut(BaseModel):
    kind: str
    system: str
    idempotency_key: str
    at: datetime


class Totals(BaseModel):
    model_calls: int
    input_tokens: int
    output_tokens: int
    estimated_cost_usd: float
    """At published prices; the free tier this demo runs on bills nothing."""


class CaseDetail(BaseModel):
    case: CaseSummary
    promised_end: datetime
    customer_state: str
    seller_state: str
    category: str
    total_price: float | None
    steps: list[Step]
    proposals: list[ProposalOut]
    decisions: list[DecisionOut]
    actions: list[ActionOut]
    effects: list[EffectOut]
    totals: Totals


class CaseMetrics(BaseModel):
    epoch: int
    model_mode: str
    cases_investigated: int
    cases_proposed: int
    cases_blocked: int
    median_seconds_to_proposal: float | None
    """Wall time from triage to the policy check, over cases that reached one."""
    p90_seconds_to_proposal: float | None
    model_calls: int
    model_calls_replayed: int
    """Answered from a recording: free, and not counted against the budget."""
    provider_calls_last_24h: int
    provider_calls_per_day: int
    """The daily budget; the free tier's own quota is higher."""
    estimated_cost_usd: float
    """At published prices; the free tier bills nothing."""
    cost_per_case_usd: float | None
    input_tokens: int
    output_tokens: int
    decisions: dict[str, int]
    share_approved_unedited: float | None
    """Approvals as a share of the approvals, edits and rejections people made."""


class DecisionBody(BaseModel):
    role: Literal["coordinator", "manager"]
    action: Literal["approve", "edit", "reject"]
    position: int | None = Field(default=None, ge=0, le=9)
    actions: list[dict[str, Any]] | None = Field(default=None, max_length=8)
    reason: str | None = Field(default=None, max_length=2000)


def _summary(case: Case) -> CaseSummary:
    return CaseSummary(
        id=case.id,
        order_id=case.order_id,
        kind=case.kind,
        severity=case.severity,
        state=case.state,
        opened_at=case.opened_at,
        review_day=case.review_day,
        p_late=case.p_late,
        model_version=case.model_version,
        required_role=case.required_role,
        waiting_since=case.waiting_since,
        blocked_reason=case.blocked_reason,
        note=case.note,
    )


def _detail(d: Detail) -> CaseDetail:
    calls = [s for s in d.steps if s.kind == "model" and s.model is not None]
    return CaseDetail(
        case=_summary(d.case),
        promised_end=d.shipment.promised_end,
        customer_state=d.shipment.customer_state,
        seller_state=d.shipment.seller_state,
        category=d.shipment.category,
        total_price=d.shipment.total_price,
        steps=[Step.model_validate(s, from_attributes=True) for s in d.steps],
        proposals=[ProposalOut.model_validate(p, from_attributes=True) for p in d.proposals],
        decisions=[DecisionOut.model_validate(x, from_attributes=True) for x in d.decisions],
        actions=[ActionOut.model_validate(a, from_attributes=True) for a in d.actions],
        effects=[
            EffectOut(kind=e.kind, system=e.system, idempotency_key=e.idempotency_key, at=e.at)
            for e in d.effects
        ],
        totals=Totals(
            model_calls=len(calls),
            input_tokens=sum(s.input_tokens or 0 for s in calls),
            output_tokens=sum((s.output_tokens or 0) + (s.thinking_tokens or 0) for s in calls),
            estimated_cost_usd=round(sum(s.estimated_cost_usd or 0 for s in calls), 6),
        ),
    )


def _agent(request: Request) -> Agent:
    agent: Agent | None = request.app.state.agent
    if agent is None:
        raise DatabaseNotConfiguredError("This deployment has no database configured.")
    return agent


@router.get("")
async def cases(
    session: Session,
    state: StateGroup = "all",
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> CaseList:
    position = await current(session)
    if position is None:
        return CaseList(epoch=0, dataset_time=datetime(1970, 1, 1), total=0, items=[])
    epoch, now = position
    total, rows = await list_cases(session, epoch, state, limit)
    return CaseList(epoch=epoch, dataset_time=now, total=total, items=[_summary(c) for c in rows])


@router.get("/metrics")
async def metrics(request: Request, session: Session) -> CaseMetrics:
    settings: Settings = request.app.state.settings
    position = await current(session)
    epoch = position[0] if position else 0
    m = await case_metrics(session, epoch, datetime.now(UTC))
    decided = sum(m.decisions.get(a, 0) for a in ("approve", "edit", "reject"))
    return CaseMetrics(
        epoch=epoch,
        model_mode=settings.model_mode,
        cases_investigated=m.cases_investigated,
        cases_proposed=m.cases_proposed,
        cases_blocked=m.cases_blocked,
        median_seconds_to_proposal=m.median_seconds_to_proposal,
        p90_seconds_to_proposal=m.p90_seconds_to_proposal,
        model_calls=m.model_calls,
        model_calls_replayed=m.model_calls_replayed,
        provider_calls_last_24h=m.provider_calls_last_24h,
        provider_calls_per_day=settings.model_calls_per_day,
        estimated_cost_usd=m.estimated_cost_usd,
        cost_per_case_usd=(
            round(m.estimated_cost_usd / m.cases_investigated, 6) if m.cases_investigated else None
        ),
        input_tokens=m.input_tokens,
        output_tokens=m.output_tokens,
        decisions=m.decisions,
        share_approved_unedited=(
            round(m.decisions.get("approve", 0) / decided, 4) if decided else None
        ),
    )


@router.get("/{case_id}")
async def case(session: Session, case_id: CaseId) -> CaseDetail:
    return _detail(await case_detail(session, case_id))


Writer = Annotated[Visitor, Depends(writing_visitor)]
"""Declared first in each write, so a request without its token is refused before anything else."""


@router.post("/{case_id}/run")
async def run_now(
    visitor: Writer, request: Request, session: Session, case_id: CaseId
) -> CaseDetail:
    """Start the agent on an unstarted case now, within the visitor's daily limit."""
    agent = _agent(request)
    settings: Settings = request.app.state.settings
    await claim_live_run(
        session, case_id, visitor.id, datetime.now(UTC), settings.live_runs_per_visitor
    )
    await agent.run(case_id)
    session.expire_all()
    return _detail(await case_detail(session, case_id))


@router.post("/{case_id}/decision")
async def decide(
    visitor: Writer, request: Request, session: Session, case_id: CaseId, body: DecisionBody
) -> CaseDetail:
    agent = _agent(request)
    settings: Settings = request.app.state.settings
    position = await current(session)
    if position is None:  # pragma: no cover - a case exists only once the clock runs
        raise RuntimeError("the clock has not started")
    wall = datetime.now(UTC)
    decision_id = await record_decision(
        session,
        case_id,
        DecisionInput(body.role, body.action, body.position, body.actions, body.reason, visitor.id),
        agent.policy,
        now=position[1],
        wall=wall,
        lease_cutoff=wall - timedelta(seconds=settings.agent_lease_seconds),
    )
    await agent.run(case_id, decision_id)
    session.expire_all()
    return _detail(await case_detail(session, case_id))
