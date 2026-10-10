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

from app.audit.export import AuditExporter
from app.audit.seal import AuditSealer
from app.audit.writer import AuditWriter
from app.authz.admin_context import AdminAuthenticator
from app.authz.customer_context import CustomerAuthenticator
from app.authz.guards import assert_routes_guarded
from app.authz.pdp import PolicyDecisionPoint
from app.core.app_factory import create_app
from app.core.config import Environment, Settings, Surface
from app.core.consumer import Consumer
from app.core.db import Database
from app.core.idempotency import IdempotencyGuard
from app.core.kms import AwsKmsEnvelopeCipher, BlindIndex, FieldCipher, LocalAesGcmCipher
from app.core.pagination import CursorCodec
from app.core.rate_limit import RateLimiter
from app.core.storage import MemoryObjectStore, ObjectStore, S3ObjectStore
from app.core.telemetry import configure_telemetry, instrument_app
from app.modules.checklists.service import ChecklistService
from app.modules.commissions.service import CommissionService
from app.modules.consents.decision import DecisionService
from app.modules.consents.service import ConsentService
from app.modules.dashboard import counters as dashboard_counters
from app.modules.dashboard.service import DashboardService
from app.modules.families.projections import SnapshotProjector
from app.modules.families.service import FamilyService
from app.modules.files.service import FileService
from app.modules.grants.service import GrantService
from app.modules.identity import mfa
from app.modules.identity.passwords import PasswordService
from app.modules.identity.service import IdentityService
from app.modules.identity.tokens import JwtKeys
from app.modules.keys.service import KeyService
from app.modules.notifications.service import NotificationService, Publisher
from app.modules.onboarding.profile import ProfileCrypto
from app.modules.onboarding.service import OnboardingService
from app.modules.onboarding.verifications import KycWorker
from app.modules.organisations.admin_service import AdminOrgService
from app.modules.organisations.termination import TerminationService
from app.modules.privacy.retention import RetentionService
from app.modules.readiness.service import ReadinessService
from app.modules.referrals.attribution import AttributionService
from app.modules.referrals.clicks import AttributionTokens, ClickService
from app.modules.referrals.codes import CodeService
from app.modules.referrals.funnel import FunnelService
from app.modules.requests.service import RequestService
from app.modules.shares.rewrap import RewrapService
from app.modules.shares.service import ShareService
from app.modules.tasks.service import TaskService
from app.modules.team.offboarding import OffboardingService, family_notice_consumer
from app.modules.team.service import TeamService
from app.ports.antivirus import Antivirus, ClamdAntivirus, FakeAntivirus
from app.ports.bot import BotVerifier, DevBotVerifier, TurnstileVerifier
from app.ports.core_platform import CorePlatformPort, FakeCoreAdapter, UnavailableCore
from app.ports.email import EmailSender
from app.ports.kyc import KycProvider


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
    store: ObjectStore
    antivirus: Antivirus
    files: FileService
    kyc: KycProvider
    onboarding: OnboardingService
    team: TeamService
    keys: KeyService
    admin_orgs: AdminOrgService
    core: CorePlatformPort
    cursors: CursorCodec
    families: FamilyService
    projector: SnapshotProjector
    checklists: ChecklistService
    readiness: ReadinessService
    consents: ConsentService
    requests: RequestService
    decisions: DecisionService
    shares: ShareService
    grants: GrantService
    rewraps: RewrapService
    tasks: TaskService
    notifications: NotificationService
    dashboard: DashboardService
    referral_codes: CodeService
    clicks: ClickService
    commissions: CommissionService
    offboarding: OffboardingService
    audit_exports: AuditExporter
    referral_tokens: AttributionTokens | None = None
    referral_edge_secret: bytes | None = None
    admin_auth: AdminAuthenticator | None = None
    customer_auth: CustomerAuthenticator | None = None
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


def referral_tokens(settings: Settings, *, local: bool) -> AttributionTokens | None:
    """None in a deployed env without the key: clicks fail closed and signups are not attributed."""
    if _secret(settings.referral_token_key) or local:
        return AttributionTokens(
            _key_bytes(settings.referral_token_key, name="referral_token_key", dev_fallback=local)
        )
    return None


