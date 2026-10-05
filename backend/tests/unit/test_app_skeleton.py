"""T-004 acceptance tests: security headers, CORS, body limits, safe errors, config safety."""

from __future__ import annotations

import importlib
from collections.abc import Iterator

import pytest
from fastapi import APIRouter, FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError
from starlette.requests import Request

from app.core.app_factory import create_app
from app.core.config import Environment, Settings, Surface
from app.core.health import ReadinessRegistry
from app.core.security_headers import API_CSP

PARTNER_ORIGIN = "https://partner.tijori.ai"
DEPLOYED = {
    "env": Environment.PROD,
    "database_url": "postgresql+asyncpg://u:p@db/x",
    "redis_url": "redis://r:6379/0",
    "amqp_url": "amqp://q",
    "jwt_signing_keys": '{"k1": "pem"}',
    "kms_key_id": "alias/tijori-partner",
    "blind_index_key": "x" * 44,
    "cursor_hmac_key": "x" * 44,
    "partner_allowed_origins": [PARTNER_ORIGIN],
    "customer_allowed_origins": ["https://app.tijori.ai"],
    "admin_allowed_origins": ["https://admin.tijori.ai"],
}


def _test_router() -> APIRouter:
    router = APIRouter()

    @router.get("/boom")
    async def boom() -> None:
        raise RuntimeError("secret internal detail /srv/app/db.py line 42")

    @router.get("/db-down")
    async def db_down() -> None:
        try:
            raise ConnectionRefusedError(1225, "refused")
        except ConnectionRefusedError as exc:
            raise RuntimeError("could not reach database") from exc

    @router.post("/echo-size")
    async def echo_size(request: Request) -> dict[str, int]:
        return {"size": len(await request.body())}

    return router


def _client(surface: Surface = Surface.PARTNER, **overrides: object) -> TestClient:
    settings = Settings(**{**DEPLOYED, **overrides})  # type: ignore[arg-type]
    app = create_app(surface, settings, routers=[_test_router()])
    return TestClient(app, raise_server_exceptions=False)


# ------------------------------------------------------------------ headers (REQ-SEC-001/003)


@pytest.mark.parametrize("surface", list(Surface))
@pytest.mark.parametrize("path", ["/healthz", "/does-not-exist"])
def test_security_headers_on_every_response(surface: Surface, path: str) -> None:
    response = _client(surface).get(path)
    h = response.headers
    assert h["content-security-policy"] == API_CSP
    assert h["x-content-type-options"] == "nosniff"
    assert h["x-frame-options"] == "DENY"
    assert h["referrer-policy"] == "no-referrer"
    assert h["cross-origin-opener-policy"] == "same-origin"
    assert h["cross-origin-resource-policy"] == "same-origin"
    assert h["strict-transport-security"].startswith("max-age=63072000")
    assert h["cache-control"] == "no-store"
    assert h["x-request-id"].startswith("req_")


def test_hsts_not_sent_in_dev() -> None:
    app = create_app(Surface.PARTNER, Settings(env=Environment.DEV))
    response = TestClient(app).get("/healthz")
    assert "strict-transport-security" not in response.headers


def test_client_request_id_is_not_trusted() -> None:
    response = _client().get("/healthz", headers={"X-Request-Id": "attacker-chosen"})
    assert response.headers["x-request-id"] != "attacker-chosen"


# ------------------------------------------------------------------ CORS (REQ-SEC-004)


def test_cors_allows_exact_origin_with_credentials() -> None:
    response = _client().get("/healthz", headers={"Origin": PARTNER_ORIGIN})
    assert response.headers["access-control-allow-origin"] == PARTNER_ORIGIN
    assert response.headers["access-control-allow-credentials"] == "true"


