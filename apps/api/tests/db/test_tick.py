import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from driftline.cases.tables import Case
from driftline.events import Outbox, RiskScore, Shipment, ShipmentEvent
from driftline.features.models import load_registry
from driftline.sim import ModelLookup, maybe_tick, tick, window_of
from driftline.sim.tables import ReplayOrder, SimClock
from driftline.sim.tick import LOCK_KEY
from driftline.sim.world import load, prepare, restart
from tests.db.conftest import replay_settings
from tests.ml.test_features import random_world

STARTED = datetime(2026, 12, 24, 9, 0, tzinfo=UTC)
REGISTRY = load_registry()


def models() -> ModelLookup:
    return lambda moment, at: REGISTRY.in_service(moment, at).artefact


def after(dataset_hours: float) -> datetime:
    """The wall instant at which the replay (at 3,600x) has run ``dataset_hours``."""
    return STARTED + timedelta(seconds=dataset_hours)


@pytest.fixture
async def world(session: AsyncSession, empty_db: str) -> list[dict[str, Any]]:
    settings = replay_settings(empty_db)
    rows = prepare(random_world(7, size=400), window_of(settings))
    await load(session, rows)
    return rows


async def _count(session: AsyncSession, column: Any, *where: Any) -> int:
    return int((await session.execute(select(func.count(column)).where(*where))).scalar_one())


async def test_a_tick_applies_exactly_the_events_before_the_clock(
    session: AsyncSession, empty_db: str, world: list[dict[str, Any]]
) -> None:
    settings = replay_settings(empty_db)
    await tick(session, settings, models(), STARTED)
    result = await tick(session, settings, models(), after(24 * 10))

    window = window_of(settings)
    position = window.begins + timedelta(hours=240)
    assert result.position == position
    assert result.caught_up
    events = (await session.execute(select(ShipmentEvent))).scalars().all()
    assert events
    assert all(window.begins <= e.occurred_at < position for e in events)
    expected = sum(1 for r in world if window.begins <= r["purchased_at"] < position)
    assert await _count(session, Shipment.order_id) == expected
    for e in events:
        script = next(r for r in world if r["order_id"] == e.order_id)
        if e.kind == "delivered":
            assert e.occurred_at == script["delivered_at"]
        if e.kind == "exception":
            assert e.occurred_at == script["promised_end"]
            assert (
                script["delivered_at"] is None or script["delivered_at"] >= script["promised_end"]
            )


@pytest.mark.usefixtures("world")
async def test_every_score_comes_from_the_model_in_service_at_its_instant(
    session: AsyncSession, empty_db: str
) -> None:
    settings = replay_settings(empty_db)
    await tick(session, settings, models(), STARTED)
    await tick(session, settings, models(), after(24 * 40))

    scores = (await session.execute(select(RiskScore))).scalars().all()
    assert {s.moment for s in scores} == {"ordered", "handed_to_carrier"}
    for s in scores:
        assert s.model_version == REGISTRY.in_service(s.moment, s.scored_at).artefact.version
        assert len(s.top_factors) == 3
    versions = {s.model_version.split("@")[1] for s in scores}
    assert {"2018-02", "2018-03"} <= versions


@pytest.mark.usefixtures("world")
async def test_a_handover_after_the_promised_day_is_late_by_rule_and_not_scored(
    session: AsyncSession, empty_db: str
) -> None:
    settings = replay_settings(empty_db)
    await tick(session, settings, models(), STARTED)
    await tick(session, settings, models(), after(24 * 55))

    rule = (await session.execute(select(Shipment).where(Shipment.late_by_rule))).scalars().all()
    assert rule
    for shipment in rule:
        assert shipment.p_late is None
        handed = await _count(
            session,
            RiskScore.order_id,
            RiskScore.order_id == shipment.order_id,
            RiskScore.moment == "handed_to_carrier",
        )
        assert handed == 0


@pytest.mark.usefixtures("world")
async def test_ticking_twice_at_one_instant_applies_nothing_new(
    session: AsyncSession, empty_db: str
) -> None:
    settings = replay_settings(empty_db)
    await tick(session, settings, models(), STARTED)
    await tick(session, settings, models(), after(24 * 7))
    before = await _count(session, ShipmentEvent.id)

    again = await tick(session, settings, models(), after(24 * 7))

    assert again.applied == 0
    assert await _count(session, ShipmentEvent.id) == before


@pytest.mark.usefixtures("world")
async def test_a_capped_catch_up_ends_in_the_same_world(
    session: AsyncSession, empty_db: str
) -> None:
    capped = replay_settings(empty_db, sim_max_events_per_tick=25)
    await tick(session, capped, models(), STARTED)
    ticks = 0
    while not (await tick(session, capped, models(), after(24 * 20))).caught_up:
        ticks += 1
        assert ticks < 200
    assert ticks > 1
    capped_log = {
        (e.order_id, e.kind, e.occurred_at)
        for e in (await session.execute(select(ShipmentEvent))).scalars()
    }
    capped_scores = {
        (s.order_id, s.moment, round(s.p_late, 12))
        for s in (await session.execute(select(RiskScore))).scalars()
    }

    # Changing a replay setting starts a new world; a longer window changes nothing
    # in its first 20 days.
    whole = replay_settings(empty_db, sim_window_days=57)
    await tick(session, whole, models(), STARTED)
    await tick(session, whole, models(), after(24 * 20))
    assert capped_log == {
        (e.order_id, e.kind, e.occurred_at)
        for e in (await session.execute(select(ShipmentEvent))).scalars()
    }
    assert capped_scores == {
        (s.order_id, s.moment, round(s.p_late, 12))
        for s in (await session.execute(select(RiskScore))).scalars()
    }


