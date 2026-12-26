import asyncio
from collections.abc import Iterator

import psycopg
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from driftline.main import create_app
from driftline.sim import window_of
from driftline.sim.tick import LOCK_KEY
from driftline.sim.world import load, prepare
from tests.db.conftest import replay_settings
from tests.ml.test_features import random_world

SECRET = "a-test-secret-for-the-scheduler"  # noqa: S105 - a test value


async def _seed(url: str) -> None:
    engine = create_async_engine(url, poolclass=NullPool)
    async with AsyncSession(engine) as session:
        await load(session, prepare(random_world(7, size=200), window_of(replay_settings(url))))
    await engine.dispose()


@pytest.fixture
def seeded(empty_db: str) -> str:
    asyncio.run(_seed(empty_db))
    return empty_db


@pytest.fixture
def api(seeded: str) -> Iterator[TestClient]:
    app = create_app(replay_settings(seeded, tick_secret=SECRET))
    with TestClient(app) as client:
        yield client


def test_a_visit_starts_the_clock_and_reports_where_the_world_is(api: TestClient) -> None:
    body = api.get("/api/v1/clock").json()

    assert body["epoch"] == 1
    assert body["window_start"] == "2018-02-01"
    assert body["window_end"] == "2018-03-29"
    assert body["dataset_time"] >= "2018-02-01T00:00:00"
    assert body["caught_up"] is True


def test_the_scheduler_ticks_only_with_the_shared_secret(api: TestClient) -> None:
    assert api.post("/internal/tick").status_code == 403
    wrong = api.post("/internal/tick", headers={"X-Tick-Secret": "guess"})
    assert wrong.status_code == 403
    assert wrong.json()["error"]["code"] == "forbidden"

    ok = api.post("/internal/tick", headers={"X-Tick-Secret": SECRET})

    assert ok.status_code == 200
    body = ok.json()
    assert set(body) == {
        "epoch",
        "dataset_time",
        "applied",
        "caught_up",
        "restarted",
        "busy",
        "agent",
    }
    assert body["busy"] is False
    assert set(body["agent"]) == {"escalated", "recovered", "retried", "started"}


def test_without_a_secret_the_tick_endpoint_does_not_exist(seeded: str) -> None:
    with TestClient(create_app(replay_settings(seeded))) as client:
        response = client.post("/internal/tick", headers={"X-Tick-Secret": "anything"})

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"


def test_a_scheduler_tick_that_finds_one_running_says_so_at_once(
    api: TestClient, seeded: str
) -> None:
    assert api.get("/api/v1/clock").status_code == 200  # the clock row exists
    with psycopg.connect(seeded.replace("postgresql+asyncpg", "postgresql")) as running:
        running.execute("SELECT pg_advisory_xact_lock(%s)", (LOCK_KEY,))
        body = api.post("/internal/tick", headers={"X-Tick-Secret": SECRET}).json()
        visit = api.get("/api/v1/clock")

    assert body["busy"] is True
    assert body["applied"] == 0
    assert body["agent"] is None
    assert visit.status_code == 200
