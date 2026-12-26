"""Cases: what the agent investigated, proposed and did, and what a person decided.

A case belongs to one shipment in one epoch, and goes when the replay loops.
Dataset times (``opened_at``, ``waiting_since``, ``decided_at``) are naive local
times like the event log's; wall times (``started_at``, ``created_at``) carry a
zone, because they measure the system, not the world.
"""

from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from driftline.core.db import Base

CASE_KINDS = ("at_risk", "missed_promise", "late_handover")
"""Why a case opened: the daily review list, a promised day that ended undelivered,
or a handover after the promised day."""
SEVERITIES = ("low", "medium", "high")
CASE_STATES = (
    "opened",
    "investigating",
    "awaiting_approval",
    "escalated",
    "executing",
    "resolved",
    "rejected",
    "failed",
    "closed_no_action",
)
OPEN_STATES = ("opened", "investigating", "awaiting_approval", "escalated", "executing")
STEP_KINDS = ("node", "tool", "model", "policy", "decision")
STEP_STATUSES = ("ok", "error", "timeout", "skipped")
DECISION_ACTIONS = ("approve", "edit", "reject", "timeout")
ROLES = ("coordinator", "manager")
ACTION_STATUSES = ("pending", "done", "failed")


def _in(values: tuple[str, ...]) -> str:
    return ", ".join(f"'{v}'" for v in values)


def _shipment(table: str) -> ForeignKeyConstraint:
    return ForeignKeyConstraint(
        ["epoch", "order_id"],
        ["shipments.epoch", "shipments.order_id"],
        ondelete="CASCADE",
        name=f"fk_{table}_shipment",
    )


