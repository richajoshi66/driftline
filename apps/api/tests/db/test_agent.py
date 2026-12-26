"""The agent on real PostgreSQL: case opening, the carrier, the drain, a real process
kill, and the decision endpoint."""

import asyncio
import subprocess
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from driftline.agents.budget import BudgetedModels
from driftline.agents.db import DbJournal, DbStore, DbToolbox, model_calls_since
from driftline.agents.graph import CaseGraph, Deps
from driftline.agents.policy import load_policy
from driftline.agents.ports import Models, Toolbox
from driftline.agents.runner import Agent, Limits, postgres_checkpointer, psycopg_url
from driftline.cases.tables import ActionRecord, Case, CaseStep, Decision, Proposal
from driftline.core.db import make_sessionmaker
from driftline.events import Shipment, ShipmentEvent
from driftline.features.cases.service import DecisionInput, record_decision
from driftline.main import create_app
from driftline.ml.paths import repo_root
from driftline.sim import current, tick, window_of
from driftline.sim.carrier import Faults, carrier_status, fault_for
from driftline.sim.outside import OutsideEffect
from driftline.sim.tables import ReplayOrder
from driftline.sim.world import load, prepare
from tests.agents.fakes import NOTIFY, TICKET, VOUCHER_40, ScriptedModels, option, plan
from tests.db.conftest import API_ROOT, _empty, replay_settings
from tests.db.test_tick import STARTED, after, models
from tests.ml.test_features import random_world

POLICY = load_policy((repo_root() / "config" / "policy.toml").read_text(encoding="utf-8"))
NO_FAULTS = Faults(timeout=0, error=0, conflict=0)
DAYS = 4


async def _seed(session: AsyncSession, url: str, days: int = DAYS, **overrides: Any) -> None:
    settings = replay_settings(url, **overrides)
    await load(session, prepare(random_world(7, size=400), window_of(settings)))
    await tick(session, settings, models(), STARTED)
    for _ in range(500):
        if (await tick(session, settings, models(), after(24 * days))).caught_up:
            return
    raise AssertionError("the replay did not catch up")


@pytest.fixture
async def opened(session: AsyncSession, empty_db: str) -> str:
    """A world four dataset days in, with the cases its ticks opened."""
    await _seed(session, empty_db)
    return empty_db


@dataclass
class Rig:
    agent: Agent
    sessions: async_sessionmaker[AsyncSession]


@asynccontextmanager
async def agent_on(
    url: str,
    models: Models | None = None,
    tools: Toolbox | None = None,
    *,
    mode: Any = "replay",
    per_day: int = 10,
    per_drain: int = 3,
    lease: timedelta = timedelta(minutes=5),
    calls_per_day: int | None = None,
) -> AsyncIterator[Rig]:
    """A fresh agent, its own pools: what a new process would build."""
    engine = create_async_engine(url, poolclass=NullPool)
    sessions = make_sessionmaker(engine)
    models = models or ScriptedModels()
    budget = (
        None
        if calls_per_day is None
        else BudgetedModels(models, calls_per_day, model_calls_since(sessions))
    )
    async with postgres_checkpointer(url) as saver:
        deps = Deps(
            DbStore(sessions),
            tools or DbToolbox(sessions, NO_FAULTS),
            DbJournal(sessions),
            budget or models,
            POLICY,
        )
        graph = CaseGraph(deps).compile(saver)
        limits = Limits(mode, per_day, per_drain, lease)
        yield Rig(Agent(sessions, graph, POLICY, limits, budget=budget), sessions)
    await engine.dispose()


async def _cases(session: AsyncSession, *where: Any) -> list[Case]:
    session.expire_all()
    return list((await session.execute(select(Case).where(*where).order_by(Case.id))).scalars())


async def _waiting(session: AsyncSession) -> Case:
    found = await _cases(session, Case.state == "awaiting_approval")
    assert found
    return found[0]


# --- opening -----------------------------------------------------------------


