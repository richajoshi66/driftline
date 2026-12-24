"""Alembic environment. The database URL comes from application settings."""

import asyncio
from logging.config import fileConfig

from alembic import context
from sqlalchemy.ext.asyncio import create_async_engine

from driftline.cases import tables as case_tables  # noqa: F401 - registers the tables
from driftline.core.db import Base
from driftline.core.settings import Settings
from driftline.events import tables as event_tables  # noqa: F401 - registers the tables
from driftline.sim import outside as outside_tables  # noqa: F401 - registers the tables
from driftline.sim import tables as sim_tables  # noqa: F401 - registers the tables

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name, disable_existing_loggers=False)

target_metadata = Base.metadata

# LangGraph's checkpointer creates and migrates its own tables (``setup()``);
# Alembic leaves them alone rather than proposing to drop them.
LANGGRAPH_TABLES = frozenset(
    {"checkpoints", "checkpoint_blobs", "checkpoint_writes", "checkpoint_migrations"}
)


def _include_name(name: str | None, type_: str, _parent: object) -> bool:
    return not (type_ == "table" and name in LANGGRAPH_TABLES)


def _url() -> str:
    explicit = config.attributes.get("url")
    if explicit:
        return str(explicit)
    url = Settings().database_url
    if url is None:
        raise SystemExit("DRIFTLINE_DATABASE_URL is not set")
    return url.get_secret_value()


def _run(connection: object) -> None:
    context.configure(
        connection=connection,  # type: ignore[arg-type]
        target_metadata=target_metadata,
        include_name=_include_name,  # type: ignore[arg-type]
    )
    with context.begin_transaction():
        context.run_migrations()


async def _online() -> None:
    engine = create_async_engine(_url())
    async with engine.connect() as connection:
        await connection.run_sync(_run)
    await engine.dispose()


if context.is_offline_mode():
    context.configure(url=_url(), target_metadata=target_metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()
else:
    asyncio.run(_online())
