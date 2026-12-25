"""Traces: one per request, a span per node, tool and model call, and nothing private in them."""

from collections.abc import Iterator
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from langgraph.errors import GraphInterrupt
from opentelemetry.sdk.trace import ReadableSpan
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import SpanKind, StatusCode

from driftline.ai import ModelCatalog, ModelGateway, RateLimitedError, StructuredRequest
from driftline.ai.port import ModelSpec, StructuredResponse, Usage
from driftline.core import tracing
from driftline.core.correlation import CorrelationIdMiddleware
from driftline.core.tracing import TracedNode, configure, current_trace_id

_EXPORTER = InMemorySpanExporter()
configure(None, None).add_span_processor(SimpleSpanProcessor(_EXPORTER))


@pytest.fixture
def spans() -> Iterator[InMemorySpanExporter]:
    _EXPORTER.clear()
    yield _EXPORTER
    _EXPORTER.clear()


def _named(exporter: InMemorySpanExporter, name: str) -> ReadableSpan:
    [span] = [s for s in exporter.get_finished_spans() if s.name == name]
    return span


def test_there_is_no_trace_outside_a_span() -> None:
    assert current_trace_id() is None


def test_configure_makes_one_provider_and_attaches_an_exporter_once() -> None:
    first = configure(None, None)
    exporter = InMemorySpanExporter()
    assert configure(None, None, exporter) is first
    assert configure("http://127.0.0.1:1/v1/traces", "a=b") is first  # already exporting


def test_an_endpoint_builds_an_otlp_exporter_with_its_headers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    built: dict[str, Any] = {}

    class Fake(InMemorySpanExporter):
        def __init__(self, endpoint: str, headers: dict[str, str]) -> None:
            super().__init__()
            built.update(endpoint=endpoint, headers=headers)

    monkeypatch.setattr(tracing, "_exporting", False)
    monkeypatch.setattr(
        "opentelemetry.exporter.otlp.proto.http.trace_exporter.OTLPSpanExporter", Fake
    )
    configure("http://collector/v1/traces", "Authorization=Basic abc,x-tenant=d")

    assert built == {
        "endpoint": "http://collector/v1/traces",
        "headers": {"Authorization": "Basic abc", "x-tenant": "d"},
    }


async def test_a_node_span_is_named_after_the_node_and_carries_the_case(
    spans: InMemorySpanExporter,
) -> None:
    async def node(state: dict[str, Any]) -> dict[str, Any]:
        assert current_trace_id() is not None
        return {"seen": state["case_id"]}

    assert await TracedNode("plan", node)({"case_id": "c-1"}) == {"seen": "c-1"}

    span = _named(spans, "node plan")
    assert span.attributes is not None
    assert span.attributes["driftline.case_id"] == "c-1"
    assert span.status.status_code is StatusCode.UNSET


async def test_a_pause_for_approval_is_not_an_error_but_a_failure_is(
    spans: InMemorySpanExporter,
) -> None:
    async def pauses(_state: Any) -> None:
        raise GraphInterrupt(())

    async def fails(_state: Any) -> None:
        raise ValueError("boom")

    with pytest.raises(GraphInterrupt):
        await TracedNode("await_human", pauses)({"case_id": "c-1"})
    with pytest.raises(ValueError, match="boom"):
        await TracedNode("execute", fails)({})

    paused = _named(spans, "node await_human")
    assert paused.attributes is not None
    assert paused.attributes["driftline.paused"] is True
    assert paused.status.status_code is StatusCode.UNSET
    assert _named(spans, "node execute").status.status_code is StatusCode.ERROR


class _Adapter:
    def __init__(self, error: Exception | None = None) -> None:
        self.error = error

    async def generate(self, spec: ModelSpec, _request: StructuredRequest) -> StructuredResponse:
        if self.error:
            raise self.error
        return StructuredResponse('{"x": 1}', Usage(120, 30, 5), spec.model, 9.0, replayed=True)


def _gateway(adapter: _Adapter) -> ModelGateway:
    catalog = ModelCatalog(
        {"plan.strong": ModelSpec("plan.strong", "gemini", "gemini-test")}, prices={}
    )
    return ModelGateway(catalog, {"gemini": adapter})


PRIVATE_PROMPT = "Customer Maria at Rua das Flores 12 asked about her parcel"


async def test_a_model_span_follows_the_gen_ai_conventions_and_holds_no_prompt(
    spans: InMemorySpanExporter,
) -> None:
    request = StructuredRequest("instructions", (PRIVATE_PROMPT,), {"type": "object"}, "plan-v1")

    reply = await _gateway(_Adapter()).generate("plan.strong", request)

    assert reply.prompt_version == "plan-v1"
    span = _named(spans, "chat gemini-test")
    attributes = dict(span.attributes or {})
    assert attributes["gen_ai.operation.name"] == "chat"
    assert attributes["gen_ai.system"] == "gemini"
    assert attributes["gen_ai.request.model"] == "gemini-test"
    assert attributes["gen_ai.usage.input_tokens"] == 120
    assert attributes["gen_ai.usage.output_tokens"] == 35
    assert attributes["driftline.replayed"] is True
    assert attributes["driftline.prompt_version"] == "plan-v1"
    assert not any(PRIVATE_PROMPT in str(value) for value in attributes.values())


async def test_a_failed_model_call_marks_its_span(spans: InMemorySpanExporter) -> None:
    request = StructuredRequest("i", ("p",), {"type": "object"}, "plan-v1")
    with pytest.raises(RateLimitedError):
        await _gateway(_Adapter(RateLimitedError("429"))).generate("plan.strong", request)

    span = _named(spans, "chat gemini-test")
    assert span.status.status_code is StatusCode.ERROR
    assert span.status.description == "RateLimitedError"


def _app() -> FastAPI:
    app = FastAPI()

    @app.get("/orders/{order_id}")
    async def order(order_id: str) -> dict[str, str | None]:
        return {"order": order_id, "trace": current_trace_id()}

    @app.get("/broken")
    async def broken() -> None:
        raise RuntimeError("nope")

    app.add_middleware(CorrelationIdMiddleware)
    return app


def _server(exporter: InMemorySpanExporter, name: str) -> ReadableSpan:
    [span] = [
        s for s in exporter.get_finished_spans() if s.name == name and s.kind is SpanKind.SERVER
    ]
    return span


def test_each_request_gets_a_server_span_by_route_with_its_status_and_correlation_id(
    spans: InMemorySpanExporter,
) -> None:
    client = TestClient(_app(), raise_server_exceptions=False)

    body = client.get("/orders/abc", headers={"X-Correlation-ID": "abcdef1234"}).json()
    assert client.get("/broken").status_code == 500

    span = _server(spans, "GET /orders/{order_id}")  # the route, not the order's id
    attributes = dict(span.attributes or {})
    assert attributes["http.response.status_code"] == 200
    assert attributes["driftline.correlation_id"] == "abcdef1234"
    assert body["trace"] == format(span.context.trace_id, "032x")
    assert _server(spans, "GET /broken").status.status_code is StatusCode.ERROR