@pytest.mark.usefixtures("opened")
async def test_each_midnight_opens_a_review_list_of_open_scored_shipments(
    session: AsyncSession,
) -> None:
    review = await _cases(session, Case.kind == "at_risk")
    assert review
    days = {c.review_day for c in review}
    assert len(days) == DAYS
    for case in review:
        assert case.opened_at.time() == datetime.min.time()
        assert case.review_day == (case.opened_at - timedelta(days=1)).date()
        assert case.p_late is not None
        assert case.severity == (
            "high" if case.p_late >= 0.5 else "medium" if case.p_late >= 0.25 else "low"
        )
        delivered = await session.scalar(
            select(func.count()).where(
                ShipmentEvent.order_id == case.order_id,
                ShipmentEvent.kind == "delivered",
                ShipmentEvent.occurred_at <= case.opened_at,
            )
        )
        assert delivered == 0
    per_order = select(Case.order_id).group_by(Case.epoch, Case.order_id).having(func.count() > 1)
    assert (await session.execute(per_order)).all() == []


async def test_a_capped_catch_up_opens_the_same_cases_as_an_uncapped_one(
    session: AsyncSession, empty_db: str
) -> None:
    await _seed(session, empty_db, sim_max_events_per_tick=40)
    capped = {(c.order_id, c.kind, c.opened_at) for c in await _cases(session)}
    await session.commit()
    await _empty(empty_db)

    await _seed(session, empty_db)
    uncapped = {(c.order_id, c.kind, c.opened_at) for c in await _cases(session)}

    assert capped
    assert capped == uncapped


async def test_a_missed_promise_opens_a_high_severity_case_at_the_end_of_the_promised_day(
    session: AsyncSession, empty_db: str
) -> None:
    await _seed(session, empty_db, days=40, review_cases_per_day=0)
    missed = await _cases(session, Case.kind == "missed_promise")
    assert missed
    for case in missed:
        shipment = await session.get_one(Shipment, (case.epoch, case.order_id))
        assert case.severity == "high"
        assert case.opened_at >= shipment.promised_end


# --- the carrier ---------------------------------------------------------------


@pytest.fixture
async def in_transit(session: AsyncSession, empty_db: str) -> str:
    """Twelve dataset days in: many parcels with the carrier, some delivered."""
    await _seed(session, empty_db, days=12, review_cases_per_day=0)
    return empty_db


@pytest.mark.usefixtures("in_transit")
async def test_the_carrier_reports_only_what_has_happened(session: AsyncSession) -> None:
    epoch, now = await current(session) or (0, datetime.min)
    rows = (
        await session.execute(
            select(ReplayOrder)
            .join(Shipment, Shipment.order_id == ReplayOrder.order_id)
            .where(ReplayOrder.handed_at.is_not(None), ReplayOrder.handed_at < now)
        )
    ).scalars()
    checked = 0
    for order in rows:
        status = await carrier_status(session, epoch, order.order_id, now, NO_FAULTS)
        assert all(datetime.fromisoformat(s["at"]) <= now for s in status.as_dict()["scans"])
        delivered_by_now = order.delivered_at is not None and order.delivered_at <= now
        assert (status.status == "delivered") == delivered_by_now
        checked += 1
    assert checked > 10


@pytest.mark.usefixtures("in_transit")
async def test_a_conflicting_carrier_claims_a_delivery_that_has_not_happened(
    session: AsyncSession,
) -> None:
    epoch, now = await current(session) or (0, datetime.min)
    order = (
        (
            await session.execute(
                select(ReplayOrder)
                .join(Shipment, Shipment.order_id == ReplayOrder.order_id)
                .where(ReplayOrder.handed_at < now, ReplayOrder.delivered_at > now)
            )
        )
        .scalars()
        .first()
    )
    assert order is not None
    forced = Faults(forced={order.order_id: "conflict"})

    status = await carrier_status(session, epoch, order.order_id, now, forced)

    assert status.status == "delivered"
    assert status.scans[-1].at == now - timedelta(hours=1)


