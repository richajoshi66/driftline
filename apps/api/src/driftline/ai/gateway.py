"""One entry point for model calls: resolve the logical name, pick the adapter, call it.

Every model call in the codebase goes through ``ModelGateway.generate``, so this
is the one place that knows which model answered, what it used and what that
would cost on a paid tier. The case timeline and the cost ledger read ``Reply``.
"""

from collections.abc import Mapping
from dataclasses import dataclass

from driftline.ai.catalog import ModelCatalog
from driftline.ai.port import (
    ConfigurationError,
    ModelSpec,
    StructuredModel,
    StructuredRequest,
    StructuredResponse,
)


@dataclass(frozen=True)
class Reply:
    spec: ModelSpec
    response: StructuredResponse
    estimated_cost_usd: float | None
    """At the catalogue's published price; ``None`` when the model has no price."""


class ModelGateway:
    def __init__(self, catalog: ModelCatalog, adapters: Mapping[str, StructuredModel]) -> None:
        self._catalog = catalog
        self._adapters = dict(adapters)

    async def generate(self, logical_name: str, request: StructuredRequest) -> Reply:
        spec = self._catalog.resolve(logical_name)
        adapter = self._adapters.get(spec.provider)
        if adapter is None:
            raise ConfigurationError(
                f"no adapter for provider {spec.provider!r} (model {logical_name!r})"
            )
        response = await adapter.generate(spec, request)
        price = self._catalog.price(spec.model)
        cost = price.cost_usd(response.usage) if price is not None else None
        return Reply(spec, response, cost)
