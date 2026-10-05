"""Customer-surface authentication (T-071, design §13.5, REQ-AUTH-023).

Customers sign in to the core Tijori app. Its ES256 tokens (``aud=customer``) are verified here
against the core JWKS. The family comes from the token, never from the request, and becomes
``app.family_id`` for row-level security, so a customer can only ever touch their own family's
links. Partner and admin tokens fail here: different issuer, audience and keys.

Decisions (accept, revoke...) need an approver role in the family (REQ-CONS-009) and a sign-in
or re-authentication within the last five minutes.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from typing import Any

import jwt
from fastapi import Depends, Request

from app.audit.writer import RequestMeta
from app.authz.guards import GUARD_ATTR, _bearer, request_meta, services_of
from app.core.clock import utcnow
from app.core.config import Surface
from app.core.db import RlsContext
from app.core.errors import DomainError, ErrorCode

MAX_TOKEN_LIFETIME_S = 3600
RECENT_AUTH_S = 300
LEEWAY_S = 30
APPROVER_ROLES = frozenset({"OWNER", "ADMIN"})


@dataclass(frozen=True)
class CustomerContext:
    customer_id: uuid.UUID
    family_id: uuid.UUID
    family_role: str
    auth_time: int
    meta: RequestMeta = field(default_factory=RequestMeta)

    def rls(self, org_id: uuid.UUID | None = None) -> RlsContext:
        """Family scope always; ``org_id`` when writing rows owned by one organisation."""
        return RlsContext(Surface.CUSTOMER, org_id, self.family_id)

    @property
    def is_approver(self) -> bool:
        return self.family_role in APPROVER_ROLES


class CustomerAuthenticator:
    def __init__(self, jwks: dict[str, Any], *, issuer: str, audience: str) -> None:
        self._keys = {k["kid"]: jwt.PyJWK(k).key for k in jwks.get("keys", []) if k.get("kid")}
        if not self._keys:
            raise ValueError("customer JWKS has no usable keys")
        self._issuer = issuer
        self._audience = audience

    @classmethod
    def from_json(cls, jwks_json: str, *, issuer: str, audience: str) -> CustomerAuthenticator:
        return cls(json.loads(jwks_json), issuer=issuer, audience=audience)

    def authenticate(self, bearer: str | None, meta: RequestMeta) -> CustomerContext:
        if not bearer:
            raise DomainError(ErrorCode.AUTH_REQUIRED)
        try:
            kid = jwt.get_unverified_header(bearer).get("kid")
            claims = jwt.decode(
                bearer,
                self._keys[kid],
                algorithms=["ES256"],
                audience=self._audience,
                issuer=self._issuer,
                leeway=LEEWAY_S,
                options={"require": ["exp", "iat", "sub", "aud", "iss", "family_id", "auth_time"]},
            )
            customer_id = uuid.UUID(str(claims["sub"]))
            family_id = uuid.UUID(str(claims["family_id"]))
            auth_time = int(claims["auth_time"])
        except Exception:
            raise DomainError(ErrorCode.AUTH_REQUIRED) from None
        if int(claims["exp"]) - int(claims["iat"]) > MAX_TOKEN_LIFETIME_S:
            raise DomainError(ErrorCode.AUTH_REQUIRED)
        return CustomerContext(
            customer_id, family_id, str(claims.get("family_role", "MEMBER")), auth_time, meta
        )


def customer_session(*, approver: bool = False) -> Any:
    """Any family member; ``approver=True`` also needs an approver role and recent sign-in."""

    async def guard(request: Request) -> CustomerContext:
        svc: Any = services_of(request)
        authenticator: CustomerAuthenticator | None = svc.customer_auth
        if authenticator is None:
            raise DomainError(ErrorCode.SERVICE_UNAVAILABLE)  # not configured: fail closed
        ctx = authenticator.authenticate(_bearer(request), request_meta(request))
        if approver:
            if not ctx.is_approver:
                raise DomainError(ErrorCode.AUTHZ_FORBIDDEN)
            if int(utcnow().timestamp()) - ctx.auth_time > RECENT_AUTH_S:
                raise DomainError(ErrorCode.AUTH_STEP_UP_REQUIRED)
        return ctx

    guard.__name__ = "customer_approver" if approver else "customer_session"
    setattr(guard, GUARD_ATTR, "customer")
    return Depends(guard)