@pytest.mark.usefixtures("world")
async def test_when_the_window_ends_the_world_starts_again(
    session: AsyncSession, empty_db: str
) -> None:
    settings = replay_settings(empty_db)
    await tick(session, settings, models(), STARTED)
    await tick(session, settings, models(), after(24 * 30))

    looped = await tick(session, settings, models(), after(24 * 56 + 24 * 2))

    assert looped.epoch == 2
    assert looped.restarted
    epochs = {s.epoch for s in (await session.execute(select(Shipment))).scalars()}
    assert epochs == {2}
    notes = (await session.execute(select(Outbox).order_by(Outbox.id))).scalars().all()
    assert notes[0].kind == "clock.restarted"
    assert {n.epoch for n in notes} == {2}


@pytest.mark.usefixtures("world")
async def test_every_event_is_announced_in_order_on_the_outbox(
    session: AsyncSession, empty_db: str
) -> None:
    settings = replay_settings(empty_db)
    await tick(session, settings, models(), STARTED)
    await tick(session, settings, models(), after(24 * 14))

    every = (await session.execute(select(Outbox).order_by(Outbox.id))).scalars().all()
    events = await _count(session, ShipmentEvent.id)
    assert every[0].kind == "clock.restarted"
    notes = [n for n in every[1:] if n.kind != "case.opened"]
    assert len(notes) == events
    assert len(every) - 1 - len(notes) == await _count(session, Case.id)
    times = [n.payload["at"] for n in notes]
    assert times == sorted(times)
    scored = [n for n in notes if n.kind == "risk.updated"]
    assert scored
    assert all(0 <= n.payload["p_late"] <= 1 for n in scored)


@pytest.mark.usefixtures("world")
async def test_a_visit_ticks_only_if_none_ran_recently(
    session: AsyncSession, empty_db: str
) -> None:
    settings = replay_settings(empty_db, sim_visit_tick_seconds=5.0)

    assert await maybe_tick(session, settings, models(), STARTED) is not None
    assert await maybe_tick(session, settings, models(), STARTED + timedelta(seconds=2)) is None
    assert await maybe_tick(session, settings, models(), STARTED + timedelta(seconds=6)) is not None


@pytest.mark.usefixtures("world")
async def test_a_visit_and_the_scheduler_do_not_wait_for_a_running_tick(
    session: AsyncSession, empty_db: str
) -> None:
    settings = replay_settings(empty_db, sim_visit_tick_seconds=0.0)
    engine = create_async_engine(empty_db, poolclass=NullPool)
    async with AsyncSession(engine) as running, AsyncSession(engine) as first:
        # Before the first tick there is nothing to read: the first visit waits.
        await running.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": LOCK_KEY})
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(maybe_tick(first, settings, models(), STARTED), 0.5)
        await running.rollback()

        assert await maybe_tick(session, settings, models(), STARTED) is not None
        await running.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": LOCK_KEY})
        assert await maybe_tick(session, settings, models(), after(5)) is None
        assert await tick(session, settings, models(), after(5), wait=False) is None
        await running.rollback()

    assert await tick(session, settings, models(), after(5), wait=False) is not None
    await engine.dispose()


async def test_a_restart_empties_the_world_and_keeps_the_script(
    session: AsyncSession, empty_db: str, world: list[dict[str, Any]]
) -> None:
    settings = replay_settings(empty_db)
    await tick(session, settings, models(), STARTED)
    await tick(session, settings, models(), after(24 * 10))
    assert await _count(session, Shipment.order_id) > 0

    await restart(session)

    assert await _count(session, Shipment.order_id) == 0
    assert await _count(session, Outbox.id) == 0
    assert await _count(session, SimClock.id) == 0
    assert await _count(session, ReplayOrder.order_id) == len(world)
    again = await tick(session, settings, models(), after(24 * 11))
    assert (again.epoch, again.applied) == (1, 0)


async def test_the_script_holds_every_window_order_with_as_of_features(
    session: AsyncSession, world: list[dict[str, Any]]
) -> None:
    stored = (await session.execute(select(ReplayOrder))).scalars().all()
    assert len(stored) == len(world)
    features = set(REGISTRY.in_service("ordered", datetime(2018, 3, 1)).artefact.feature_names)
    for row in stored:
        assert features <= set(row.features_ordered)
        if row.features_handed is not None:
            assert row.handed_at is not None
            assert row.handed_at < row.promised_end