def _edge_secret(settings: Settings) -> bytes | None:
    raw = _secret(settings.referral_edge_secret)
    if raw is not None and len(raw) < 32:
        raise ValueError("referral_edge_secret must be at least 32 characters")
    return raw.encode() if raw else None


def _cipher(settings: Settings, *, local: bool) -> FieldCipher:
    if settings.kms_key_id:
        return AwsKmsEnvelopeCipher(settings.kms_key_id)
    if not local:
        raise ValueError("kms_key_id is required outside dev/ci")
    return LocalAesGcmCipher(
        {"local-1": _key_bytes(settings.local_data_key, name="local_data_key", dev_fallback=True)},
        "local-1",
    )


def build_worker_consumers(
    settings: Settings,
    db: Database,
    *,
    email: EmailSender | None = None,
    redis: Redis | None = None,
    core: CorePlatformPort | None = None,
    store: ObjectStore | None = None,
) -> list[Consumer]:
    """Event consumers that need keys or adapters (run by app.entrypoints.worker as partner_worker)."""
    local = settings.env in (Environment.DEV, Environment.CI)
    cipher = _cipher(settings, local=local)
    blind_index = BlindIndex(_key_bytes(settings.blind_index_key, name="blind_index_key", dev_fallback=local))
    store, antivirus, kyc, _ = _adapters(settings, local=local, store=store, kyc=None)
    audit = AuditWriter(cipher, db)
    if core is None:
        core = FakeCoreAdapter() if local else UnavailableCore()
    if redis is None and _secret(settings.redis_url):
        redis = Redis.from_url(
            _secret(settings.redis_url) or "", socket_timeout=0.5, socket_connect_timeout=0.5
        )
    if email is None:
        if not local:
            raise ValueError("an email sender must be configured outside dev/ci")
        from app.adapters.email import LoggingEmail  # noqa: PLC0415

        email = LoggingEmail()
    projector = SnapshotProjector(core)
    checklists = ChecklistService(audit, core)
    families = FamilyService(
        db=db, audit=audit, cipher=cipher, blind_index=blind_index, limiter=RateLimiter(None), core=core
    )
    return [
        KycWorker(kyc, ProfileCrypto(cipher, blind_index), cipher, audit).consumer(),
        FileService(store, antivirus, audit).scanner_consumer(),
        projector.link_consumer(),
        projector.core_consumer(),
        checklists.activation_consumer(),
        checklists.signal_consumer(),
        families.expiry_consumer(),
        *GrantService(audit).consumers(),
        *RewrapService(audit, core).consumers(),
        *NotificationService(email, Publisher(redis)).consumers(),
        *dashboard_counters.consumers(),
        CodeService(audit).activation_consumer(),
        AttributionService(referral_tokens(settings, local=local), audit).consumer(),
        FunnelService().consumer(),
        *CommissionService(audit).consumers(),
        family_notice_consumer(core),
        TerminationService(audit).consumer(),
        AuditSealer(store).consumer(),
        *AuditExporter(store).consumers(),
        RetentionService(audit, store).consumer(),
    ]


def _adapters(
    settings: Settings, *, local: bool, store: ObjectStore | None, kyc: KycProvider | None
) -> tuple[ObjectStore, Antivirus, KycProvider, BotVerifier | None]:
    """Infrastructure adapters. Fakes are allowed only in dev/ci; deployed envs get real ones."""
    if store is None:
        if settings.s3_endpoint_url or not local:
            store = S3ObjectStore(
                prefix=settings.s3_bucket_prefix,
                region=settings.s3_region,
                endpoint_url=settings.s3_endpoint_url,
            )
        else:
            store = MemoryObjectStore(settings.s3_bucket_prefix)
    antivirus: Antivirus = (
        FakeAntivirus() if local else ClamdAntivirus(settings.clamav_host, settings.clamav_port)
    )
    if kyc is None:
        if local:
            from app.adapters.fake_kyc import FakeKyc  # noqa: PLC0415

            kyc = FakeKyc()
        else:
            from app.adapters.manual_kyc import ManualReviewKyc  # noqa: PLC0415

            kyc = ManualReviewKyc()  # never auto-verifies until a provider is contracted
    # None (deployed without a Turnstile secret): public applications fail closed with 503.
    turnstile = _secret(settings.turnstile_secret)
    bot: BotVerifier | None = (
        TurnstileVerifier(turnstile) if turnstile else DevBotVerifier() if local else None
    )
    return store, antivirus, kyc, bot


