"""Application factory.

Run locally from ``apps/api``::

    uv run uvicorn driftline.main:create_app --factory --reload

On Windows add ``--loop asyncio:SelectorEventLoop``: the agent's checkpointer
uses psycopg, whose async mode does not run on Windows' default event loop.
"""

import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from driftline import __version__
from driftline.agents.runner import build_agent, postgres_checkpointer
from driftline.core.correlation import CorrelationIdMiddleware
from driftline.core.db import create_engine, make_sessionmaker
from driftline.core.errors import UnhandledErrorMiddleware, register_error_handlers
from driftline.core.logs import configure_logging
from driftline.core.settings import Settings, get_settings
from driftline.core.tracing import configure
from driftline.features.cases import router as cases_router
from driftline.features.clock import internal_router as tick_router
from driftline.features.clock import router as clock_router
from driftline.features.guests import router as guests_router
from driftline.features.health import router as health_router
from driftline.features.models import load_registry, load_report
from driftline.features.models import router as models_router
from driftline.features.replays import load_replays
from driftline.features.replays import router as replays_router
from driftline.features.shipments import router as shipments_router
from driftline.ml.paths import repo_root, reports_dir


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build the API. Tests pass their own settings; production reads the environment."""
    settings = settings or get_settings()
    configure_logging(settings.log_level)
    headers = settings.otel_headers.get_secret_value() if settings.otel_headers else None
    configure(settings.otel_endpoint, headers)

    engine = create_engine(settings)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        if engine is None or settings.database_url is None:
            yield
            return
        url = settings.database_url.get_secret_value()
        try:
            async with postgres_checkpointer(url) as checkpointer:
                app.state.agent = build_agent(settings, app.state.sessionmaker, checkpointer)
                yield
                app.state.agent = None
        finally:
            await engine.dispose()

    app = FastAPI(title="Driftline API", version=__version__, redoc_url=None, lifespan=lifespan)
    app.state.settings = settings
    # Signs session cookies. Unset locally, a per-process secret: sessions end on restart.
    app.state.session_secret = (
        settings.session_secret.get_secret_value().encode()
        if settings.session_secret
        else secrets.token_bytes(32)
    )
    app.state.sessionmaker = None if engine is None else make_sessionmaker(engine)
    # The agent needs the checkpointer's connection pool, so it starts with the app.
    app.state.agent = None
    # Fails start-up if any released artefact differs from its manifest.
    app.state.models = load_registry(settings.models_dir)
    app.state.model_report = load_report(settings.reports_dir or reports_dir())
    app.state.replays = load_replays(
        settings.replays_dir or repo_root() / "apps" / "api" / "evals" / "agent" / "replays"
    )

    register_error_handlers(app)
    # The last middleware added is the outermost, so the correlation id is set
    # before the error boundary runs and is present on every error response.
    app.add_middleware(UnhandledErrorMiddleware)
    app.add_middleware(CorrelationIdMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(settings.cors_origins),
        allow_methods=["GET", "POST"],
        allow_headers=["Content-Type", "X-Correlation-Id", "X-CSRF-Token"],
        expose_headers=["X-Correlation-Id"],
    )

    app.include_router(health_router)
    app.include_router(models_router)
    app.include_router(clock_router)
    app.include_router(tick_router)
    app.include_router(shipments_router)
    app.include_router(cases_router)
    app.include_router(guests_router)
    app.include_router(replays_router)
    return app
