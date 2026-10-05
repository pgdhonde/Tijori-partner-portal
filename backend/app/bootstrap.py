"""Composition root: builds services from settings and assembles each surface's app.

Entry points call ``build_partner_app``. Tests call ``build_services(..., overrides)`` to inject
fakes (email, Redis) while keeping every security component real.
"""

from __future__ import annotations

import base64
import secrets
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field

from argon2 import PasswordHasher
from fastapi import APIRouter, FastAPI
from redis.asyncio import Redis

from app.audit.writer import AuditWriter
from app.authz.guards import assert_routes_guarded
from app.authz.pdp import PolicyDecisionPoint
from app.core.app_factory import create_app
from app.core.config import Environment, Settings, Surface
from app.core.db import Database
from app.core.idempotency import IdempotencyGuard
from app.core.kms import AwsKmsEnvelopeCipher, BlindIndex, FieldCipher, LocalAesGcmCipher
from app.core.rate_limit import RateLimiter
from app.core.telemetry import configure_telemetry, instrument_app
from app.modules.identity import mfa
from app.modules.identity.passwords import PasswordService
from app.modules.identity.service import IdentityService
from app.modules.identity.tokens import JwtKeys
from app.ports.email import EmailSender


@dataclass
class Services:
    settings: Settings
    db: Database
    redis: Redis | None
    cipher: FieldCipher
    blind_index: BlindIndex
    audit: AuditWriter
    limiter: RateLimiter
    email: EmailSender
    passwords: PasswordService
    jwt: JwtKeys
    identity: IdentityService
    pdp: PolicyDecisionPoint
    idempotency: IdempotencyGuard
    extras: dict[str, object] = field(default_factory=dict)

    async def aclose(self) -> None:
        await self.db.dispose()
        if self.redis is not None:
            await self.redis.aclose()


def _secret(value: object | None) -> str | None:
    getter = getattr(value, "get_secret_value", None)
    return getter() if getter else None


def _key_bytes(value: object | None, *, name: str, dev_fallback: bool) -> bytes:
    raw = _secret(value)
    if raw:
        decoded = base64.b64decode(raw)
        if len(decoded) < 32:
            raise ValueError(f"{name} must decode to at least 32 bytes")
        return decoded
    if dev_fallback:
        return secrets.token_bytes(32)
    raise ValueError(f"{name} is required")


def build_services(
    settings: Settings,
    *,
    db: Database | None = None,
    redis: Redis | None = None,
    email: EmailSender | None = None,
) -> Services:
    local = settings.env in (Environment.DEV, Environment.CI)
    database_url = _secret(settings.database_url)
    if db is None:
        if not database_url:
            raise ValueError("database_url is required")
        db = Database(database_url, pool_size=settings.db_pool_size, max_overflow=settings.db_max_overflow)
    if redis is None and _secret(settings.redis_url):
        redis = Redis.from_url(
            _secret(settings.redis_url) or "", socket_timeout=0.5, socket_connect_timeout=0.5
        )

    cipher: FieldCipher
    if settings.kms_key_id:
        cipher = AwsKmsEnvelopeCipher(settings.kms_key_id)
    else:
        if not local:
            raise ValueError("kms_key_id is required outside dev/ci")
        cipher = LocalAesGcmCipher(
            {"local-1": _key_bytes(settings.local_data_key, name="local_data_key", dev_fallback=True)},
            "local-1",
        )
    jwt_json = _secret(settings.jwt_signing_keys)
    if jwt_json:
        jwt_keys = JwtKeys.from_json(jwt_json)
    elif local:
        jwt_keys = JwtKeys.generate_ephemeral()
    else:
        raise ValueError("jwt_signing_keys is required outside dev/ci")

    if email is None:
        if not local:
            raise ValueError("an email sender must be configured outside dev/ci")
        from app.adapters.email import LoggingEmail  # noqa: PLC0415

        email = LoggingEmail()

    passwords = PasswordService(
        time_cost=settings.argon2_time_cost,
        memory_kib=settings.argon2_memory_kib,
        parallelism=settings.argon2_parallelism,
    )
    audit = AuditWriter(cipher, db)
    limiter = RateLimiter(redis)
    recovery = mfa.RecoveryCodeHasher(
        PasswordHasher(
            time_cost=settings.argon2_time_cost,
            memory_cost=settings.argon2_memory_kib,
            parallelism=settings.argon2_parallelism,
        )
    )
    identity = IdentityService(
        settings=settings,
        db=db,
        passwords=passwords,
        jwt_keys=jwt_keys,
        cipher=cipher,
        audit=audit,
        limiter=limiter,
        email=email,
        recovery=recovery,
    )
    return Services(
        settings=settings,
        db=db,
        redis=redis,
        cipher=cipher,
        blind_index=BlindIndex(
            _key_bytes(settings.blind_index_key, name="blind_index_key", dev_fallback=local)
        ),
        audit=audit,
        limiter=limiter,
        email=email,
        passwords=passwords,
        jwt=jwt_keys,
        identity=identity,
        pdp=PolicyDecisionPoint(db, redis, step_up_max_age_s=settings.step_up_max_age_s),
        idempotency=IdempotencyGuard(cipher),
    )


def build_app(surface: Surface, services: Services, routers: Sequence[APIRouter]) -> FastAPI:
    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        yield
        await services.aclose()

    app = create_app(surface, services.settings, routers=routers, lifespan=lifespan)
    app.state.services = services
    if services.settings.otel_endpoint:
        configure_telemetry(
            service=f"tijori-{surface.value}-api",
            environment=services.settings.env.value,
            otlp_endpoint=services.settings.otel_endpoint,
        )
        instrument_app(app, services.db.engine)

    async def db_ready() -> None:
        await services.db.ping()

    # Only authoritative dependencies gate readiness. Redis is a cache (ADR-03): if it fails the
    # API keeps serving from PostgreSQL, so it must not take nodes out of rotation (design §20).
    app.state.readiness.register("database", db_ready)
    checked = assert_routes_guarded(list(routers))
    if routers and checked == 0:
        raise RuntimeError("route guard check inspected no routes; refusing to start")
    app.state.guarded_route_count = checked
    return app
