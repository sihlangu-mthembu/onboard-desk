"""OpenTelemetry for the portal. Off unless OTEL_EXPORTER_OTLP_ENDPOINT (or ..._TRACES_ENDPOINT) is set; then every
request, every run of the rules engine and every assistant reply becomes a span, sent over OTLP/HTTP to any backend:
Langfuse (self-hosted, see observability/), Jaeger, or CloudWatch through the ADOT collector.

Spans carry case ids, decisions, reason codes, timings and token counts. They never carry form fields or document
values (ID numbers, account numbers): tests/test_portal_tracing.py checks this.
"""
import os

from opentelemetry import trace

ENABLED = bool(os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT") or os.environ.get("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT"))


def setup(app, provider=None):
    """Instrument FastAPI once. Uses the tracer provider passed in, else one already installed (tests, a host's
    OpenTelemetry distro), else a new OTLP exporter when OTEL_EXPORTER_OTLP_*ENDPOINT is set; otherwise does nothing."""
    from opentelemetry.sdk.trace import TracerProvider
    if getattr(app.state, "otel_instrumented", False):
        return
    if provider is None:
        current = trace.get_tracer_provider()
        if isinstance(current, TracerProvider):
            provider = current
        elif not ENABLED:
            return
        else:
            from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
            from opentelemetry.sdk.resources import Resource
            from opentelemetry.sdk.trace.export import BatchSpanProcessor
            provider = TracerProvider(resource=Resource.create({"service.name": "onboard-desk-portal"}))
            provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
            trace.set_tracer_provider(provider)
    from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
    FastAPIInstrumentor.instrument_app(app, tracer_provider=provider, excluded_urls="healthz")
    app.state.otel_instrumented = True


def tracer():
    return trace.get_tracer("onboard-desk-portal")