def test_carrier_faults_are_the_same_on_every_replay_and_near_their_rates() -> None:
    faults = Faults()
    draws = [fault_for(f"order-{i}", 1, faults) for i in range(4000)]

    assert draws == [fault_for(f"order-{i}", 1, faults) for i in range(4000)]
    assert 0.03 < draws.count("timeout") / 4000 < 0.07
    assert 0.015 < draws.count("error") / 4000 < 0.045
    assert fault_for("order-1", 1, Faults(forced={"order-1": "error"})) == "error"


# --- the drain -----------------------------------------------------------------


async def test_the_drain_starts_the_newest_most_severe_cases_and_pauses_each_for_a_person(
    session: AsyncSession, opened: str
) -> None:
    async with agent_on(opened) as rig:
        result = await rig.agent.drain()

    assert result.started == 3
    rank = {"high": 0, "medium": 1, "low": 2}
    waiting = [
        (c.opened_at, rank[c.severity], c.leased_at)
        for c in await _cases(session, Case.state == "awaiting_approval")
    ]
    assert len(waiting) == 3
    newest = max(c.opened_at for c in await _cases(session))
    # Newest first, then the most severe: never an older case ahead of today's list.
    assert all(opened == newest and lease is None for opened, _, lease in waiting)
    left = [
        rank[c.severity]
        for c in await _cases(session, Case.state == "opened", Case.opened_at == newest)
    ]
    assert max(r for _, r, _ in waiting) <= min(left)
    proposals = await session.scalar(select(func.count()).select_from(Proposal))
    assert proposals == 6
    nodes = set((await session.execute(select(CaseStep.node))).scalars())
    assert {"triage", "carrier", "seller", "route", "similar", "plan", "policy_check"} <= nodes


async def test_the_daily_budget_caps_how_many_cases_the_agent_starts(opened: str) -> None:
    async with agent_on(opened, per_day=4, per_drain=3) as rig:
        results = [await rig.agent.drain() for _ in range(3)]

    assert [r.started for r in results] == [3, 1, 0]


async def test_a_case_blocked_in_one_mode_waits_and_is_retried_when_the_mode_changes(
    session: AsyncSession, opened: str
) -> None:
    async with agent_on(opened, ScriptedModels().replaying_nothing(), per_drain=1) as rig:
        first = await rig.agent.drain()
        again = await rig.agent.drain()
    blocked = await _cases(session, Case.blocked_reason.is_not(None))
    assert (first.started, again.retried, again.started) == (1, 0, 1)
    assert len(blocked) == 2
    assert all(c.blocked_mode == "replay" and c.state == "investigating" for c in blocked)
    assert all("MissingRecordingError" in (c.blocked_reason or "") for c in blocked)

    async with agent_on(opened, mode="record", per_drain=1) as rig:
        retried = await rig.agent.drain()

    assert (retried.retried, retried.started) == (1, 0)
    assert len(await _cases(session, Case.blocked_reason.is_not(None))) == 1
    assert len(await _cases(session, Case.state == "awaiting_approval")) == 1


async def test_a_proposal_left_waiting_escalates_to_a_manager(
    session: AsyncSession, opened: str
) -> None:
    async with agent_on(opened, per_drain=1) as rig:
        await rig.agent.drain()
        waiting = await _waiting(session)
        case_id, waited_from = waiting.id, waiting.waiting_since
        assert waited_from is not None
        await tick(session, replay_settings(opened), models(), after(24 * DAYS + 5))
        result = await rig.agent.drain()

    assert result.escalated == 1
    session.expire_all()
    case = await session.get_one(Case, case_id)
    assert (case.state, case.required_role, case.resume_with) == ("escalated", "manager", None)
    timeout = (
        await session.execute(select(Decision).where(Decision.case_id == case_id))
    ).scalar_one()
    assert timeout.action == "timeout"
    assert timeout.decided_at == waited_from + POLICY.approval_timeout
    assert case.waiting_since == timeout.decided_at


