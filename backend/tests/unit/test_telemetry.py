"""T-006: metrics use route templates; exported spans carry no PII."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from fastapi.testclient import TestClient
from opentelemetry import trace
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import InMemoryMetricReader
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from app.core import telemetry
from app.core.app_factory import create_app
from app.core.config import Environment, Settings, Surface


def _metric_points(reader: InMemoryMetricReader, name: str) -> list[Any]:
    data = reader.get_metrics_data()
    points: list[Any] = []
    for rm in data.resource_metrics if data else []:
        for sm in rm.scope_metrics:
            for metric in sm.metrics:
                if metric.name == name:
                    points.extend(metric.data.data_points)
    return points


def test_http_latency_is_labelled_by_route_template_not_path() -> None:
    reader = InMemoryMetricReader()
    # A private meter: the global meter provider can only be set once per process.
    previous = telemetry.instruments
    telemetry.instruments = telemetry._instruments(MeterProvider(metric_readers=[reader]).get_meter("t"))
    router = APIRouter()

    @router.get("/partner/families/{family_id}")
    async def family(family_id: str) -> dict[str, str]:
        return {"id": family_id}

    client = TestClient(create_app(Surface.PARTNER, Settings(env=Environment.CI), routers=[router]))
    client.get("/api/v1/partner/families/fam_SECRET123")
    client.get("/api/v1/partner/families/fam_OTHER456")
    points = _metric_points(reader, "http_server_duration_seconds")
    routes = {p.attributes["route"] for p in points}
    assert routes == {"/api/v1/partner/families/{family_id}"}
    assert sum(p.count for p in points) == 2
    assert all("SECRET" not in str(p.attributes) for p in points)
    unmatched = TestClient(create_app(Surface.PARTNER, Settings(env=Environment.CI), routers=[router]))
    unmatched.get("/api/v1/partner/no/such/fam_SECRET999")
    labels = {str(p.attributes["route"]) for p in _metric_points(reader, "http_server_duration_seconds")}
    assert "unmatched" in labels
    telemetry.instruments = previous


def test_spans_are_redacted_before_export() -> None:
    exporter = InMemorySpanExporter()
    telemetry.configure_telemetry(service="test", environment="ci", span_exporter=exporter)
    tracer = trace.get_tracer("test")
    with tracer.start_as_current_span("request") as span:
        span.set_attribute("url.query", "token=abc&email=a@b.in")
        span.set_attribute("url.full", "https://partner.tijori.ai/x?token=abc")
        span.set_attribute("client.address", "203.0.113.9")
        span.set_attribute("http.route", "/api/v1/partner/me")
        span.set_attribute("app.password", "hunter2")
        span.set_attribute("app.note", "contact asha@firm.in")
    trace.get_tracer_provider().force_flush()  # type: ignore[attr-defined]
    exported = exporter.get_finished_spans()
    assert len(exported) == 1
    attrs = dict(exported[0].attributes or {})
    assert attrs["http.route"] == "/api/v1/partner/me"
    for dropped in ("url.query", "url.full", "client.address", "app.password"):
        assert dropped not in attrs
    assert "asha@firm.in" not in str(attrs["app.note"])
