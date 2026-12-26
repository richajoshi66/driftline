"""Running the graph on cases: what to start, what to resume, what to recover.

Nothing runs in the background. The scheduler's tick (and the command line)
calls ``Agent.drain``, which does four things in order:

1. **Escalate.** A proposal that has waited ``approval_timeout`` dataset hours
   gets a ``timeout`` decision, and the graph resumes into ``escalate``.
2. **Recover.** A case whose lease is older than ``agent_lease_seconds`` belongs
   to a worker that died mid-run. Its graph resumes from the last checkpoint.
3. **Retry blocked cases** when the model mode has changed since they blocked
   (a case blocked for want of a recording runs once there is a key to record),
   and cases blocked by the daily model-call budget once it has room again.
4. **Start new cases**, newest first and then the most severe, within the daily
   case budget. Cases the budget never reaches stay ``opened``.

Steps 3 and 4 are skipped while the model-call budget is spent: starting a case
then would only block it at its first model call.

Every case is claimed with ``UPDATE ... WHERE id IN (SELECT ... FOR UPDATE SKIP
LOCKED)``, which sets a lease in the same statement: two workers never run the
same case, and neither waits for the other.

A decision reaches the graph through ``resume_with``. The decision endpoint
writes the decision row, ``resume_with`` and a lease in one transaction, then
resumes the graph, then clears both. A crash in between leaves ``resume_with``
set and the lease expiring, and recovery delivers the decision. The graph's own
``decision_id`` says whether a decision was already consumed, so delivering it
twice is harmless.
"""

import logging
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Command
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool
from sqlalchemy import ColumnElement, case, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from driftline.agents.budget import BudgetedModels
from driftline.agents.db import DbJournal, DbStore, DbToolbox, model_calls_since
from driftline.agents.graph import AgentBlockedError, CaseGraph, Deps
from driftline.agents.policy import Policy, load_policy
from driftline.ai import ModelCatalog, build_gateway
from driftline.ai.cassette import Mode
from driftline.cases.tables import OPEN_STATES, Case, CaseStep, Decision
from driftline.core.settings import Settings
from driftline.core.tracing import tracer
from driftline.ml.paths import repo_root
from driftline.sim import current
from driftline.sim.carrier import Faults

log = logging.getLogger(__name__)

Sessions = async_sessionmaker[AsyncSession]
SEVERITY_ORDER = case({"high": 0, "medium": 1, "low": 2}, value=Case.severity, else_=3)
DAY = timedelta(hours=24)
BUDGET = "budget"
"""``blocked_mode`` of a case blocked by the daily model-call budget, not by its mode."""


@dataclass(frozen=True)
class DrainResult:
    escalated: int = 0
    recovered: int = 0
    retried: int = 0
    started: int = 0


@dataclass(frozen=True)
class Limits:
    mode: Mode
    cases_per_day: int
    cases_per_drain: int
    lease: timedelta