async def test_a_killed_worker_leaves_the_case_to_be_finished_once_by_another(
    session: AsyncSession, opened: str
) -> None:
    async with agent_on(opened, per_drain=1) as rig:
        await rig.agent.drain()
    case_id = (await _waiting(session)).id
    position = await current(session)
    assert position is not None
    wall = datetime.now(UTC)
    decision = await record_decision(
        session,
        case_id,
        DecisionInput("coordinator", "approve", 0, None, None, "v" * 32),
        POLICY,
        now=position[1],
        wall=wall,
        lease_cutoff=wall - timedelta(minutes=5),
    )

    # A real, separate process, so the kill is a real one. The arguments are ours.
    worker = await asyncio.to_thread(
        subprocess.run,
        [sys.executable, "-m", "tests.db.agent_worker", opened, case_id, str(decision)],
        cwd=API_ROOT,
        capture_output=True,
        timeout=120,
        check=False,
    )
    assert worker.returncode == 3, worker.stderr.decode()[-2000:]

    session.expire_all()
    dead = await session.get_one(Case, case_id)
    assert (dead.state, dead.resume_with) == ("executing", decision)
    effects = list((await session.execute(select(OutsideEffect))).scalars())
    assert len(effects) == 1

    async with agent_on(opened, lease=timedelta(0)) as rig:
        result = await rig.agent.drain()

    assert result.recovered >= 1
    session.expire_all()
    done = await session.get_one(Case, case_id)
    assert (done.state, done.resume_with, done.leased_at) == ("resolved", None, None)
    effects = list(
        (await session.execute(select(OutsideEffect).order_by(OutsideEffect.id))).scalars()
    )
    assert [e.kind for e in effects] == ["notify_customer", "open_carrier_ticket"]
    actions = list(
        (await session.execute(select(ActionRecord).order_by(ActionRecord.id))).scalars()
    )
    assert [(a.status, a.attempts) for a in actions] == [("done", 2), ("done", 1)]


async def test_a_spent_model_budget_blocks_cases_until_the_window_has_room(
    session: AsyncSession, opened: str
) -> None:
    # ScriptedModels answers as a provider would (not replayed), so each plan counts.
    async with agent_on(opened, mode="live", per_drain=3, calls_per_day=1) as rig:
        first = await rig.agent.drain()
        spent = await rig.agent.drain()
    blocked = await _cases(session, Case.blocked_reason.is_not(None))
    assert first.started == 3
    assert len(blocked) == 2
    assert all(c.blocked_mode == "budget" for c in blocked)
    assert all("BudgetExhaustedError" in (c.blocked_reason or "") for c in blocked)
    # Nothing is retried or started while the budget is spent: it would only block again.
    assert (spent.retried, spent.started) == (0, 0)

    async with agent_on(opened, mode="live", per_drain=3, calls_per_day=10) as rig:
        room = await rig.agent.drain()

    # The two blocked cases first, then one new case in the drain's remaining room.
    assert (room.retried, room.started) == (2, 1)
    assert not await _cases(session, Case.blocked_reason.is_not(None))
    assert len(await _cases(session, Case.state == "awaiting_approval")) == 4


async def test_replayed_model_calls_cost_nothing_against_the_budget(opened: str) -> None:
    async with agent_on(opened) as rig:
        await rig.agent.drain()
        async with rig.sessions() as session:
            await session.execute(update(CaseStep).values(replayed=True))
            await session.commit()
        assert await model_calls_since(rig.sessions)() == 0


async def test_each_step_records_its_trace_and_each_model_step_its_prompt_and_source(
    session: AsyncSession, opened: str
) -> None:
    async with agent_on(opened, per_drain=1) as rig:
        await rig.agent.drain()

    steps = list((await session.execute(select(CaseStep))).scalars())
    assert steps
    assert all(s.trace_id and len(s.trace_id) == 32 for s in steps)
    # One case, one run: every step of it under one trace.
    assert len({s.trace_id for s in steps}) == 1
    model = [s for s in steps if s.kind == "model"]
    assert [(s.prompt_version, s.replayed) for s in model] == [("plan-v1", False)]
    assert all(s.prompt_version is None and s.replayed is None for s in steps if s.kind != "model")


