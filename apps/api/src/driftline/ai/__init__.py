"""Language-model calls: the port, the catalogue, the gateway, and how they are wired.

``build_gateway`` is the only place that chooses between replaying recordings and
calling a provider, so tests and the deployed demo replay what was recorded and
need no key, and a live run is a configuration change.
"""

from pathlib import Path

from driftline.ai.adapters.gemini import GeminiAdapter
from driftline.ai.cassette import CassetteModel, Mode, request_key
from driftline.ai.catalog import ModelCatalog, Price
from driftline.ai.gateway import ModelGateway, Reply
from driftline.ai.port import (
    BudgetExhaustedError,
    ConfigurationError,
    InvalidResponseError,
    MissingRecordingError,
    ModelError,
    ModelSpec,
    ModelUnavailableError,
    RateLimitedError,
    StructuredModel,
    StructuredRequest,
    StructuredResponse,
    Usage,
)

__all__ = [
    "BudgetExhaustedError",
    "CassetteModel",
    "ConfigurationError",
    "InvalidResponseError",
    "MissingRecordingError",
    "Mode",
    "ModelCatalog",
    "ModelError",
    "ModelGateway",
    "ModelSpec",
    "ModelUnavailableError",
    "Price",
    "RateLimitedError",
    "Reply",
    "StructuredModel",
    "StructuredRequest",
    "StructuredResponse",
    "Usage",
    "build_gateway",
    "request_key",
]


def build_gateway(
    catalog: ModelCatalog, cassettes: Path, mode: Mode, gemini_api_key: str | None
) -> ModelGateway:
    """Replay needs no key. Record and live call Gemini, so they refuse to start without one."""
    inner: StructuredModel | None = None
    if mode != "replay":
        if not gemini_api_key:
            raise ConfigurationError(
                f"model mode {mode!r} calls Gemini: set DRIFTLINE_GEMINI_API_KEY in apps/api/.env"
            )
        inner = GeminiAdapter(gemini_api_key)
    return ModelGateway(catalog, {"gemini": CassetteModel(cassettes, mode, inner)})
