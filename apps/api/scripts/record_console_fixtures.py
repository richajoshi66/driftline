"""Record the console's end-to-end fixtures from the real API.

Runs the replay on the dev database to ``AT`` (20.4 days into its window), then
saves the responses the console reads. It empties the replay tables first, so
run it only against the dev database (``scripts/dev_db.py``) with the window
seeded::

    uv run python scripts/record_console_fixtures.py ../web/e2e/fixtures

For the case screens it then runs the agent on a few cases and records them
before and after a decision. No model run has been recorded yet, so the
planner here is scripted: its options are this file's text, not a model's.
Everything else in those responses (the investigation, the policy check, the
decisions, the actions and their effects) is the real system's.
"""

import argparse
import asyncio
import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from driftline.agents.db import DbJournal, DbStore, DbToolbox
from driftline.agents.graph import CaseGraph, Deps
from driftline.agents.runner import Agent, Limits, build_agent, postgres_checkpointer
from driftline.ai import (
    MissingRecordingError,
    ModelSpec,
    Reply,
    StructuredRequest,
    StructuredResponse,
    Usage,
)
from driftline.cases.tables import Case
from driftline.core.db import make_sessionmaker
from driftline.core.settings import Settings
from driftline.events import Outbox, RiskScore, Shipment
from driftline.features.models import load_registry
from driftline.main import create_app
from driftline.ml.artefact import Artefact
from driftline.sim import locate, tick, window_of
from driftline.sim.carrier import Faults
from driftline.sim.tables import SimClock

DEV_URL = "postgresql+asyncpg://driftline@127.0.0.1:54331/driftline"
AT = datetime(2018, 5, 21, 9, 36, 15, 126720)
"""The dataset instant the fixtures show (20.4 days into the window)."""

RESPONSES = {
    "shipments.json": "/api/v1/shipments?limit=50",
    "shipments-risk.json": "/api/v1/shipments?limit=50&min_risk=0.3",
    "clock.json": "/api/v1/clock",
}
MODELS = {"model-ordered.json": "ordered", "model-handed.json": "handed_to_carrier"}

MESSAGE = (
    "Your order is taking longer than planned with the carrier. We have asked them to "
    "trace it and will write again as soon as it moves. Sorry for the wait."
)
SCRIPTED_PLAN = {
    "assessment": (
        "Scripted for the console fixtures, not written by a model. The parcel is with the "
        "carrier and the lane has been running late; the promised day is close."
    ),
    "options": [
        {
            "title": "Tell the customer and chase the carrier",
            "rationale": "Scripted. Costs little and sets expectations before the promise passes.",
            "actions": [
                {"kind": "notify_customer", "message": MESSAGE},
                {"kind": "open_carrier_ticket"},
            ],
        },
        {
            "title": "Also offer a voucher",
            "rationale": "Scripted. For a customer likely to be let down twice.",
            "actions": [
                {"kind": "notify_customer", "message": MESSAGE},
                {"kind": "open_carrier_ticket"},
                {"kind": "goodwill_voucher", "voucher_amount": 40},
            ],
        },
        {"title": "Wait", "rationale": "Scripted. The carrier may still make it.", "actions": []},
    ],
    "recommended": 0,
}


class ScriptedPlanner:
    """Answers the planner with ``SCRIPTED_PLAN``, or fails as a missing recording would."""

    def __init__(self, missing: bool = False) -> None:
        self._missing = missing

    async def generate(self, logical_name: str, request: StructuredRequest) -> Reply:
        if self._missing or logical_name != "plan.strong":
            raise MissingRecordingError(f"no recording for {logical_name}")
        spec = ModelSpec(logical_name, "scripted", "scripted-planner")
        text = json.dumps(SCRIPTED_PLAN)
        # Like a recording, a script calls no provider: it spends none of the budget.
        response = StructuredResponse(text, Usage(0, 0), spec.model, 0.0, replayed=True)
        return Reply(spec, response, None, request.prompt_version)


def _started_for(settings: Settings, wall_now: datetime) -> datetime:
    """The wall start that puts the clock exactly at ``AT`` when it is ``wall_now``."""
    window = window_of(settings)
    start = wall_now - timedelta(seconds=(AT - window.begins).total_seconds() / settings.sim_speed)
    for nudge in range(-5, 6):
        candidate = start + timedelta(microseconds=nudge)
        if locate(window, settings.sim_speed, candidate, wall_now).position == AT:
            return candidate
    raise RuntimeError("cannot place the clock exactly at AT")


async def _replay(settings: Settings) -> None:
    registry = load_registry()

    def lookup(moment: str, at: datetime) -> Artefact:
        return registry.in_service(moment, at).artefact

    engine = create_async_engine(DEV_URL)
    async with AsyncSession(engine, expire_on_commit=False) as session:
        for table in (Outbox, RiskScore, Shipment, SimClock):
            await session.execute(delete(table))
        await session.commit()
        now = datetime.now(UTC)
        uncapped = settings.model_copy(update={"sim_max_events_per_tick": 10**6})
        await tick(session, uncapped, lookup, _started_for(settings, now))
        result = await tick(session, uncapped, lookup, now)
        if result.position != AT:
            raise RuntimeError(f"the clock reached {result.position}, not {AT}")
    await engine.dispose()