def build_services(
    settings: Settings,
    *,
    db: Database | None = None,
    redis: Redis | None = None,
    email: EmailSender | None = None,
    store: ObjectStore | None = None,
    kyc: KycProvider | None = None,
    core: CorePlatformPort | None = None,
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

    cipher = _cipher(settings, local=local)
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
    blind_index = BlindIndex(_key_bytes(settings.blind_index_key, name="blind_index_key", dev_fallback=local))
    pdp = PolicyDecisionPoint(db, redis, step_up_max_age_s=settings.step_up_max_age_s)
    store, antivirus, kyc, bot = _adapters(settings, local=local, store=store, kyc=kyc)
    files = FileService(store, antivirus, audit)
    onboarding = OnboardingService(
        settings=settings,
        db=db,
        audit=audit,
        limiter=limiter,
        email=email,
        identity=identity,
        pdp=pdp,
        bot=bot,
        crypto=ProfileCrypto(cipher, blind_index),
        files=files,
    )
    admin_auth = (
        AdminAuthenticator.from_json(
            settings.admin_jwks, issuer=settings.admin_token_issuer, audience=settings.admin_token_audience
        )
        if settings.admin_jwks
        else None
    )
    if core is None:
        core = FakeCoreAdapter() if local else UnavailableCore()  # fail closed until integrated
    customer_auth = (
        CustomerAuthenticator.from_json(
            settings.customer_jwks,
            issuer=settings.customer_token_issuer,
            audience=settings.customer_token_audience,
        )
        if settings.customer_jwks
        else None
    )
    cursors = CursorCodec([_key_bytes(settings.cursor_hmac_key, name="cursor_hmac_key", dev_fallback=local)])
    consents = ConsentService(audit=audit, limiter=limiter, core=core)
    tokens = referral_tokens(settings, local=local)
    return Services(
        settings=settings,
        db=db,
        redis=redis,
        cipher=cipher,
        blind_index=blind_index,
        audit=audit,
        limiter=limiter,
        email=email,
        passwords=passwords,
        jwt=jwt_keys,
        identity=identity,
        pdp=pdp,
        idempotency=IdempotencyGuard(cipher),
        store=store,
        antivirus=antivirus,
        files=files,
        kyc=kyc,
        onboarding=onboarding,
        team=TeamService(audit=audit, identity=identity, pdp=pdp),
        keys=KeyService(audit),
        admin_orgs=AdminOrgService(db, audit, email),
        admin_auth=admin_auth,
        core=core,
        cursors=cursors,
        families=FamilyService(
            db=db, audit=audit, cipher=cipher, blind_index=blind_index, limiter=limiter, core=core
        ),
        projector=SnapshotProjector(core, redis),
        checklists=ChecklistService(audit, core),
        readiness=ReadinessService(core, redis),
        consents=consents,
        requests=RequestService(audit=audit, consents=consents, core=core),
        decisions=DecisionService(audit, store),
        shares=ShareService(audit, store),
        grants=GrantService(audit),
        rewraps=RewrapService(audit, core),
        tasks=TaskService(audit),
        notifications=NotificationService(email, Publisher(redis)),
        dashboard=DashboardService(redis),
        referral_codes=CodeService(audit),
        clicks=ClickService(tokens, limiter),
        commissions=CommissionService(audit),
        audit_exports=AuditExporter(store),
        offboarding=OffboardingService(audit=audit, identity=identity, grants=GrantService(audit), core=core),
        referral_tokens=tokens,
        referral_edge_secret=_edge_secret(settings),
        customer_auth=customer_auth,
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
