"""Application factory shared by the three API entrypoints (T-004, ADR-01).

Each surface is built separately and mounts only its own routers, so a partner deployment never
contains admin or customer routes (PRIN-07, REQ-SEC-015).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from contextlib import AbstractAsyncContextManager
from typing import Any

from fastapi import APIRouter, FastAPI
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.cors import CORSMiddleware
from starlette.requests import Request
from starlette.responses import Response

from app.core import telemetry
from app.core.config import Settings, Surface
from app.core.errors import DomainError, ErrorCode, FieldError
from app.core.health import ReadinessRegistry, health_router
from app.core.logging import configure_logging
from app.core.middleware import (
    BodySizeLimitMiddleware,
    RequestIdMiddleware,
    SafeErrorMiddleware,
    request_id_of,
)
from app.core.problem import problem_response
from app.core.security_headers import SecurityHeadersMiddleware
from app.core.telemetry import MetricsMiddleware

API_PREFIX = "/api/v1"

CORS_ALLOWED_HEADERS = [
    "Authorization",
    "Content-Type",
    "Idempotency-Key",
    "If-Match",
    "X-CSRF-Token",
    "traceparent",
]
CORS_EXPOSED_HEADERS = [
    "ETag",
    "X-Request-Id",
    "RateLimit-Limit",
    "RateLimit-Remaining",
    "RateLimit-Reset",
    "Retry-After",
]

_HTTP_STATUS_CODES = {
    401: ErrorCode.AUTH_REQUIRED,
    403: ErrorCode.AUTHZ_FORBIDDEN,
    404: ErrorCode.RESOURCE_NOT_FOUND,
    405: ErrorCode.METHOD_NOT_ALLOWED,
    413: ErrorCode.PAYLOAD_TOO_LARGE,
    422: ErrorCode.VALIDATION_FAILED,
    429: ErrorCode.RATE_LIMITED,
    503: ErrorCode.SERVICE_UNAVAILABLE,
}


# Counted as ``auth_failures_total{type}``; a spike alerts (design §24). Expired sessions and
# missing tokens are normal traffic, so they are not counted.
AUTH_FAILURES = frozenset(
    {
        ErrorCode.AUTH_INVALID_CREDENTIALS,
        ErrorCode.AUTH_MFA_INVALID,
        ErrorCode.AUTH_ACCOUNT_LOCKED,
        ErrorCode.AUTH_TOKEN_INVALID,
        ErrorCode.AUTH_CSRF_FAILED,
    }
)


def field_errors(errors: Sequence[Mapping[str, Any]]) -> list[FieldError]:
    """Map Pydantic errors to API field errors. Input values are never included.

    For our own validators (``ValueError`` raised in an ``AfterValidator``) the message is the
    user-facing text we wrote, without Pydantic's "Value error, " prefix.
    """
    out: list[FieldError] = []
    for err in errors:
        loc = [str(p) for p in err.get("loc", ())]
        if loc and loc[0] in ("body", "query", "path", "header", "cookie"):
            loc = loc[1:]
        ctx_error = (err.get("ctx") or {}).get("error")
        message = str(ctx_error) if err.get("type") == "value_error" and ctx_error else err.get("msg")
        out.append(
            FieldError(
                field=".".join(loc) or "_",
                code=str(err.get("type", "invalid")),
                message=str(message or "Invalid value."),
            )
        )
    return out


def validation_field_errors(exc: RequestValidationError) -> list[FieldError]:
    return field_errors(exc.errors())


def create_app(
    surface: Surface,
    settings: Settings,
    routers: Sequence[APIRouter] = (),
    readiness: ReadinessRegistry | None = None,
    lifespan: Callable[[FastAPI], AbstractAsyncContextManager[None]] | None = None,
) -> FastAPI:
    configure_logging(json=settings.is_deployed or settings.env.value == "ci")
    app = FastAPI(
        title=f"Tijori {surface.value} API",
        version="1.0.0",
        docs_url="/docs" if settings.docs_enabled else None,
        redoc_url=None,
        openapi_url="/openapi.json" if settings.docs_enabled else None,
        lifespan=lifespan,
    )
    app.state.surface = surface
    app.state.settings = settings
    app.state.readiness = readiness or ReadinessRegistry()

    app.include_router(health_router(app.state.readiness))
    for router in routers:
        app.include_router(router, prefix=API_PREFIX)

    @app.exception_handler(DomainError)
    async def domain_error_handler(request: Request, exc: DomainError) -> Response:
        if exc.code in AUTH_FAILURES:
            telemetry.instruments.auth_failures.add(1, {"type": exc.code.name})
        return problem_response(exc.code, request_id_of(request.scope), exc.errors, exc.headers or None)

    @app.exception_handler(StarletteHTTPException)
    async def http_exception_handler(request: Request, exc: StarletteHTTPException) -> Response:
        code = _HTTP_STATUS_CODES.get(exc.status_code, ErrorCode.INTERNAL_ERROR)
        return problem_response(code, request_id_of(request.scope))

    @app.exception_handler(RequestValidationError)
    async def validation_handler(request: Request, exc: RequestValidationError) -> Response:
        return problem_response(
            ErrorCode.VALIDATION_FAILED, request_id_of(request.scope), validation_field_errors(exc)
        )

    # Middleware order: the last one added is outermost. Request flow, outer to inner:
    # RequestId -> SecurityHeaders -> CORS -> SafeError -> BodySizeLimit -> routes.
    # CORS wraps SafeError so error responses stay readable by the allowed origin.
    app.add_middleware(MetricsMiddleware)
    app.add_middleware(BodySizeLimitMiddleware, max_bytes=settings.max_request_body_bytes)
    app.add_middleware(SafeErrorMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.allowed_origins(surface),
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=CORS_ALLOWED_HEADERS,
        expose_headers=CORS_EXPOSED_HEADERS,
        max_age=600,
    )
    app.add_middleware(SecurityHeadersMiddleware, send_hsts=settings.is_deployed)
    app.add_middleware(RequestIdMiddleware)
    return app