class Agent:
    def __init__(
        self,
        sessions: Sessions,
        graph: CompiledStateGraph[Any, Any, Any, Any],
        policy: Policy,
        limits: Limits,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        budget: BudgetedModels | None = None,
    ) -> None:
        self._sessions = sessions
        self.graph = graph
        self._policy = policy
        self._limits = limits
        self._clock = clock
        self._budget = budget

    @property
    def policy(self) -> Policy:
        return self._policy

    # --- one case -------------------------------------------------------------

    async def advance(self, case_id: str, resume: int | None = None) -> None:
        """Take the case's graph one run further: start it, resume it, or deliver a decision."""
        config: RunnableConfig = {"configurable": {"thread_id": case_id}}
        snapshot = await self.graph.aget_state(config)
        if resume is not None and snapshot.values.get("decision_id") == resume:
            resume = None  # consumed before a crash; carry on from where the graph is
        if resume is not None:
            if snapshot.interrupts:
                await self.graph.ainvoke(Command(resume=resume), config)
            else:
                log.warning("case %s is not waiting; decision %s not delivered", case_id, resume)
        elif not snapshot.values and not snapshot.next:
            await self.graph.ainvoke({"case_id": case_id}, config)
        elif snapshot.next and not snapshot.interrupts:
            await self.graph.ainvoke(None, config)

    async def run(self, case_id: str, resume: int | None = None) -> bool:
        """Advance a case this worker holds the lease on, then release it. False if blocked."""
        with tracer().start_as_current_span("invoke_agent driftline") as span:
            span.set_attributes(
                {"gen_ai.operation.name": "invoke_agent", "driftline.case_id": case_id}
            )
            try:
                await self.advance(case_id, resume)
            except AgentBlockedError as blocked:
                log.info("case %s blocked: %s", case_id, blocked)
                span.set_attribute("driftline.blocked", True)
                await self._release(case_id, blocked)
                return False
        await self._release(case_id)
        return True

    async def _release(self, case_id: str, blocked: AgentBlockedError | None = None) -> None:
        values: dict[str, Any] = {"leased_at": None, "resume_with": None}
        if blocked is not None:
            mode = BUDGET if blocked.budget else self._limits.mode
            values |= {"blocked_reason": str(blocked)[:500], "blocked_mode": mode}
        async with self._sessions() as session:
            await session.execute(update(Case).where(Case.id == case_id).values(**values))
            await session.commit()

    # --- the drain -----------------------------------------------------------

    async def drain(self) -> DrainResult:
        async with self._sessions() as session:
            position = await current(session)
        if position is None:
            return DrainResult()
        epoch, now = position
        wall = self._clock()
        stale = wall - self._limits.lease
        free = or_(Case.leased_at.is_(None), Case.leased_at < stale)
        in_epoch = Case.epoch == epoch

        escalated = 0
        for case_id, decision_id in await self._timeouts(in_epoch, free, now, wall):
            await self._run_quietly(case_id, decision_id)
            escalated += 1

        recovered = 0
        stuck = (
            in_epoch,
            Case.leased_at < stale,
            Case.blocked_reason.is_(None),
            or_(Case.state.in_(OPEN_STATES), Case.resume_with.is_not(None)),
        )
        for case_id, resume in await self._claim(stuck, (Case.leased_at,), 50, wall):
            await self._run_quietly(case_id, resume)
            recovered += 1

        room = self._limits.cases_per_drain
        if self._budget is not None and await self._budget.remaining() <= 0:
            room = 0
        retried = 0
        if room > 0:
            other_mode = (
                in_epoch,
                free,
                Case.state.in_(OPEN_STATES),
                Case.blocked_reason.is_not(None),
                or_(Case.blocked_mode.is_(None), Case.blocked_mode != self._limits.mode),
            )
            retry_order: tuple[Any, ...] = (SEVERITY_ORDER, Case.opened_at)
            for case_id, _ in await self._claim(other_mode, retry_order, room, wall, unblock=True):
                await self._run_quietly(case_id, None)
                retried += 1

        started = 0
        room = min(
            room - retried, self._limits.cases_per_day - await self._started_since(wall - DAY)
        )
        if room > 0:
            fresh = (
                in_epoch,
                Case.state == "opened",
                Case.leased_at.is_(None),
                Case.blocked_reason.is_(None),
            )
            # Newest first: a case investigated days after it opened would plan from
            # stale facts. Within one opening (a review list), the most severe first.
            order = (
                Case.opened_at.desc(),
                SEVERITY_ORDER,
                Case.p_late.desc().nulls_last(),
                Case.id,
            )
            for case_id, _ in await self._claim(fresh, order, room, wall):
                await self._run_quietly(case_id, None)
                started += 1
        return DrainResult(escalated, recovered, retried, started)

    async def _run_quietly(self, case_id: str, resume: int | None) -> None:
        """A failure on one case must not stop the drain; its lease expires and it is recovered."""
        try:
            await self.run(case_id, resume)
        except Exception:
            log.exception("case %s failed; it will be recovered when its lease expires", case_id)

    async def _claim(
        self,
        where: tuple[ColumnElement[bool], ...],
        order: tuple[Any, ...],
        limit: int,
        wall: datetime,
        *,
        unblock: bool = False,
    ) -> list[tuple[str, int | None]]:
        picked = (
            select(Case.id)
            .where(*where)
            .order_by(*order)
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
        values: dict[str, Any] = {"leased_at": wall}
        if unblock:
            values |= {"blocked_reason": None, "blocked_mode": None}
        async with self._sessions() as session:
            rows = (
                await session.execute(
                    update(Case)
                    .where(Case.id.in_(picked.scalar_subquery()))
                    .values(**values)
                    .returning(Case.id, Case.resume_with, Case.opened_at)
                )
            ).all()
            await session.commit()
        # The returned order is not the picked order; keep the claim's priority.
        ranked = {row.id: row for row in rows}
        async with self._sessions() as session:
            ids = (
                await session.execute(select(Case.id).where(Case.id.in_(ranked)).order_by(*order))
            ).scalars()
            return [(i, ranked[i].resume_with) for i in ids]

    async def _timeouts(
        self,
        in_epoch: ColumnElement[bool],
        free: ColumnElement[bool],
        now: datetime,
        wall: datetime,
    ) -> list[tuple[str, int]]:
        due = now - self._policy.approval_timeout
        picked = (
            select(Case.id)
            .where(
                in_epoch,
                free,
                Case.state == "awaiting_approval",
                Case.resume_with.is_(None),
                Case.waiting_since <= due,
            )
            .order_by(Case.waiting_since, Case.id)
            .with_for_update(skip_locked=True)
        )
        out: list[tuple[str, int]] = []
        async with self._sessions() as session:
            rows = (
                await session.execute(
                    update(Case)
                    .where(Case.id.in_(picked.scalar_subquery()))
                    .values(leased_at=wall)
                    .returning(Case.id, Case.waiting_since)
                )
            ).all()
            for row in sorted(rows, key=lambda r: (r.waiting_since, r.id)):
                decision = Decision(
                    case_id=row.id,
                    action="timeout",
                    decided_at=row.waiting_since + self._policy.approval_timeout,
                )
                session.add(decision)
                await session.flush()
                await session.execute(
                    update(Case).where(Case.id == row.id).values(resume_with=decision.id)
                )
                out.append((row.id, decision.id))
            await session.commit()
        return out

    async def _started_since(self, since: datetime) -> int:
        async with self._sessions() as session:
            count = await session.scalar(
                select(func.count(func.distinct(CaseStep.case_id))).where(
                    CaseStep.node == "triage", CaseStep.started_at >= since
                )
            )
        return int(count or 0)


# --- wiring ------------------------------------------------------------------


def config_dir(settings: Settings) -> Path:
    return settings.config_dir or repo_root() / "config"


def cassettes_dir(settings: Settings) -> Path:
    return settings.cassettes_dir or repo_root() / "evals" / "cassettes"


def psycopg_url(sqlalchemy_url: str) -> str:
    """The checkpointer speaks psycopg (libpq); the application's URL is asyncpg's.

    The scheme goes back to ``postgresql`` and asyncpg's ``ssl`` back to libpq's
    ``sslmode``, so a provider's TLS requirement reaches both drivers.
    """
    parts = urlsplit(sqlalchemy_url)
    scheme = "postgresql" if parts.scheme == "postgresql+asyncpg" else parts.scheme
    query = [
        ("sslmode" if name == "ssl" else name, value)
        for name, value in parse_qsl(parts.query, keep_blank_values=True)
    ]
    return urlunsplit(parts._replace(scheme=scheme, query=urlencode(query)))


def build_agent(
    settings: Settings,
    sessions: Sessions,
    checkpointer: BaseCheckpointSaver[Any],
    faults: Faults | None = None,
) -> Agent:
    policy = load_policy((config_dir(settings) / "policy.toml").read_text(encoding="utf-8"))
    catalog = ModelCatalog.from_file(config_dir(settings) / "models.toml")
    key = settings.gemini_api_key.get_secret_value() if settings.gemini_api_key else None
    gateway = build_gateway(catalog, cassettes_dir(settings), settings.model_mode, key)
    # Replay answers every call from a recording, so only the other modes spend quota.
    budget = (
        None
        if settings.model_mode == "replay"
        else BudgetedModels(gateway, settings.model_calls_per_day, model_calls_since(sessions))
    )
    if faults is None:
        faults = Faults() if settings.carrier_faults else Faults(timeout=0, error=0, conflict=0)
    deps = Deps(
        store=DbStore(sessions),
        tools=DbToolbox(sessions, faults),
        journal=DbJournal(sessions),
        models=gateway if budget is None else budget,
        policy=policy,
        tool_timeout_seconds=settings.tool_timeout_seconds,
    )
    limits = Limits(
        mode=settings.model_mode,
        cases_per_day=settings.agent_cases_per_day,
        cases_per_drain=settings.agent_cases_per_drain,
        lease=timedelta(seconds=settings.agent_lease_seconds),
    )
    return Agent(sessions, CaseGraph(deps).compile(checkpointer), policy, limits, budget=budget)


@asynccontextmanager
async def postgres_checkpointer(database_url: str) -> AsyncIterator[AsyncPostgresSaver]:
    """The graph's checkpoints, in the application's database (tables made by ``setup``).

    psycopg's async mode needs a selector event loop: on Windows run uvicorn with
    ``--loop asyncio:SelectorEventLoop``.
    """
    pool: AsyncConnectionPool[Any] = AsyncConnectionPool(
        psycopg_url(database_url),
        open=False,
        min_size=1,
        max_size=4,
        kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row},
    )
    await pool.open(wait=True)
    try:
        saver = AsyncPostgresSaver(pool)
        await saver.setup()
        yield saver
    finally:
        await pool.close()
