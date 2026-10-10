"""OpenTelemetry traces and metrics (T-006, REQ-OBS-001, design §24).

* Traces: FastAPI and SQLAlchemy auto-instrumentation. A redacting span processor sits in
  front of every exporter and removes query strings, full URLs, client addresses and anything
  the log redaction rules consider sensitive, so traces stay PII-safe (REQ-OBS-002).
* Metrics: the named instruments from design §24. HTTP latency is labelled by route *template*
  (``/api/v1/partner/families/{id}``), never by concrete path.

Export is OTLP/HTTP to the collector in ``TJ_OTEL_ENDPOINT``; without it, telemetry is a no-op.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any

from opentelemetry import metrics, trace
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import MetricReader
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import ReadableSpan, Span, SpanProcessor, TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, SimpleSpanProcessor, SpanExporter
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.redaction import _is_sensitive_key, scrub_text

# Attributes that can carry user data or secrets (query strings, full URLs, peer addresses).
_DROP_ATTRIBUTES = frozenset(
    {
        "url.query",
        "url.full",
        "http.url",
        "http.target",
        "http.client_ip",
        "client.address",
        "net.peer.ip",
        "net.sock.peer.addr",
        "user_agent.original",
        "http.user_agent",
        "db.statement.parameters",
    }
)


class RedactingSpanProcessor(SpanProcessor):
    """Scrubs span attributes on end, then forwards to the wrapped processor."""

    def __init__(self, inner: SpanProcessor) -> None:
        self._inner = inner

    def on_start(self, span: Span, parent_context: Any = None) -> None:
        self._inner.on_start(span, parent_context)

    def on_end(self, span: ReadableSpan) -> None:
        attributes = dict(span.attributes or {})
        clean: dict[str, Any] = {}
        for key, value in attributes.items():
            if key in _DROP_ATTRIBUTES or _is_sensitive_key(key.rsplit(".", 1)[-1]):
                continue
            clean[key] = scrub_text(value) if isinstance(value, str) else value
        span._attributes = clean  # the SDK has no public setter for attributes
        self._inner.on_end(span)

    def shutdown(self) -> None:
        self._inner.shutdown()

    def force_flush(self, timeout_millis: int = 30_000) -> bool:
        return self._inner.force_flush(timeout_millis)


@dataclass
class Instruments:
    """Metric names from design §24."""

    http_duration: Any
    db_duration: Any
    cache_duration: Any
    authz_denials: Any
    auth_failures: Any
    queue_depth: Any
    outbox_lag: Any
    relay_heartbeat: Any
    notification_failures: Any
    commission_failures: Any
    share_key_released: Any
    share_integrity_failures: Any
    audit_write_failures: Any
    audit_seal_failures: Any


# The SDK's default buckets (0, 5, 10, 25 … 10000) assume milliseconds; these histograms are in
# seconds. 0.15, 0.25 and 0.4 are the p95 targets of REQ-PERF-001 to 003, so the latency SLO
# rules read them exactly.
SECONDS_BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.15, 0.25, 0.4, 0.5, 1.0, 2.5, 5.0, 10.0)


def _instruments(meter: metrics.Meter) -> Instruments:
    return Instruments(
        http_duration=meter.create_histogram(
            "http_server_duration_seconds",
            unit="s",
            description="API latency by route template",
            explicit_bucket_boundaries_advisory=SECONDS_BUCKETS,
        ),
        db_duration=meter.create_histogram(
            "db_query_duration_seconds", unit="s", explicit_bucket_boundaries_advisory=SECONDS_BUCKETS
        ),
        cache_duration=meter.create_histogram(
            "cache_duration_seconds", unit="s", explicit_bucket_boundaries_advisory=SECONDS_BUCKETS
        ),
        authz_denials=meter.create_counter("authz_denials_total"),
        auth_failures=meter.create_counter("auth_failures_total"),
        queue_depth=meter.create_up_down_counter("queue_depth"),
        # Age of the oldest unpublished event, set by the relay each tick (alert: > 5 min).
        outbox_lag=meter.create_gauge("outbox_lag_seconds", unit="s"),
        relay_heartbeat=meter.create_gauge("outbox_relay_heartbeat_timestamp_seconds", unit="s"),
        notification_failures=meter.create_counter("notification_failures_total"),
        commission_failures=meter.create_counter("commission_processing_failures_total"),
        share_key_released=meter.create_counter("share_key_released_total"),
        share_integrity_failures=meter.create_counter("share_integrity_failures_total"),
        audit_write_failures=meter.create_counter("audit_write_failures_total"),
        audit_seal_failures=meter.create_counter("audit_seal_failures_total"),
    )


_meter = metrics.get_meter("tijori.partner")
instruments = _instruments(_meter)
_tracer_provider: TracerProvider | None = None


def configure_telemetry(
    *,
    service: str,
    environment: str,
    span_exporter: SpanExporter | None = None,
    metric_readers: list[MetricReader] | None = None,
    otlp_endpoint: str | None = None,
) -> None:
    """Install providers once per process; later calls only attach extra span exporters.

    OpenTelemetry allows the global providers to be set a single time, so re-configuring would
    be silently ignored. Tests pass in-memory exporters; production passes ``otlp_endpoint``.
    """
    global instruments, _tracer_provider  # noqa: PLW0603 - process-wide telemetry state
    exporter = span_exporter
    if exporter is None and otlp_endpoint:
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter  # noqa: PLC0415

        exporter = OTLPSpanExporter(endpoint=f"{otlp_endpoint}/v1/traces")
    if _tracer_provider is not None:
        if exporter is not None:
            _tracer_provider.add_span_processor(RedactingSpanProcessor(SimpleSpanProcessor(exporter)))
        return
    resource = Resource.create({"service.name": service, "deployment.environment": environment})
    _tracer_provider = TracerProvider(resource=resource)
    if exporter is not None:
        processor = (
            SimpleSpanProcessor(exporter) if span_exporter is not None else BatchSpanProcessor(exporter)
        )
        _tracer_provider.add_span_processor(RedactingSpanProcessor(processor))
    trace.set_tracer_provider(_tracer_provider)

    readers = list(metric_readers or [])
    if not readers and otlp_endpoint:
        from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter  # noqa: PLC0415
        from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader  # noqa: PLC0415

        readers.append(
            PeriodicExportingMetricReader(OTLPMetricExporter(endpoint=f"{otlp_endpoint}/v1/metrics"))
        )
    provider = MeterProvider(resource=resource, metric_readers=readers)
    metrics.set_meter_provider(provider)
    instruments = _instruments(provider.get_meter("tijori.partner"))


def instrument_app(app: Any, engine: Any | None = None) -> None:
    from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor  # noqa: PLC0415

    FastAPIInstrumentor.instrument_app(app, excluded_urls="healthz,readyz")
    if engine is not None:
        from opentelemetry.instrumentation.sqlalchemy import SQLAlchemyInstrumentor  # noqa: PLC0415

        SQLAlchemyInstrumentor().instrument(engine=engine.sync_engine, enable_commenter=False)


class MetricsMiddleware:
    """Records ``http_server_duration_seconds`` by route template, method and status."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        start = time.perf_counter()
        status = 500

        async def capture(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = int(message["status"])
            await send(message)

        try:
            await self.app(scope, receive, capture)
        finally:
            instruments.http_duration.record(
                time.perf_counter() - start,
                {"route": route_template(scope), "method": scope.get("method", ""), "status": str(status)},
            )


def route_template(scope: Scope) -> str:
    """``/api/v1/partner/families/fam_X`` -> ``/api/v1/partner/families/{family_id}``.

    Built from the concrete path and the matched path parameters, so it works however routers
    are nested, and an unmatched path never leaks into a metric label.
    """
    params: dict[str, Any] = scope.get("path_params") or {}
    if scope.get("route") is None:
        return "unmatched"
    segments = str(scope.get("path", "")).split("/")
    by_value = {str(v): k for k, v in params.items()}
    return "/".join(f"{{{by_value[seg]}}}" if seg in by_value else seg for seg in segments)
