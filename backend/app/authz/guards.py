"""FastAPI guard dependencies (T-045, design §7.5).

Every API route must declare exactly one guard:

* ``public``: no authentication (login, password reset, applications).
* ``session()``: any live session; ``allow_enrolment=True`` also admits enrolment-only sessions.
* ``authorize(cap)``: a live, fully enrolled session whose roles and org status permit ``cap``.

The app factory refuses to start if an API route has no guard (``assert_routes_guarded``).
Denials are audited with an internal reason; clients only see the public error code.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any, Protocol

from fastapi import Depends, Request
from fastapi.routing import APIRoute

from app.audit.writer import ActorType, AuditEntry, AuditWriter, RequestMeta, Result
from app.authz.capabilities import Capability
from app.authz.context import AuthContext
from app.authz.pdp import PolicyDecisionPoint, Principal
from app.core import telemetry
from app.core.errors import DomainError, ErrorCode
from app.core.logging import get_logger
from app.core.middleware import request_id_of

log = get_logger(__name__)
GUARD_ATTR = "__tj_guard__"
MAX_USER_AGENT = 512


class _Authenticator(Protocol):
    async def authenticate(self, bearer: str | None, meta: RequestMeta) -> AuthContext: ...


class _Services(Protocol):
    identity: _Authenticator
    pdp: PolicyDecisionPoint
    audit: AuditWriter


def services_of(request: Request) -> Any:
    return request.app.state.services


def request_meta(request: Request) -> RequestMeta:
    ua = request.headers.get("user-agent")
    return RequestMeta(
        request_id=request_id_of(request.scope),
        ip=request.client.host if request.client else None,
        user_agent=ua[:MAX_USER_AGENT] if ua else None,
    )


def _bearer(request: Request) -> str | None:
    header = request.headers.get("authorization", "")
    scheme, _, token = header.partition(" ")
    return token.strip() if scheme.lower() == "bearer" and token.strip() else None


def _mark(fn: Callable[..., Any], kind: str) -> Callable[..., Any]:
    setattr(fn, GUARD_ATTR, kind)
    return fn


async def _public_guard() -> None:
    return None


public = Depends(_mark(_public_guard, "public"))


def session(*, allow_enrolment: bool = False) -> Any:
    async def guard(request: Request) -> AuthContext:
        svc: _Services = services_of(request)
        ctx = await svc.identity.authenticate(_bearer(request), request_meta(request))
        if ctx.mfa_enrolment_only and not allow_enrolment:
            raise DomainError(ErrorCode.AUTH_MFA_ENROLMENT_REQUIRED)
        return ctx

    return Depends(_mark(guard, "session"))


def authorize(capability: Capability) -> Any:
    async def guard(request: Request) -> Principal:
        svc: _Services = services_of(request)
        meta = request_meta(request)
        ctx = await svc.identity.authenticate(_bearer(request), meta)
        try:
            principal = await svc.pdp.principal(ctx)
            error = svc.pdp.check(principal, capability)
        except DomainError:
            raise
        except Exception:
            # Fail closed (design §20): a PDP fault is never an allow. Audited, then 503.
            log.exception("pdp_error", capability=capability.value)
            telemetry.instruments.authz_denials.add(1, {"reason": "PDP_ERROR", "org_id": str(ctx.org_id)})
            await svc.audit.record_denial(
                AuditEntry(
                    "authz.denied",
                    capability.value,
                    Result.FAILED,
                    ActorType.PARTNER_USER,
                    actor_id=ctx.user_id,
                    org_id=ctx.org_id,
                    session_id=ctx.session_id,
                    reason_code="PDP_ERROR",
                ),
                meta,
            )
            raise DomainError(ErrorCode.SERVICE_UNAVAILABLE) from None
        if error is not None:
            # org_id is a UUID, never a name: the per-org spike alert needs it (design §24).
            telemetry.instruments.authz_denials.add(1, {"reason": error.name, "org_id": str(ctx.org_id)})
            await svc.audit.record_denial(
                AuditEntry(
                    "authz.denied",
                    capability.value,
                    Result.DENIED,
                    ActorType.PARTNER_USER,
                    actor_id=ctx.user_id,
                    org_id=ctx.org_id,
                    actor_roles=principal.role_codes,
                    session_id=ctx.session_id,
                    reason_code=error.name,
                ),
                meta,
            )
            raise DomainError(error)
        return principal

    guard.__name__ = f"authorize_{capability.name.lower()}"
    return Depends(_mark(guard, "capability"))


def _guards(dependant: Any) -> list[str]:
    found: list[str] = []
    for dep in getattr(dependant, "dependencies", []):
        kind = getattr(dep.call, GUARD_ATTR, None)
        if kind:
            found.append(kind)
        found.extend(_guards(dep))
    return found


def _api_routes(routes: list[Any]) -> list[APIRoute]:
    """Flatten routes, descending into included routers.

    FastAPI 0.142+ keeps ``include_router`` results as nested objects rather than flattening them;
    walking only the top level would silently check nothing. ``original_router`` is the public
    router that was included.
    """
    found: list[APIRoute] = []
    for route in routes:
        if isinstance(route, APIRoute):
            found.append(route)
            continue
        nested = getattr(route, "original_router", None) or getattr(route, "routes", None)
        if nested is not None:
            found.extend(_api_routes(list(getattr(nested, "routes", nested))))
    return found


def assert_routes_guarded(routes: list[Any]) -> int:
    """Startup check (design §7.5): every API route declares exactly one guard.

    Returns the number of routes checked; callers assert it is non-zero so that a framework change
    can never turn this check into a silent no-op.
    """
    problems: list[str] = []
    checked = 0
    for route in _api_routes(routes):
        if route.include_in_schema is False and route.path in ("/healthz", "/readyz"):
            continue
        checked += 1
        kinds = _guards(route.dependant)
        if len(kinds) != 1:
            problems.append(f"{sorted(route.methods or ())} {route.path}: guards={kinds}")
    if problems:
        raise RuntimeError("unguarded or ambiguously guarded routes:\n" + "\n".join(problems))
    return checked


GuardResult = Callable[..., Awaitable[Any]]
