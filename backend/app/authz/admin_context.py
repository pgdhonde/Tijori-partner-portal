"""Admin-surface authentication and authorisation (T-056, design §13.6, PRIN-07, REQ-SEC-015).

Tijori staff sign in with the separate admin identity provider (behind Cloudflare Access). Its
ES256 tokens are verified here against the admin JWKS with ``aud=admin``; a partner token can
never pass, because it has a different issuer, audience and signing key. Admin tokens must show
MFA (``amr`` contains ``mfa``) and live at most an hour.

Admin capabilities are deliberately narrow: none of them reaches shares, wrapped keys or device
keys, and no admin can act as a partner user (PRIN-07).
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterable
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

import jwt
from fastapi import Depends, Request

from app.audit.writer import ActorType, AuditEntry, RequestMeta, Result
from app.authz.guards import GUARD_ATTR, _bearer, request_meta, services_of
from app.core.clock import utcnow
from app.core.config import Surface
from app.core.db import RlsContext
from app.core.errors import DomainError, ErrorCode

MAX_TOKEN_LIFETIME_S = 3600
LEEWAY_S = 30


class AdminRole(StrEnum):
    REVIEWER = "PARTNER_REVIEWER"
    COMPLIANCE = "PARTNER_COMPLIANCE"
    FINANCE = "PARTNER_FINANCE"


class AdminCapability(StrEnum):
    ORG_READ = "admin.org.read"
    ORG_REVIEW = "admin.org.review"  # start review, request info, approve, reject, reopen, activate
    ORG_ENFORCE = "admin.org.enforce"  # suspend, reinstate, terminate
    VERIFICATION_DECIDE = "admin.verification.decide"
    EVIDENCE_READ = "admin.evidence.read"
    TRAINING_ATTEST = "admin.training.attest"
    TIER_MANAGE = "admin.tier.manage"
    AGREEMENT_MANAGE = "admin.agreement.manage"
    CONFIG_MANAGE = "admin.config.manage"  # next-best-action and attribution rules
    COMMISSION_MANAGE = "admin.commission.manage"  # plans, assignments, approve / hold / release
    PRIVACY_MANAGE = "admin.privacy.manage"  # retention policies, data-subject requests


A = AdminCapability
ROLE_CAPABILITIES: dict[AdminRole, frozenset[AdminCapability]] = {
    AdminRole.REVIEWER: frozenset(
        {A.ORG_READ, A.ORG_REVIEW, A.VERIFICATION_DECIDE, A.EVIDENCE_READ, A.TRAINING_ATTEST}
    ),
    AdminRole.COMPLIANCE: frozenset(
        {
            A.ORG_READ,
            A.ORG_REVIEW,
            A.ORG_ENFORCE,
            A.VERIFICATION_DECIDE,
            A.EVIDENCE_READ,
            A.AGREEMENT_MANAGE,
            A.CONFIG_MANAGE,
            A.PRIVACY_MANAGE,
        }
    ),
    AdminRole.FINANCE: frozenset({A.ORG_READ, A.TIER_MANAGE, A.COMMISSION_MANAGE}),
}


@dataclass(frozen=True)
class AdminContext:
    admin_id: uuid.UUID
    roles: tuple[str, ...]
    capabilities: frozenset[AdminCapability]
    meta: RequestMeta = field(default_factory=RequestMeta)

    def rls(self, org_id: uuid.UUID | None = None) -> RlsContext:
        """Cross-org reads via the admin_read policy; writes need ``org_id`` (tenant policy)."""
        return RlsContext(Surface.ADMIN, org_id)


def capabilities_for(roles: Iterable[str]) -> frozenset[AdminCapability]:
    caps: set[AdminCapability] = set()
    for role in roles:
        try:
            caps |= ROLE_CAPABILITIES[AdminRole(role)]
        except ValueError:
            continue  # unknown roles grant nothing
    return frozenset(caps)


class AdminAuthenticator:
    def __init__(self, jwks: dict[str, Any], *, issuer: str, audience: str) -> None:
        self._keys = {k["kid"]: jwt.PyJWK(k).key for k in jwks.get("keys", []) if k.get("kid")}
        if not self._keys:
            raise ValueError("admin JWKS has no usable keys")
        self._issuer = issuer
        self._audience = audience

    @classmethod
    def from_json(cls, jwks_json: str, *, issuer: str, audience: str) -> AdminAuthenticator:
        return cls(json.loads(jwks_json), issuer=issuer, audience=audience)

    def authenticate(self, bearer: str | None, meta: RequestMeta) -> AdminContext:
        if not bearer:
            raise DomainError(ErrorCode.AUTH_REQUIRED)
        try:
            kid = jwt.get_unverified_header(bearer).get("kid")
            key = self._keys[kid]
            claims = jwt.decode(
                bearer,
                key,
                algorithms=["ES256"],
                audience=self._audience,
                issuer=self._issuer,
                leeway=LEEWAY_S,
                options={"require": ["exp", "iat", "sub", "aud", "iss"]},
            )
            admin_id = uuid.UUID(str(claims["sub"]))
        except Exception:
            raise DomainError(ErrorCode.AUTH_REQUIRED) from None
        if int(claims["exp"]) - int(claims["iat"]) > MAX_TOKEN_LIFETIME_S:
            raise DomainError(ErrorCode.AUTH_REQUIRED)
        if int(claims["iat"]) > int(utcnow().timestamp()) + LEEWAY_S:
            raise DomainError(ErrorCode.AUTH_REQUIRED)
        if "mfa" not in (claims.get("amr") or []):
            raise DomainError(ErrorCode.AUTH_MFA_REQUIRED)
        roles = tuple(sorted(str(r) for r in claims.get("roles") or []))
        return AdminContext(admin_id, roles, capabilities_for(roles), meta)


def admin_authorize(capability: AdminCapability) -> Any:
    async def guard(request: Request) -> AdminContext:
        svc: Any = services_of(request)
        authenticator: AdminAuthenticator | None = svc.admin_auth
        if authenticator is None:
            raise DomainError(ErrorCode.SERVICE_UNAVAILABLE)  # not configured: fail closed
        meta = request_meta(request)
        ctx = authenticator.authenticate(_bearer(request), meta)
        if capability not in ctx.capabilities:
            await svc.audit.record_denial(
                AuditEntry(
                    "authz.denied",
                    capability.value,
                    Result.DENIED,
                    ActorType.ADMIN,
                    actor_id=ctx.admin_id,
                    actor_roles=ctx.roles,
                    reason_code=ErrorCode.AUTHZ_FORBIDDEN.name,
                ),
                meta,
                surface=Surface.ADMIN,
            )
            raise DomainError(ErrorCode.AUTHZ_FORBIDDEN)
        return ctx

    guard.__name__ = f"admin_{capability.name.lower()}"
    setattr(guard, GUARD_ATTR, "admin_capability")
    return Depends(guard)