async def _agent_cases(settings: Settings) -> tuple[list[str], str]:
    """Run the agent on four cases with the scripted planner, and one with none."""
    engine = create_async_engine(DEV_URL, poolclass=NullPool)
    sessions = make_sessionmaker(engine)
    async with postgres_checkpointer(DEV_URL) as saver:
        policy = build_agent(settings, sessions, saver).policy
        for planner, cases in ((ScriptedPlanner(), 4), (ScriptedPlanner(missing=True), 1)):
            deps = Deps(
                DbStore(sessions),
                DbToolbox(sessions, Faults()),
                DbJournal(sessions),
                planner,
                policy,
            )
            limits = Limits("replay", 10, cases, timedelta(minutes=5))
            agent = Agent(sessions, CaseGraph(deps).compile(saver), policy, limits)
            await agent.drain()
    async with sessions() as session:
        waiting = (
            await session.execute(
                select(Case.id).where(Case.state == "awaiting_approval").order_by(Case.id)
            )
        ).scalars()
        ids = list(waiting)
        blocked = (
            await session.execute(select(Case.id).where(Case.blocked_reason.is_not(None)))
        ).scalar_one()
    await engine.dispose()
    return ids, blocked


def _save(path: Path, body: object) -> None:
    text = json.dumps(body, indent=1, ensure_ascii=False) + "\n"
    path.write_text(text, encoding="utf-8", newline="\n")


def _get(client: TestClient, path: str, **params: Any) -> Any:
    # Empty params would replace the query already in the path.
    response = client.get(path, params=params) if params else client.get(path)
    response.raise_for_status()
    return response.json()


def _decide(client: TestClient, case_id: str, body: dict[str, Any]) -> Any:
    response = client.post(f"/api/v1/cases/{case_id}/decision", json=body)
    response.raise_for_status()
    return response.json()


def _record_cases(client: TestClient, out: Path, waiting: list[str], blocked: str) -> int:
    if len(waiting) < 3:
        raise RuntimeError(f"expected at least 3 cases waiting, found {len(waiting)}")
    a, b, c = waiting[:3]
    for group in ("waiting", "open", "all"):
        _save(out / f"cases-{group}.json", _get(client, "/api/v1/cases", state=group, limit=50))
    _save(out / "case-blocked.json", _get(client, f"/api/v1/cases/{blocked}"))
    for name, case_id in (("a", a), ("b", b), ("c", c)):
        _save(out / f"case-{name}.json", _get(client, f"/api/v1/cases/{case_id}"))
    _save(
        out / "case-a-approved.json",
        _decide(client, a, {"role": "coordinator", "action": "approve", "position": 0}),
    )
    edited = [
        {
            "kind": "notify_customer",
            "message": MESSAGE + " Your new delivery date is in three days.",
        },
        {"kind": "update_promise_date", "extra_days": 3},
    ]
    _save(
        out / "case-b-edited.json",
        _decide(
            client, b, {"role": "coordinator", "action": "edit", "position": 0, "actions": edited}
        ),
    )
    reason = "The customer already called; support has told them."
    _save(
        out / "case-c-rejected.json",
        _decide(client, c, {"role": "coordinator", "action": "reject", "reason": reason}),
    )
    return 3 + 1 + 3 + 3


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("out", type=Path)
    args = parser.parse_args(argv)
    if sys.platform == "win32":  # psycopg's async mode needs a selector loop
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    # Visits must not move the world while it is being recorded, and the agent's
    # note is left to code: in replay mode, with no recordings, the note model has none.
    settings = Settings(
        _env_file=None,
        database_url=DEV_URL,
        sim_visit_tick_seconds=3600.0,
        model_mode="replay",
        cassettes_dir=args.out / "no-cassettes",
    )
    asyncio.run(_replay(settings))
    waiting, blocked = asyncio.run(_agent_cases(settings))
    with TestClient(create_app(settings)) as client:
        # Decisions are writes: a visitor's session cookie and CSRF token, as the console sends.
        session = _get(client, "/api/v1/session")
        client.headers["X-CSRF-Token"] = session.pop("csrf_token")
        session["visitor"] = "a1b2c3d4"  # a fixed id, so the recording does not change each run
        _save(args.out / "session.json", session | {"csrf_token": "recorded-token"})
        for name, path in RESPONSES.items():
            _save(args.out / name, _get(client, path))
        # The console asks for the model in service in the dataset month, as here.
        month = AT.strftime("%Y-%m")
        for name, moment in MODELS.items():
            body = _get(client, "/api/v1/models/current", moment=moment, at=f"{month}-01T00:00:00")
            _save(args.out / name, body)
        cursor = json.loads((args.out / "shipments.json").read_text("utf-8"))["next_cursor"]
        _save(
            args.out / "shipments-2.json",
            _get(client, "/api/v1/shipments", limit=50, cursor=cursor),
        )
        cases = _record_cases(client, args.out, waiting, blocked)
        # A visitor starts the agent on an unstarted case. This replay has no
        # recording for the planner, so the run is real and stops at the plan.
        listed = _get(client, "/api/v1/cases", state="open", limit=50)["items"]
        unstarted = next(c["id"] for c in listed if c["state"] == "opened")
        _save(args.out / "case-unstarted.json", _get(client, f"/api/v1/cases/{unstarted}"))
        response = client.post(f"/api/v1/cases/{unstarted}/run")
        response.raise_for_status()
        _save(args.out / "case-unstarted-run.json", response.json())
        # After the decisions, so the metrics count them.
        _save(args.out / "case-metrics.json", _get(client, "/api/v1/cases/metrics"))
        for name, moment in MODELS.items():
            suffix = name.removeprefix("model-")
            body = _get(client, "/api/v1/models/report", moment=moment)
            _save(args.out / f"model-report-{suffix}", body)
            _save(
                args.out / f"model-drift-{suffix}",
                _get(client, "/api/v1/models/drift", moment=moment),
            )
    extra = 4 + 2 * len(MODELS)
    print(f"recorded {len(RESPONSES) + len(MODELS) + 1 + cases + extra} responses in {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