async def test_case_memory_shows_earlier_decisions_on_similar_cases_and_why(
    session: AsyncSession, opened: str
) -> None:
    async with agent_on(opened, per_drain=2) as rig:
        await rig.agent.drain()
    first, second = await _cases(session, Case.state == "awaiting_approval")
    session.add(
        Decision(
            case_id=first.id,
            action="reject",
            reason="The carrier already confirmed a new date.",
            decided_at=second.opened_at - timedelta(hours=1),
        )
    )
    await session.commit()

    facts = await DbStore(make_sessionmaker(session.bind)).load(second.id)  # type: ignore[arg-type]
    found = await DbToolbox(make_sessionmaker(session.bind), NO_FAULTS).read(  # type: ignore[arg-type]
        "find_similar_cases", facts, 1
    )

    [memory] = found["cases"]
    assert memory["decision"] == "reject"
    assert memory["reason"] == "The carrier already confirmed a new date."
    assert "same trigger" in memory["why_similar"]
    assert memory["similarity"] >= 3


async def test_the_live_drift_watch_reads_the_replay_with_the_studied_alarm_rule(
    session: AsyncSession, empty_db: str, tmp_path: Any
) -> None:
    await _seed(session, empty_db, days=42)
    settings = replay_settings(empty_db, cassettes_dir=tmp_path, sim_visit_tick_seconds=3600)
    with TestClient(create_app(settings)) as client:
        body = client.get("/api/v1/models/drift", params={"moment": "ordered"}).json()

    assert body["scores_this_week"] > 0
    assert body["scores_last_week"] > 0
    assert body["psi_week_over_week"] >= 0
    assert body["matured"] > 0
    assert 0 < body["mean_predicted"] < 1
    assert body["ratio"] == pytest.approx(
        body["observed_late_rate"] / body["mean_predicted"], abs=1e-3
    )
    # The random world is small: under 200 matured orders, calibration cannot alarm.
    assert not any("observed/predicted" in reason for reason in body["alarm"])


async def test_the_live_drift_watch_is_empty_before_the_clock_starts(empty_db: str) -> None:
    with TestClient(create_app(replay_settings(empty_db))) as client:
        body = client.get("/api/v1/models/drift").json()
    assert (body["epoch"], body["matured"], body["alarm"]) == (0, 0, [])


@pytest.fixture
def visitors(opened: str, tmp_path: Any) -> Any:
    """One service and a way to act as either of two visitors, each with two live runs a day.

    One client, two cookie jars: a second client would run the app on a second event loop.
    """
    settings = replay_settings(
        opened, cassettes_dir=tmp_path, sim_visit_tick_seconds=3600, live_runs_per_visitor=2
    )
    with TestClient(create_app(settings)) as client:
        jars: dict[str, tuple[dict[str, str], str]] = {}

        def as_visitor(name: str) -> TestClient:
            if name not in jars:
                client.cookies.clear()
                token = client.get("/api/v1/session").json()["csrf_token"]
                jars[name] = (dict(client.cookies), token)
            cookies, token = jars[name]
            client.cookies.clear()
            for key, value in cookies.items():
                client.cookies.set(key, value)
            client.headers["X-CSRF-Token"] = token
            return client

        yield as_visitor


def test_a_visitor_starts_unstarted_cases_within_a_daily_limit(visitors: Any) -> None:
    first = visitors("first")
    unstarted = [
        c["id"]
        for c in first.get("/api/v1/cases", params={"state": "open"}).json()["items"]
        if c["state"] == "opened"
    ]
    a, b, c = unstarted[:3]

    ran = first.post(f"/api/v1/cases/{a}/run")
    assert ran.status_code == 200, ran.text
    # This replay has no recording for the planner: the run is real and honestly blocked.
    assert "MissingRecordingError" in ran.json()["case"]["blocked_reason"]
    assert ran.json()["steps"][0]["node"] == "triage"
    assert first.post(f"/api/v1/cases/{a}/run").status_code == 409  # started already
    assert first.post(f"/api/v1/cases/{b}/run").status_code == 200

    over = first.post(f"/api/v1/cases/{c}/run")
    assert over.status_code == 429
    assert over.json()["error"]["code"] == "run_limit"
    session = first.get("/api/v1/session").json()
    assert session["live_runs_left"] == 0
    assert session["next_run_at"] is not None
    # Another visitor has their own allowance.
    second = visitors("second")
    assert second.post(f"/api/v1/cases/{c}/run").status_code == 200
    assert second.get("/api/v1/session").json()["live_runs_left"] == 1
    assert visitors("first").get("/api/v1/session").json()["live_runs_left"] == 0


