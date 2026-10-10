"""T-006: metrics use route templates; exported spans carry no PII."""

from __future__ import annotations

import asyncio
from typing import Any, cast

import pytest
from fastapi import APIRouter
from fastapi.testclient import TestClient
from opentelemetry import trace
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import InMemoryMetricReader
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from app.audit.writer import ActorType, AuditEntry, AuditWriter, RequestMeta, Result
from app.core import relay as relay_module
from app.core import telemetry
from app.core.app_factory import create_app
from app.core.config import Environment, Settings, Surface
from app.core.errors import DomainError, ErrorCode
from app.core.relay import OutboxRelay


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


class _PrivateInstruments:
    """Swaps in instruments on a private meter for one test."""

    def __enter__(self) -> InMemoryMetricReader:
        self.reader = InMemoryMetricReader()
        self.previous = telemetry.instruments
        telemetry.instruments = telemetry._instruments(
            MeterProvider(metric_readers=[self.reader]).get_meter("t")
        )
        return self.reader

    def __exit__(self, *_: object) -> None:
        telemetry.instruments = self.previous


def test_auth_failures_are_counted_by_type_and_normal_expiry_is_not() -> None:
    router = APIRouter()

    @router.get("/bad-password")
    async def bad() -> None:
        raise DomainError(ErrorCode.AUTH_INVALID_CREDENTIALS)

    @router.get("/expired")
    async def expired() -> None:
        raise DomainError(ErrorCode.AUTH_SESSION_EXPIRED)

    with _PrivateInstruments() as reader:
        client = TestClient(create_app(Surface.PARTNER, Settings(env=Environment.CI), routers=[router]))
        client.get("/api/v1/bad-password")
        client.get("/api/v1/bad-password")
        client.get("/api/v1/expired")
        points = _metric_points(reader, "auth_failures_total")
    assert [(p.attributes["type"], p.value) for p in points] == [("AUTH_INVALID_CREDENTIALS", 2)]


def test_a_failed_denial_audit_is_counted() -> None:
    class DownDatabase:
        def transaction(self, *_: object) -> Any:
            raise ConnectionError("database down")

    writer = AuditWriter(cast(Any, None), cast(Any, DownDatabase()))
    entry = AuditEntry("authz.denied", "x", Result.DENIED, ActorType.ANONYMOUS)
    with _PrivateInstruments() as reader:
        asyncio.run(writer.record_denial(entry, RequestMeta(ip=None, user_agent=None, request_id="r")))
        points = _metric_points(reader, "audit_write_failures_total")
    assert [(p.attributes["event_type"], p.value) for p in points] == [("authz.denied", 1)]


def test_relay_exports_lag_and_heartbeat_only_when_the_sample_succeeds(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    relay = OutboxRelay(cast(Any, None), cast(Any, None))

    async def down(_: object) -> float:
        raise ConnectionError("database down")

    async def lag(_: object) -> float:
        return 42.0

    with _PrivateInstruments() as reader:
        monkeypatch.setattr(relay_module, "outbox_lag_seconds", down)
        asyncio.run(relay.sample_lag())
        assert _metric_points(reader, "outbox_relay_heartbeat_timestamp_seconds") == []
        monkeypatch.setattr(relay_module, "outbox_lag_seconds", lag)
        asyncio.run(relay.sample_lag())
        assert [p.value for p in _metric_points(reader, "outbox_lag_seconds")] == [42.0]
        assert len(_metric_points(reader, "outbox_relay_heartbeat_timestamp_seconds")) == 1


def test_latency_buckets_are_in_seconds_and_hit_the_slo_targets() -> None:
    with _PrivateInstruments() as reader:
        telemetry.instruments.http_duration.record(0.2, {"route": "/x", "method": "GET", "status": "200"})
        (point,) = _metric_points(reader, "http_server_duration_seconds")
    assert {0.15, 0.25, 0.4} <= set(point.explicit_bounds)
    assert point.bucket_counts[list(point.explicit_bounds).index(0.25)] == 1  # 0.15 < 0.2 <= 0.25
