"""Application factory.

Run locally from ``apps/api``::

    uv run uvicorn driftline.main:create_app --factory --reload
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from driftline import __version__
from driftline.core.correlation import CorrelationIdMiddleware
from driftline.core.db import create_engine, make_sessionmaker
from driftline.core.errors import UnhandledErrorMiddleware, register_error_handlers
from driftline.core.logs import configure_logging
from driftline.core.settings import Settings, get_settings
from driftline.features.clock import internal_router as tick_router
from driftline.features.clock import router as clock_router
from driftline.features.health import router as health_router
from driftline.features.models import load_registry
from driftline.features.models import router as models_router
from driftline.features.shipments import router as shipments_router


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build the API. Tests pass their own settings; production reads the environment."""
    settings = settings or get_settings()
    configure_logging(settings.log_level)

    engine = create_engine(settings)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        yield
        if engine is not None:
            await engine.dispose()

    app = FastAPI(title="Driftline API", version=__version__, redoc_url=None, lifespan=lifespan)
    app.state.settings = settings
    app.state.sessionmaker = None if engine is None else make_sessionmaker(engine)
    # Fails start-up if any released artefact differs from its manifest.
    app.state.models = load_registry(settings.models_dir)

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
    return app
