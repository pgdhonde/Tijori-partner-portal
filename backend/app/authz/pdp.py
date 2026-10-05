"""Policy Decision Point (T-045, T-048; design §7).

This layer answers "may this user attempt this kind of action now?" from: live session state,
organisation status, role capabilities and step-up freshness. Resource visibility (T-046) and
data grants (T-092) are further checks layered on top; no capability alone opens vault data.

Fail closed: any error while deciding becomes a 503 deny (REQ-AUTHZ-006). The Redis capability
cache is keyed by the authz versions read from PostgreSQL on this request, so a stale entry can
never be used after a role change (REQ-RBAC-008); if Redis is down we compute from PostgreSQL
(REQ-AUTHZ-007).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import timedelta

import orjson
from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy import text

from app.authz.capabilities import Capability
from app.authz.context import AuthContext
from app.core.clock import utcnow
from app.core.db import Database
from app.core.errors import DomainError, ErrorCode
from app.core.logging import get_logger

log = get_logger(__name__)
CAPABILITY_CACHE_TTL_S = 600

# Capabilities usable while the organisation is still onboarding (design §7.6).
ONBOARDING_CAPABILITIES = frozenset(
    {
        Capability.ORG_READ,
        Capability.ORG_UPDATE,
        Capability.ORG_LEGAL_IDENTITY_UPDATE,
        Capability.ORG_AGREEMENT_ACCEPT,
        Capability.USER_READ,
        Capability.USER_INVITE,
        Capability.SUPPORT_USE,
    }
)
# While a re-acceptance is outstanding (T-054), the organisation can still read its profile,
# accept the new version, see its team and use compliance features; nothing else.
AGREEMENT_PENDING_CAPABILITIES = frozenset(
    {
        Capability.ORG_READ,
        Capability.ORG_AGREEMENT_ACCEPT,
        Capability.USER_READ,
        Capability.SUPPORT_USE,
        Capability.AUDIT_READ,
        Capability.AUDIT_EXPORT,
        Capability.ORG_TERMINATE_REQUEST,
    }
)
_KNOWN_CODES = frozenset(c.value for c in Capability)
ONBOARDING_STATUSES = frozenset(
    {"DRAFT", "SUBMITTED", "UNDER_REVIEW", "ADDITIONAL_INFO_REQUIRED", "APPROVED"}
)


@dataclass(frozen=True)
class RoleGrant:
    role_code: str
    scope_type: str
    scope_id: uuid.UUID | None
    # Capabilities of *this* role. Visibility must only use the scope of a role that itself grants
    # the capability being exercised, never the union across roles (see visibility.py).
    capabilities: frozenset[str] = frozenset()


@dataclass(frozen=True)
class Principal:
    """An authenticated user plus what their roles allow. Built fresh for every request."""

    ctx: AuthContext
    capabilities: frozenset[Capability]
    roles: tuple[RoleGrant, ...]

    @property
    def role_codes(self) -> tuple[str, ...]:
        return tuple(sorted({r.role_code for r in self.roles}))


class PolicyDecisionPoint:
    def __init__(self, db: Database, redis: Redis | None, *, step_up_max_age_s: int) -> None:
        self._db = db
        self._redis = redis
        self._step_up_max_age = timedelta(seconds=step_up_max_age_s)

    async def principal(self, ctx: AuthContext) -> Principal:
        try:
            roles = await self._roles(ctx)
        except DomainError:
            raise
        except Exception:
            log.exception("pdp_error")
            raise DomainError(ErrorCode.SERVICE_UNAVAILABLE) from None
        # Unknown codes (e.g. from a newer deployment mid-rollout) are ignored, never granted.
        caps = frozenset(Capability(c) for _, codes in roles for c in codes if c in _KNOWN_CODES)
        grants = tuple(
            RoleGrant(g.role_code, g.scope_type, g.scope_id, frozenset(c for c in codes if c in _KNOWN_CODES))
            for g, codes in roles
        )
        return Principal(ctx, caps, grants)

    def check(self, principal: Principal, capability: Capability) -> ErrorCode | None:  # noqa: PLR0911
        """Return ``None`` when allowed, otherwise the error to raise. Pure: no I/O.

        Written as one flat decision table on purpose: each early return is one rule.
        """
        ctx = principal.ctx
        if ctx.mfa_enrolment_only:
            return ErrorCode.AUTH_MFA_ENROLMENT_REQUIRED
        status = ctx.org_status
        if status == "ACTIVE":
            pass
        elif status == "SUSPENDED":
            if not capability.info.compliance_allowed:
                return ErrorCode.ORG_NOT_ACTIVE
        elif status in ONBOARDING_STATUSES:
            if capability not in ONBOARDING_CAPABILITIES:
                return ErrorCode.ORG_NOT_ACTIVE
        elif status == "TERMINATED":
            if capability is not Capability.AUDIT_EXPORT:
                return ErrorCode.ORG_NOT_ACTIVE
        else:  # REJECTED or anything unexpected
            return ErrorCode.ORG_NOT_ACTIVE
        # Onboarding organisations accept agreements as part of submission instead.
        reaccept = ctx.agreement_required and status in ("ACTIVE", "SUSPENDED")
        if reaccept and capability not in AGREEMENT_PENDING_CAPABILITIES:
            return ErrorCode.AGREEMENT_ACCEPTANCE_REQUIRED
        if capability not in principal.capabilities:
            return ErrorCode.AUTHZ_FORBIDDEN
        stale = ctx.step_up_at is None or utcnow() - ctx.step_up_at > self._step_up_max_age
        if capability.info.requires_step_up and stale:
            return ErrorCode.AUTH_STEP_UP_REQUIRED
        return None

    # ------------------------------------------------------------------ role loading + cache

    def _cache_key(self, ctx: AuthContext) -> str:
        return f"caps:{ctx.user_id}:{ctx.user_authz_version}:{ctx.org_authz_version}"

    async def _roles(self, ctx: AuthContext) -> list[tuple[RoleGrant, list[str]]]:
        key = self._cache_key(ctx)
        if self._redis is not None:
            try:
                cached = await self._redis.get(key)
                if cached:
                    return [
                        (
                            RoleGrant(r["role"], r["scope"], uuid.UUID(r["sid"]) if r["sid"] else None),
                            r["caps"],
                        )
                        for r in orjson.loads(cached)
                    ]
            except (RedisError, OSError):
                log.warning("capability_cache_unavailable")
        roles = await self._load_roles(ctx)
        if self._redis is not None:
            payload = orjson.dumps(
                [
                    {
                        "role": g.role_code,
                        "scope": g.scope_type,
                        "sid": str(g.scope_id) if g.scope_id else None,
                        "caps": c,
                    }
                    for g, c in roles
                ]
            )
            try:
                await self._redis.set(key, payload, ex=CAPABILITY_CACHE_TTL_S)
            except (RedisError, OSError):
                log.warning("capability_cache_unavailable")
        return roles

    async def _load_roles(self, ctx: AuthContext) -> list[tuple[RoleGrant, list[str]]]:
        async with self._db.transaction(ctx.rls) as s:
            rows = (
                await s.execute(
                    text("""
                SELECT r.code, ur.scope_type, ur.scope_id,
                       coalesce(array_agg(rc.capability_code)
                                FILTER (WHERE rc.capability_code IS NOT NULL), '{}') AS caps
                FROM partner_user_roles ur
                JOIN partner_roles r ON r.id = ur.role_id
                LEFT JOIN partner_role_capabilities rc ON rc.role_id = r.id
                WHERE ur.user_id = :uid AND ur.revoked_at IS NULL
                GROUP BY r.code, ur.scope_type, ur.scope_id
                ORDER BY r.code
            """),
                    {"uid": ctx.user_id},
                )
            ).all()
        return [(RoleGrant(code, scope, scope_id), list(caps)) for code, scope, scope_id, caps in rows]
