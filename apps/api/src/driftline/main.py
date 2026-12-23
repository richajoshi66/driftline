"""Application factory.

Run locally from ``apps/api``::

    uv run uvicorn driftline.main:create_app --factory --reload
"""

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from driftline import __version__
from driftline.core.correlation import CorrelationIdMiddleware
from driftline.core.errors import UnhandledErrorMiddleware, register_error_handlers
from driftline.core.logs import configure_logging
from driftline.core.settings import Settings, get_settings
from driftline.features.health import router as health_router
from driftline.features.models import load_registry
from driftline.features.models import router as models_router


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build the API. Tests pass their own settings; production reads the environment."""
    settings = settings or get_settings()
    configure_logging(settings.log_level)

    app = FastAPI(title="Driftline API", version=__version__, redoc_url=None)
    app.state.settings = settings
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
    return app