def test_the_checkpointer_speaks_psycopg() -> None:
    assert psycopg_url("postgresql+asyncpg://u@h:1/d") == "postgresql://u@h:1/d"


# --- the decision endpoint ---------------------------------------------------------


@pytest.fixture
async def waiting(opened: str) -> str:
    big = plan(
        option("tell and chase", NOTIFY, TICKET),
        option("make it right", NOTIFY, TICKET, VOUCHER_40),
    )
    async with agent_on(opened, ScriptedModels(plan_text=big), per_drain=2) as rig:
        await rig.agent.drain()
    return opened


@pytest.fixture
def api(waiting: str, tmp_path: Any) -> Any:
    settings = replay_settings(waiting, cassettes_dir=tmp_path, sim_visit_tick_seconds=3600)
    with TestClient(create_app(settings)) as client:
        # A visitor, as the console is: the session cookie, and the CSRF token on writes.
        client.headers["X-CSRF-Token"] = client.get("/api/v1/session").json()["csrf_token"]
        yield client


def _first_waiting(api: TestClient) -> dict[str, Any]:
    body = api.get("/api/v1/cases", params={"state": "waiting"}).json()
    assert body["total"] == 2
    return dict(body["items"][0])


def test_a_case_shows_every_step_its_options_and_what_they_cost(api: TestClient) -> None:
    summary = _first_waiting(api)

    detail = api.get(f"/api/v1/cases/{summary['id']}").json()

    assert detail["case"]["state"] == "awaiting_approval"
    assert [p["cost"] for p in detail["proposals"]] == ["3.00", "43.00"]
    assert [p["approver"] for p in detail["proposals"]] == ["coordinator", "manager"]
    assert detail["steps"][0]["node"] == "triage"
    assert detail["totals"]["model_calls"] == 1
    assert detail["totals"]["estimated_cost_usd"] > 0
    assert api.get("/api/v1/cases/nope").status_code == 404


def test_an_approval_carries_out_the_option_once_and_a_second_decision_conflicts(
    api: TestClient,
) -> None:
    case_id = _first_waiting(api)["id"]

    done = api.post(
        f"/api/v1/cases/{case_id}/decision",
        json={"role": "coordinator", "action": "approve", "position": 0},
    )

    assert done.status_code == 200, done.text
    body = done.json()
    assert body["case"]["state"] == "resolved"
    assert [e["kind"] for e in body["effects"]] == ["notify_customer", "open_carrier_ticket"]
    # No recording exists for the note in this test, so code wrote it.
    assert body["case"]["note"].startswith("Approved. Done: customer messaged")
    again = api.post(
        f"/api/v1/cases/{case_id}/decision",
        json={"role": "coordinator", "action": "approve", "position": 0},
    )
    assert again.status_code == 409
    assert again.json()["error"]["code"] == "conflict"


def test_the_metrics_say_what_the_agent_cost_and_how_people_received_it(api: TestClient) -> None:
    before = api.get("/api/v1/cases/metrics").json()
    assert before["cases_investigated"] == before["cases_proposed"] == 2
    assert before["model_calls"] == 2
    assert before["model_calls_replayed"] == 0
    assert before["provider_calls_last_24h"] == 2
    assert before["cost_per_case_usd"] == pytest.approx(0.0001)
    assert before["median_seconds_to_proposal"] >= 0
    assert before["share_approved_unedited"] is None  # nobody has decided yet

    first, second = api.get("/api/v1/cases", params={"state": "waiting"}).json()["items"]
    api.post(
        f"/api/v1/cases/{first['id']}/decision",
        json={"role": "coordinator", "action": "approve", "position": 0},
    )
    api.post(
        f"/api/v1/cases/{second['id']}/decision",
        json={"role": "coordinator", "action": "reject", "reason": "Not needed yet."},
    )

    after = api.get("/api/v1/cases/metrics").json()
    assert after["decisions"] == {"approve": 1, "reject": 1}
    assert after["share_approved_unedited"] == 0.5
    timeline = api.get(f"/api/v1/cases/{first['id']}").json()["steps"]
    assert all(len(step["trace_id"]) == 32 for step in timeline)


