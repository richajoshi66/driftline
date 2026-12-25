"""Traces with OpenTelemetry: one per request, with a span per graph node, tool call and model call.

FastAPI makes the request's server span itself once a tracer provider is
installed (named by the route template, not the raw path; it also records the
query string, and no query parameter of this API carries personal data); the
correlation id middleware adds the correlation id to it. This module adds the agent's spans.

Model-call spans carry the generative-AI semantic conventions (``gen_ai.*``):
the provider, the requested and responding model, and token counts. Spans are
always created, so each case step records the trace it ran under and the
console can show it. They leave the process only when
``DRIFTLINE_OTEL_ENDPOINT`` is set, over OTLP/HTTP (Langfuse and most backends
accept it), with ``DRIFTLINE_OTEL_HEADERS`` for its authentication. Spans carry
identifiers and counts, never prompts, messages or personal data.
"""

from collections.abc import Awaitable, Callable
from typing import Any

from langgraph.errors import GraphBubbleUp
from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, SpanExporter
from opentelemetry.trace import Status, StatusCode

SERVICE = "driftline-api"
_provider: TracerProvider | None = None
_exporting = False


def configure(
    endpoint: str | None, headers: str | None, exporter: SpanExporter | None = None
) -> TracerProvider:
    """Install the process's tracer provider, and an exporter if there is somewhere to send to.

    Safe to call more than once: the provider is made once (OpenTelemetry allows
    one per process) and an exporter is attached once. ``headers`` is
    ``key=value`` pairs separated by commas, as OTLP's own variable takes them.
    """
    global _provider, _exporting  # one provider per process, as OpenTelemetry expects
    if _provider is None:
        _provider = TracerProvider(resource=Resource.create({"service.name": SERVICE}))
        trace.set_tracer_provider(_provider)
    if exporter is None and endpoint:
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import (
            OTLPSpanExporter,
        )

        pairs = dict(part.split("=", 1) for part in (headers or "").split(",") if "=" in part)
        exporter = OTLPSpanExporter(endpoint=endpoint, headers=pairs)
    if exporter is not None and not _exporting:
        _provider.add_span_processor(BatchSpanProcessor(exporter))
        _exporting = True
    return _provider


def tracer() -> trace.Tracer:
    """The package's tracer. Spans get real ids even with nowhere to export them,
    so every case step can record its trace."""
    return configure(None, None).get_tracer("driftline")


def current_trace_id() -> str | None:
    """The hex id of the trace the caller runs under, or ``None`` outside any span."""
    context = trace.get_current_span().get_span_context()
    return format(context.trace_id, "032x") if context.is_valid else None


class TracedNode:
    """A graph node wrapped in a span named after it.

    A pause for approval reaches here as LangGraph's interrupt, an exception that
    is control flow, not failure: it ends the span without an error status.
    """

    def __init__(self, name: str, node: Callable[[Any], Awaitable[Any]]) -> None:
        self._name = name
        self._node = node

    async def __call__(self, state: Any) -> Any:
        with tracer().start_as_current_span(
            f"node {self._name}", record_exception=False, set_status_on_exception=False
        ) as span:
            span.set_attribute("driftline.node", self._name)
            if isinstance(state, dict) and "case_id" in state:
                span.set_attribute("driftline.case_id", str(state["case_id"]))
            try:
                return await self._node(state)
            except GraphBubbleUp:
                span.set_attribute("driftline.paused", True)
                raise
            except Exception as error:
                span.record_exception(error)
                span.set_status(Status(StatusCode.ERROR, type(error).__name__))
                raise