class Case(Base):
    __tablename__ = "cases"
    __table_args__ = (
        _shipment("cases"),
        UniqueConstraint("epoch", "order_id", name="uq_cases_epoch_order"),
        CheckConstraint(f"kind IN ({_in(CASE_KINDS)})", name="kind"),
        CheckConstraint(f"severity IN ({_in(SEVERITIES)})", name="severity"),
        CheckConstraint(f"state IN ({_in(CASE_STATES)})", name="state"),
        CheckConstraint(f"required_role IS NULL OR required_role IN ({_in(ROLES)})", name="role"),
        Index("ix_cases_work", "epoch", "state"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    epoch: Mapped[int] = mapped_column(Integer)
    order_id: Mapped[str] = mapped_column(String(64))
    kind: Mapped[str] = mapped_column(String(32))
    severity: Mapped[str] = mapped_column(String(8))
    state: Mapped[str] = mapped_column(String(32), default="opened")
    opened_at: Mapped[datetime] = mapped_column(DateTime)
    review_day: Mapped[date | None] = mapped_column(Date)
    """For the daily review list: the dataset day whose list it was on."""
    p_late: Mapped[float | None] = mapped_column(Float)
    model_version: Mapped[str | None] = mapped_column(String(64))
    required_role: Mapped[str | None] = mapped_column(String(16))
    """Who must decide now: set while a proposal waits."""
    waiting_since: Mapped[datetime | None] = mapped_column(DateTime)
    leased_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    """Set while a worker runs the agent on this case. A lease older than
    ``agent_lease_seconds`` belongs to a worker that died, and another may take it."""
    resume_with: Mapped[int | None] = mapped_column(BigInteger)
    """A decision written but not yet delivered to the paused graph. Written in the
    same transaction as the decision, cleared once the graph has consumed it, so a
    crash between the two is recovered, not lost."""
    blocked_reason: Mapped[str | None] = mapped_column(Text)
    """Why the agent stopped short (no recording, quota), so it is not retried in a loop."""
    blocked_mode: Mapped[str | None] = mapped_column(String(16))
    note: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class CaseStep(Base):
    """One row per node, tool call, model call, policy check or decision: the timeline."""

    __tablename__ = "case_steps"
    __table_args__ = (
        CheckConstraint(f"kind IN ({_in(STEP_KINDS)})", name="kind"),
        CheckConstraint(f"status IN ({_in(STEP_STATUSES)})", name="status"),
        Index("ix_case_steps_kind_started_at", "kind", "started_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    case_id: Mapped[str] = mapped_column(ForeignKey("cases.id", ondelete="CASCADE"), index=True)
    node: Mapped[str] = mapped_column(String(32))
    kind: Mapped[str] = mapped_column(String(16))
    name: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    latency_ms: Mapped[float] = mapped_column(Float)
    detail: Mapped[dict[str, Any]] = mapped_column(JSONB)
    model: Mapped[str | None] = mapped_column(String(64))
    input_tokens: Mapped[int | None] = mapped_column(Integer)
    output_tokens: Mapped[int | None] = mapped_column(Integer)
    thinking_tokens: Mapped[int | None] = mapped_column(Integer)
    estimated_cost_usd: Mapped[float | None] = mapped_column(Float)
    prompt_version: Mapped[str | None] = mapped_column(String(32))
    replayed: Mapped[bool | None] = mapped_column()
    """For a model step: answered from a recording (free) or by the provider (counts
    against the daily budget). ``None`` for every other step."""
    trace_id: Mapped[str | None] = mapped_column(String(32))
    """The OpenTelemetry trace the step ran under, so a timeline row opens its trace."""


class Proposal(Base):
    """One option the planner proposed, with what the policy check said about it."""

    __tablename__ = "proposals"
    __table_args__ = (
        UniqueConstraint("case_id", "position", name="uq_proposals_case_position"),
        CheckConstraint(f"approver IS NULL OR approver IN ({_in(ROLES)})", name="approver"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    case_id: Mapped[str] = mapped_column(ForeignKey("cases.id", ondelete="CASCADE"), index=True)
    position: Mapped[int] = mapped_column(Integer)
    title: Mapped[str] = mapped_column(Text)
    rationale: Mapped[str] = mapped_column(Text)
    actions: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    cost: Mapped[Decimal] = mapped_column(Numeric(10, 2))
    approver: Mapped[str | None] = mapped_column(String(16))
    problems: Mapped[list[str]] = mapped_column(JSONB)
    recommended: Mapped[bool] = mapped_column(Boolean, default=False)


class Decision(Base):
    __tablename__ = "decisions"
    __table_args__ = (
        CheckConstraint(f"action IN ({_in(DECISION_ACTIONS)})", name="action"),
        CheckConstraint(f"actor_role IS NULL OR actor_role IN ({_in(ROLES)})", name="role"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    case_id: Mapped[str] = mapped_column(ForeignKey("cases.id", ondelete="CASCADE"), index=True)
    action: Mapped[str] = mapped_column(String(16))
    actor_role: Mapped[str | None] = mapped_column(String(16))
    """``None`` for a timeout, which nobody decided."""
    proposal_position: Mapped[int | None] = mapped_column(Integer)
    actions: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB)
    """What was approved, after any edit."""
    reason: Mapped[str | None] = mapped_column(Text)
    decided_at: Mapped[datetime] = mapped_column(DateTime)
    visitor_id: Mapped[str | None] = mapped_column(String(32))
    """The guest session that decided; ``None`` for a timeout or the command line."""
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class GuestRun(Base):
    """A case a visitor asked the agent to start now: counted against their daily limit."""

    __tablename__ = "guest_runs"
    __table_args__ = (Index("ix_guest_runs_visitor_started_at", "visitor_id", "started_at"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    visitor_id: Mapped[str] = mapped_column(String(32))
    case_id: Mapped[str] = mapped_column(ForeignKey("cases.id", ondelete="CASCADE"))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    """Wall time: the limit is a day of the visitor's time, not of the replay's."""


class ActionRecord(Base):
    """An approved action, keyed so that running it twice does it once."""

    __tablename__ = "actions"
    __table_args__ = (CheckConstraint(f"status IN ({_in(ACTION_STATUSES)})", name="status"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    case_id: Mapped[str] = mapped_column(ForeignKey("cases.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(32))
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    idempotency_key: Mapped[str] = mapped_column(String(64), unique=True)
    status: Mapped[str] = mapped_column(String(16), default="pending")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