def test_a_coordinator_cannot_approve_above_their_limit_but_a_manager_can(api: TestClient) -> None:
    case_id = _first_waiting(api)["id"]
    url = f"/api/v1/cases/{case_id}/decision"

    refused = api.post(url, json={"role": "coordinator", "action": "approve", "position": 1})
    assert refused.status_code == 403
    assert "a manager must approve it" in refused.json()["error"]["message"]

    approved = api.post(url, json={"role": "manager", "action": "approve", "position": 1})
    assert approved.status_code == 200
    assert len(approved.json()["effects"]) == 3


def test_an_edit_is_checked_by_the_policy_like_any_option(api: TestClient) -> None:
    case_id = _first_waiting(api)["id"]
    url = f"/api/v1/cases/{case_id}/decision"
    too_far = [NOTIFY, {"kind": "update_promise_date", "extra_days": 30}]

    bad = api.post(
        url, json={"role": "coordinator", "action": "edit", "position": 0, "actions": too_far}
    )
    assert bad.status_code == 422
    assert bad.json()["error"]["code"] == "invalid_decision"

    edited = [NOTIFY, {"kind": "update_promise_date", "extra_days": 3}]
    good = api.post(
        url, json={"role": "coordinator", "action": "edit", "position": 0, "actions": edited}
    )
    assert good.status_code == 200
    body = good.json()
    assert body["decisions"][0]["action"] == "edit"
    assert [e["kind"] for e in body["effects"]] == ["notify_customer", "update_promise_date"]


def test_a_rejection_needs_a_reason_and_closes_the_case(api: TestClient) -> None:
    case_id = _first_waiting(api)["id"]
    url = f"/api/v1/cases/{case_id}/decision"

    silent = api.post(url, json={"role": "coordinator", "action": "reject"})
    assert silent.status_code == 422

    rejected = api.post(
        url, json={"role": "coordinator", "action": "reject", "reason": "already resolved by phone"}
    )
    assert rejected.status_code == 200
    assert rejected.json()["case"]["state"] == "rejected"
    assert rejected.json()["effects"] == []


@pytest.mark.parametrize(
    ("body", "status"),
    [
        ({"role": "coordinator", "action": "approve"}, 422),
        ({"role": "coordinator", "action": "approve", "position": 7}, 422),
        ({"role": "coordinator", "action": "edit", "position": 0}, 422),
        ({"role": "coordinator", "action": "reject", "reason": "x" * 600}, 422),
        ({"role": "owner", "action": "approve", "position": 0}, 422),
    ],
)
def test_malformed_decisions_are_refused(
    api: TestClient, body: dict[str, Any], status: int
) -> None:
    case_id = _first_waiting(api)["id"]

    assert api.post(f"/api/v1/cases/{case_id}/decision", json=body).status_code == status


async def test_an_escalated_case_needs_a_manager(
    session: AsyncSession, waiting: str, tmp_path: Any
) -> None:
    case_id = (await _waiting(session)).id
    await session.execute(update(Case).where(Case.id == case_id).values(state="escalated"))
    await session.commit()
    settings = replay_settings(waiting, cassettes_dir=tmp_path, sim_visit_tick_seconds=3600)

    with TestClient(create_app(settings)) as client:
        client.headers["X-CSRF-Token"] = client.get("/api/v1/session").json()["csrf_token"]
        response = client.post(
            f"/api/v1/cases/{case_id}/decision",
            json={"role": "coordinator", "action": "approve", "position": 0},
        )

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "forbidden"
    assert "a manager must decide" in response.json()["error"]["message"]
