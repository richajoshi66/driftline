"""Fixtures for tests that need PostgreSQL.

They run against ``DRIFTLINE_TEST_DATABASE_URL`` (locally the ``driftline_test``
database of ``scripts/dev_db.py``; in CI a service container). The schema is
built once per session with the real Alembic migrations, and every table is
emptied before each test. Without the variable these tests are skipped.
"""

import asyncio
from collections.abc import AsyncIterator
from datetime import date
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from driftline.core.settings import Settings

API_ROOT = Path(__file__).resolve().parents[2]
TABLES = "outbox, risk_scores, shipment_events, shipments, sim_clock, replay_orders"


def alembic_config(url: str) -> Config:
    """A config without the ini file, so migrations do not reconfigure test logging."""
    config = Config()
    config.set_main_option("script_location", str(API_ROOT / "migrations"))
    config.attributes["url"] = url
    return config


@pytest.fixture(scope="session")
def database_url() -> str:
    url = Settings(_env_file=None).test_database_url
    if url is None:
        pytest.skip("DRIFTLINE_TEST_DATABASE_URL is not set")
    return url.get_secret_value()


@pytest.fixture(scope="session")
def migrated(database_url: str) -> str:
    command.upgrade(alembic_config(database_url), "head")
    return database_url


async def _empty(url: str) -> None:
    engine = create_async_engine(url, poolclass=NullPool)
    async with engine.begin() as connection:
        await connection.execute(text(f"TRUNCATE {TABLES} CASCADE"))
    await engine.dispose()


@pytest.fixture
def empty_db(migrated: str) -> str:
    asyncio.run(_empty(migrated))
    return migrated


@pytest.fixture
async def session(empty_db: str) -> AsyncIterator[AsyncSession]:
    engine = create_async_engine(empty_db, poolclass=NullPool)
    async with AsyncSession(engine, expire_on_commit=False) as db_session:
        yield db_session
    await engine.dispose()


def replay_settings(url: str, **overrides: object) -> Settings:
    """A replay over February and March 2018 of the random test world."""
    values: dict[str, object] = {
        "env": "test",
        "database_url": url,
        "sim_window_start": date(2018, 2, 1),
        "sim_window_days": 56,
        "sim_speed": 3600.0,
        "sim_visit_tick_seconds": 0.0,
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)  # type: ignore[arg-type]
