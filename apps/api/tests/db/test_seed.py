import asyncio
from pathlib import Path

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from driftline.core.settings import Settings
from driftline.sim import Window, world
from driftline.sim.tables import ReplayOrder
from tests.db.conftest import replay_settings
from tests.ml.test_features import random_world
from tests.ml.world import write_csvs


def test_seeding_needs_a_database(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(world, "Settings", lambda: Settings(_env_file=None, database_url=None))

    assert world.main(["seed"]) == 2


async def _count(url: str) -> int:
    engine = create_async_engine(url, poolclass=NullPool)
    async with AsyncSession(engine) as session:
        loaded = (await session.execute(select(func.count(ReplayOrder.order_id)))).scalar_one()
    await engine.dispose()
    return loaded


def test_seeding_loads_the_window_from_the_raw_files(
    empty_db: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    raw = random_world(7, size=200)
    write_csvs(raw, tmp_path)
    settings = replay_settings(empty_db)
    monkeypatch.setattr(world, "Settings", lambda: settings)

    assert world.main(["seed", "--data", str(tmp_path)]) == 0

    window = Window(settings.sim_window_start, settings.sim_window_days)
    expected = len(world.prepare(raw, window))
    assert asyncio.run(_count(empty_db)) == expected > 0
