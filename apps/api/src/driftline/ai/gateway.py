"""One entry point for model calls: resolve the logical name, pick the adapter, call it.

Every model call in the codebase goes through ``ModelGateway.generate``, so this
is the one place that knows which model answered, what it used and what that
would cost on a paid tier. The case timeline and the cost ledger read ``Reply``.
Each call is a span with the generative-AI semantic conventions (``gen_ai.*``):
counts and names only, never the prompt or the reply.
"""

from collections.abc import Mapping
from dataclasses import dataclass

from opentelemetry.trace import SpanKind, Status, StatusCode

from driftline.ai.catalog import ModelCatalog
from driftline.ai.port import (
    ConfigurationError,
    ModelError,
    ModelSpec,
    StructuredModel,
    StructuredRequest,
    StructuredResponse,
)
from driftline.core.tracing import tracer


@dataclass(frozen=True)
class Reply:
    spec: ModelSpec
    response: StructuredResponse
    estimated_cost_usd: float | None
    """At the catalogue's published price; ``None`` when the model has no price."""
    prompt_version: str | None = None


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
        with tracer().start_as_current_span(f"chat {spec.model}", kind=SpanKind.CLIENT) as span:
            span.set_attributes(
                {
                    "gen_ai.operation.name": "chat",
                    "gen_ai.system": spec.provider,
                    "gen_ai.request.model": spec.model,
                    "driftline.logical_model": logical_name,
                    "driftline.prompt_version": request.prompt_version,
                }
            )
            try:
                response = await adapter.generate(spec, request)
            except ModelError as error:
                span.set_status(Status(StatusCode.ERROR, type(error).__name__))
                raise
            usage = response.usage
            span.set_attributes(
                {
                    "gen_ai.response.model": response.provider_model,
                    "gen_ai.usage.input_tokens": usage.input_tokens,
                    "gen_ai.usage.output_tokens": usage.output_tokens + usage.thinking_tokens,
                    "driftline.replayed": response.replayed,
                }
            )
        price = self._catalog.price(spec.model)
        cost = price.cost_usd(response.usage) if price is not None else None
        return Reply(spec, response, cost, request.prompt_version)
