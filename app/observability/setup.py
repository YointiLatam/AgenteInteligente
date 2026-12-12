"""OpenTelemetry provider setup. Spans leave the process only when an OTLP endpoint is set."""

from __future__ import annotations

import os

from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

SERVICE_NAME = "agente-inteligente"

# The OpenTelemetry global provider can only be installed once per process.
_provider: TracerProvider | None = None


def configure_tracing() -> bool:
    """Install the OTLP/HTTP exporter if ``OTEL_EXPORTER_OTLP_ENDPOINT`` is set, else do nothing.

    The standard ``OTEL_*`` variables are read from the process environment (not ``.env``); the
    exporter itself consumes the endpoint, headers and timeout.
    """
    global _provider
    if not os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT", "").strip():
        return False
    if _provider is None:
        attributes = {} if os.environ.get("OTEL_SERVICE_NAME") else {"service.name": SERVICE_NAME}
        _provider = TracerProvider(resource=Resource.create(attributes))
        _provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
        trace.set_tracer_provider(_provider)
    return True


def flush_tracing() -> None:
    """Export buffered spans. SIGTERM skips ``atexit``, so shutdown has to ask for it."""
    if _provider is not None:
        _provider.force_flush(timeout_millis=5_000)