@pytest.mark.parametrize("origin", ["https://evil.example", "https://partner.tijori.ai.evil.example", "null"])
def test_cors_rejects_foreign_origin(origin: str) -> None:
    client = _client()
    assert "access-control-allow-origin" not in client.get("/healthz", headers={"Origin": origin}).headers
    preflight = client.options(
        "/api/v1/echo-size",
        headers={"Origin": origin, "Access-Control-Request-Method": "POST"},
    )
    assert preflight.status_code == 400
    assert "access-control-allow-origin" not in preflight.headers


def test_cors_origins_are_per_surface() -> None:
    admin = _client(Surface.ADMIN)
    response = admin.get("/healthz", headers={"Origin": PARTNER_ORIGIN})
    assert "access-control-allow-origin" not in response.headers


@pytest.mark.parametrize(
    "origins", [["*"], ["https://*.tijori.ai"], ["http://partner.tijori.ai"], ["https://partner.tijori.ai/"]]
)
def test_unsafe_origins_rejected_at_startup(origins: list[str]) -> None:
    with pytest.raises(ValidationError):
        Settings(**{**DEPLOYED, "partner_allowed_origins": origins})  # type: ignore[arg-type]


# ------------------------------------------------------------------ errors (REQ-SEC-017)


def test_unhandled_exception_returns_generic_problem() -> None:
    response = _client().get("/api/v1/boom")
    assert response.status_code == 500
    assert response.headers["content-type"] == "application/problem+json"
    body = response.json()
    assert body["code"] == "INTERNAL_ERROR"
    assert body["request_id"] == response.headers["x-request-id"]
    assert "secret internal detail" not in response.text
    assert "Traceback" not in response.text
    assert response.headers["content-security-policy"] == API_CSP


def test_dependency_outage_fails_closed_with_503() -> None:
    response = _client().get("/api/v1/db-down")
    assert response.status_code == 503
    assert response.json()["code"] == "SERVICE_UNAVAILABLE"
    assert "refused" not in response.text


def test_not_found_is_problem_json() -> None:
    response = _client().get("/api/v1/nope")
    assert response.status_code == 404
    assert response.json()["code"] == "RESOURCE_NOT_FOUND"


def test_validation_error_does_not_echo_input() -> None:
    app = create_app(Surface.PARTNER, Settings(**DEPLOYED))  # type: ignore[arg-type]
    router = APIRouter()

    @router.get("/typed")
    async def typed(n: int) -> dict[str, int]:
        return {"n": n}

    app.include_router(router)
    response = TestClient(app).get("/typed", params={"n": "<script>marker-123</script>"})
    assert response.status_code == 422
    assert response.json()["code"] == "VALIDATION_FAILED"
    assert "marker-123" not in response.text


# ------------------------------------------------------------------ body limit


def test_body_over_limit_by_content_length_is_rejected() -> None:
    response = _client(max_request_body_bytes=1024).post("/api/v1/echo-size", content=b"x" * 2048)
    assert response.status_code == 413
    assert response.json()["code"] == "PAYLOAD_TOO_LARGE"


def test_streamed_body_over_limit_is_rejected() -> None:
    def chunks() -> Iterator[bytes]:
        for _ in range(4):
            yield b"x" * 512

    response = _client(max_request_body_bytes=1024).post("/api/v1/echo-size", content=chunks())
    assert response.status_code == 413


def test_body_within_limit_is_accepted() -> None:
    response = _client(max_request_body_bytes=1024).post("/api/v1/echo-size", content=b"x" * 1000)
    assert response.status_code == 200
    assert response.json() == {"size": 1000}


# ------------------------------------------------------------------ docs, config, surfaces


def test_docs_disabled_when_deployed() -> None:
    client = _client()
    assert client.get("/docs").status_code == 404
    assert client.get("/openapi.json").status_code == 404


def test_docs_enabled_in_dev() -> None:
    client = TestClient(create_app(Surface.PARTNER, Settings(env=Environment.DEV)))
    assert client.get("/openapi.json").status_code == 200


