import asyncio
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from driftline.features.models import load_registry
from driftline.main import create_app
from driftline.sim import tick, window_of
from driftline.sim.world import load, prepare
from tests.db.conftest import replay_settings
from tests.ml.test_features import random_world

REGISTRY = load_registry()


async def _seed_and_run(url: str, days: float) -> None:
    """Load the test world and run the replay ``days`` into its window."""
    settings = replay_settings(url)
    engine = create_async_engine(url, poolclass=NullPool)
    async with AsyncSession(engine, expire_on_commit=False) as session:
        await load(session, prepare(random_world(7, size=400), window_of(settings)))
        started = datetime.now(UTC) - timedelta(seconds=days * 86_400 / settings.sim_speed)
        uncapped = settings.model_copy(update={"sim_max_events_per_tick": 10**6})

        def lookup(moment: str, at: datetime) -> Any:
            return REGISTRY.in_service(moment, at).artefact

        await tick(session, uncapped, lookup, started)
        await tick(session, uncapped, lookup, datetime.now(UTC))
    await engine.dispose()


@pytest.fixture
def running(empty_db: str) -> str:
    asyncio.run(_seed_and_run(empty_db, days=20))
    return empty_db


@pytest.fixture
def api(running: str) -> Iterator[TestClient]:
    settings = replay_settings(
        running,
        sim_visit_tick_seconds=3600.0,  # visits do not advance it: the world holds still
        stream_poll_seconds=0.05,
        stream_max_seconds=0.6,
        stream_heartbeat_seconds=0.2,
    )
    with TestClient(create_app(settings)) as client:
        yield client


def _all_pages(api: TestClient, **params: Any) -> list[dict[str, Any]]:
    items, cursor = [], None
    while True:
        query = {**params, **({"cursor": cursor} if cursor else {})}
        body = api.get("/api/v1/shipments", params=query).json()
        items += body["items"]
        cursor = body["next_cursor"]
        if cursor is None:
            return items


def test_the_queue_ranks_open_shipments_by_rule_then_risk(api: TestClient) -> None:
    body = api.get("/api/v1/shipments", params={"limit": 200}).json()
    items = body["items"]

    assert items
    assert all(i["status"] != "delivered" for i in items)
    keys = [(not i["late_by_rule"], -(i["p_late"] or -1.0)) for i in items]
    assert keys == sorted(keys)
    for i in items:
        if i["p_late"] is not None:
            assert len(i["top_factors"]) == 3
            assert i["model_version"].startswith(i["moment"])


def test_pages_cover_the_queue_once_each(api: TestClient) -> None:
    first = api.get("/api/v1/shipments", params={"limit": 7}).json()

    items = _all_pages(api, limit=7)

    ids = [i["order_id"] for i in items]
    assert len(ids) == len(set(ids)) == first["total"]
    assert first["next_cursor"] is not None


def test_a_minimum_risk_keeps_rule_late_and_risky_orders(api: TestClient) -> None:
    items = _all_pages(api, min_risk=0.2, limit=50)

    assert items
    assert all(i["late_by_rule"] or i["p_late"] >= 0.2 for i in items)


def test_warning_is_counted_to_the_end_of_the_promised_day(api: TestClient) -> None:
    body = api.get("/api/v1/shipments", params={"limit": 20}).json()
    now = datetime.fromisoformat(body["dataset_time"])

    for i in body["items"]:
        promised = datetime.fromisoformat(i["promised_end"])
        hours = (promised - now).total_seconds() / 3600
        assert i["warning_hours"] == pytest.approx(hours, abs=0.01)


def test_a_cursor_this_api_did_not_issue_is_refused(api: TestClient) -> None:
    response = api.get("/api/v1/shipments", params={"cursor": "not-a-cursor"})

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "bad_cursor"


def _frames(api: TestClient, **headers: str) -> list[dict[str, str]]:
    frames: list[dict[str, str]] = []
    with api.stream("GET", "/api/v1/stream", headers=headers) as response:
        assert response.headers["content-type"].startswith("text/event-stream")
        current: dict[str, str] = {}
        for line in response.iter_lines():
            if not line:
                if current:
                    frames.append(current)
                current = {}
            elif not line.startswith(":"):
                key, _, value = line.partition(": ")
                current[key] = value
    return frames


def test_the_stream_replays_the_log_after_the_last_event_seen(api: TestClient) -> None:
    frames = _frames(api, **{"Last-Event-ID": "0"})

    logged = [f for f in frames if "id" in f]
    assert logged[0]["event"] == "clock.restarted"
    ids = [int(f["id"]) for f in logged]
    assert ids == sorted(ids)
    assert {f["event"] for f in logged} >= {"risk.updated", "shipment.updated"}
    assert frames[0] == {"retry": "3000"}
    assert any(f.get("event") == "clock" for f in frames)

    resumed = _frames(api, **{"Last-Event-ID": str(ids[len(ids) // 2])})
    resumed_ids = [int(f["id"]) for f in resumed if "id" in f]
    assert resumed_ids == ids[len(ids) // 2 + 1 :]


def test_a_new_listener_hears_only_what_happens_from_now_on(api: TestClient) -> None:
    frames = _frames(api)

    assert frames
    assert all("id" not in f for f in frames if f.get("event") != "clock")
    assert all(f["event"] == "clock" for f in frames if "event" in f)
