"""Tracing setup and HTTP request spans: no exporter by default, no sensitive attributes."""

from types import SimpleNamespace

import pytest
from fastapi import APIRouter, FastAPI, WebSocket
from fastapi.testclient import TestClient
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import StatusCode

from app.main import create_app
from app.observability import setup, tracing
from app.observability.middleware import RequestSpanMiddleware

SECRET = "tok-SECRET-123"


@pytest.fixture
def exported(monkeypatch):
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    monkeypatch.setattr(tracing, "_tracer", provider.get_tracer("test"))
    return exporter


@pytest.fixture
def installed(monkeypatch):
    providers = []
    monkeypatch.setattr(setup, "_provider", None)
    monkeypatch.setattr(setup.trace, "set_tracer_provider", providers.append)
    yield providers
    for provider in providers:
        provider.shutdown()


@pytest.mark.parametrize("value", [None, "", "   "])
def test_without_endpoint_tracing_is_a_no_op(monkeypatch, installed, value):
    if value is None:
        monkeypatch.delenv("OTEL_EXPORTER_OTLP_ENDPOINT", raising=False)
    else:
        monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", value)
    assert setup.configure_tracing() is False
    assert installed == []


def test_with_endpoint_installs_the_otlp_http_exporter_once(monkeypatch, installed):
    exporters = []

    def fake_exporter():
        exporters.append(InMemorySpanExporter())
        return exporters[-1]

    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://collector:4318")
    monkeypatch.delenv("OTEL_SERVICE_NAME", raising=False)
    monkeypatch.setattr(setup, "OTLPSpanExporter", fake_exporter)
    assert setup.configure_tracing() is True
    assert setup.configure_tracing() is True
    assert len(installed) == 1 and len(exporters) == 1
    assert installed[0].resource.attributes["service.name"] == "agente-inteligente"
    assert setup.OTLPSpanExporter is fake_exporter


def test_default_exporter_is_otlp_over_http():
    assert setup.OTLPSpanExporter.__module__.startswith("opentelemetry.exporter.otlp.proto.http")


def _traced_app() -> FastAPI:
    app = FastAPI()
    router = APIRouter(prefix="/things")

    @router.get("/{thing_id}")
    def read(thing_id: str):
        with tracing.span("inner"):
            return {"id": thing_id}

    @router.get("/boom/now")
    def boom():
        raise ValueError(f"prompt con {SECRET}")

    app.include_router(router)

    @app.websocket("/ws")
    async def ws(websocket: WebSocket):
        await websocket.accept()
        await websocket.send_text("ok")
        await websocket.close()

    app.add_middleware(RequestSpanMiddleware)
    return app


def _dump(spans) -> str:
    return repr(
        [
            (
                s.name,
                dict(s.attributes),
                s.status.description,
                [(e.name, dict(e.attributes)) for e in s.events],
            )
            for s in spans
        ]
    )


def test_request_span_uses_the_route_template_and_nothing_sensitive(exported):
    response = TestClient(_traced_app()).get(
        f"/things/ana@example.com?token={SECRET}", headers={"Authorization": f"Bearer {SECRET}"}
    )
    assert response.status_code == 200
    spans = {s.name: s for s in exported.get_finished_spans()}
    request = spans["GET /things/{thing_id}"]
    assert dict(request.attributes) == {
        "http.request.method": "GET",
        "http.route": "/things/{thing_id}",
        "http.response.status_code": 200,
    }
    assert spans["inner"].parent.span_id == request.context.span_id
    text = _dump(spans.values())
    assert SECRET not in text and "ana@example.com" not in text


def test_unmatched_path_is_not_recorded(exported):
    assert TestClient(_traced_app()).get(f"/nope/{SECRET}?t={SECRET}").status_code == 404
    (request,) = exported.get_finished_spans()
    assert request.name == "GET"
    assert dict(request.attributes) == {
        "http.request.method": "GET",
        "http.response.status_code": 404,
    }


def test_unknown_method_is_normalized(exported):
    TestClient(_traced_app()).request("SECRETVERB", "/nope")
    (request,) = exported.get_finished_spans()
    assert request.attributes["http.request.method"] == "_OTHER"


def test_failure_marks_the_span_without_the_exception_message(exported):
    client = TestClient(_traced_app(), raise_server_exceptions=False)
    assert client.get("/things/boom/now").status_code == 500
    (request,) = exported.get_finished_spans()
    assert request.status.status_code is StatusCode.ERROR
    assert request.attributes["http.response.status_code"] == 500
    assert request.attributes["error.type"] == "ValueError"
    assert SECRET not in _dump([request])


def test_span_helper_never_records_exception_messages(exported):
    with pytest.raises(RuntimeError), tracing.span("llm", model="m"):
        raise RuntimeError(SECRET)
    (current,) = exported.get_finished_spans()
    assert current.status.status_code is StatusCode.ERROR
    assert current.attributes["error.type"] == "RuntimeError"
    assert SECRET not in _dump([current])


def test_websocket_connections_are_not_traced(exported):
    with TestClient(_traced_app()).websocket_connect(f"/ws?token={SECRET}") as socket:
        assert socket.receive_text() == "ok"
    assert exported.get_finished_spans() == ()


def test_create_app_configures_tracing_and_registers_the_middleware(monkeypatch, exported):
    calls = []
    monkeypatch.setattr("app.main.configure_tracing", lambda: calls.append(SimpleNamespace()))
    app = create_app()
    assert len(calls) == 1
    assert TestClient(app).get("/admin/ui?token=abc").status_code == 200
    (request,) = exported.get_finished_spans()
    assert request.name == "GET /admin/ui" and "abc" not in _dump([request])


def test_shutdown_flushes_buffered_spans(monkeypatch):
    flushed = []
    provider = SimpleNamespace(force_flush=lambda timeout_millis: flushed.append(timeout_millis))
    monkeypatch.delenv("OTEL_EXPORTER_OTLP_ENDPOINT", raising=False)
    monkeypatch.setattr(setup, "_provider", provider)
    with TestClient(create_app()):
        assert flushed == []
    assert len(flushed) == 1