@pytest.mark.parametrize(
    "missing",
    [
        "database_url",
        "redis_url",
        "amqp_url",
        "jwt_signing_keys",
        "kms_key_id",
        "blind_index_key",
        "cursor_hmac_key",
    ],
)
def test_deployed_env_requires_infrastructure_settings(missing: str) -> None:
    values = {k: v for k, v in DEPLOYED.items() if k != missing}
    with pytest.raises(ValidationError, match=missing):
        Settings(**values)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("admin_token_audience", "partner"),
        ("partner_token_audience", "admin"),
        ("customer_token_audience", "partner:prod"),
    ],
)
def test_surface_cannot_use_another_surfaces_audience(field: str, value: str) -> None:
    with pytest.raises(ValidationError, match="REQ-SEC-015"):
        Settings(**{**DEPLOYED, field: value})  # type: ignore[arg-type]


def test_local_data_key_forbidden_when_deployed() -> None:
    with pytest.raises(ValidationError, match="local_data_key"):
        Settings(**{**DEPLOYED, "local_data_key": "a" * 44})  # type: ignore[arg-type]


def test_weak_argon2_rejected_when_deployed() -> None:
    with pytest.raises(ValidationError, match="Argon2id"):
        Settings(**{**DEPLOYED, "argon2_memory_kib": 1024})  # type: ignore[arg-type]


def test_qualified_audience_allowed() -> None:
    settings = Settings(**{**DEPLOYED, "admin_token_audience": "admin:prod"})  # type: ignore[arg-type]
    assert settings.token_audience(Surface.ADMIN) == "admin:prod"


def test_unknown_settings_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(ValidationError):
        Settings(**{**DEPLOYED, "bypass_authz": True})  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("module", "surface"),
    [
        ("app.entrypoints.partner_api", Surface.PARTNER),
        ("app.entrypoints.customer_partner_api", Surface.CUSTOMER),
        ("app.entrypoints.admin_partner_api", Surface.ADMIN),
    ],
)
def test_entrypoints_build_their_own_surface(module: str, surface: Surface) -> None:
    mod = importlib.import_module(module)
    # Building opens no connections; the URL only has to be well-formed.
    app: FastAPI = mod.build(
        Settings(env=Environment.CI, database_url="postgresql+asyncpg://u:p@127.0.0.1:1/x")
    )
    assert app.state.surface is surface
    paths: set[str] = {getattr(r, "path", "") for r in app.routes}
    api_paths = {p for p in paths if p.startswith("/api/")}
    other_prefixes = {
        Surface.PARTNER: ("/api/v1/admin", "/api/v1/app"),
        Surface.CUSTOMER: ("/api/v1/admin", "/api/v1/partner"),
        Surface.ADMIN: ("/api/v1/partner", "/api/v1/app", "/api/v1/public"),
    }[surface]
    assert not any(p.startswith(other_prefixes) for p in api_paths)


# ------------------------------------------------------------------ readiness


def _app_with_checks(registry: ReadinessRegistry) -> TestClient:
    app = create_app(Surface.PARTNER, Settings(env=Environment.CI), readiness=registry)
    return TestClient(app)


def test_readyz_ok_when_all_checks_pass() -> None:
    registry = ReadinessRegistry()

    async def ok() -> None:
        return None

    registry.register("db", ok)
    response = _app_with_checks(registry).get("/readyz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "checks": {"db": "ok"}}


def test_readyz_fails_closed_and_hides_error_details() -> None:
    registry = ReadinessRegistry()

    async def ok() -> None:
        return None

    async def broken() -> None:
        raise ConnectionError("password=hunter2 host=10.0.3.7")

    registry.register("db", ok)
    registry.register("redis", broken)
    response = _app_with_checks(registry).get("/readyz")
    assert response.status_code == 503
    assert response.json()["checks"] == {"db": "ok", "redis": "fail"}
    assert "hunter2" not in response.text


def test_duplicate_readiness_check_rejected() -> None:
    registry = ReadinessRegistry()

    async def ok() -> None:
        return None

    registry.register("db", ok)
    with pytest.raises(ValueError, match="already registered"):
        registry.register("db", ok)
