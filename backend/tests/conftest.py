"""Shared fixtures. Database tests request ``pg``/``db``; they skip locally when no PostgreSQL
binaries exist, but fail in CI (TJ_ENV=ci), where a database is mandatory."""

from __future__ import annotations

import asyncio
import os
from collections.abc import AsyncIterator, Iterator
from typing import Any

import pytest

from app.core.db import Database
from tests.support.pg import PgCluster, prepare_database, start_cluster, truncate_all


@pytest.fixture(scope="session")
def pg() -> Iterator[PgCluster]:
    cluster = start_cluster()
    if cluster is None:
        if os.environ.get("TJ_ENV") == "ci":
            pytest.fail("CI requires PostgreSQL (set TJ_TEST_PG_ADMIN_URL)")
        pytest.skip("no PostgreSQL available (install it or set TJ_TEST_PG_ADMIN_URL)")
    try:
        prepare_database(cluster)
        yield cluster
    finally:
        cluster.stop()


@pytest.fixture
def clean_db(pg: PgCluster) -> Iterator[PgCluster]:
    yield pg
    asyncio.run(truncate_all(pg))


@pytest.fixture
async def db(clean_db: PgCluster) -> AsyncIterator[Database]:
    """Connects as partner_app (RLS enforced), like the running API."""
    database = Database(clean_db.sqlalchemy_url("partner_app"), use_null_pool=True)
    yield database
    await database.dispose()


@pytest.fixture
async def migrator_db(clean_db: PgCluster) -> AsyncIterator[Database]:
    """Connects as the schema owner, for arranging test data that bypasses app rules."""
    database = Database(clean_db.sqlalchemy_url("partner_migrator"), use_null_pool=True)
    yield database
    await database.dispose()


# ---------------------------------------------------------------- app-level fixtures


@pytest.fixture
async def redis() -> AsyncIterator[object]:
    import fakeredis  # noqa: PLC0415

    client = fakeredis.FakeAsyncRedis()
    yield client
    await client.aclose()


@pytest.fixture
def email() -> object:
    from app.adapters.email import RecordingEmail  # noqa: PLC0415

    return RecordingEmail()


EDGE_SECRET = "test-only-edge-secret-for-the-referral-worker"


@pytest.fixture
def test_settings(clean_db: PgCluster) -> object:
    from app.core.config import Environment, Settings  # noqa: PLC0415

    return Settings(
        env=Environment.CI,
        database_url=clean_db.sqlalchemy_url("partner_app"),
        partner_allowed_origins=["https://partner.tijori.ai"],
        argon2_time_cost=1,
        argon2_memory_kib=8,
        argon2_parallelism=1,
        # Fixed test keys, so separately built services (partner and admin) read each other's data.
        local_data_key="dGVzdC1vbmx5LWxvY2FsLWRhdGEta2V5LTMyLWJ5dGU=",
        blind_index_key="dGVzdC1vbmx5LWJsaW5kLWluZGV4LWtleS0zMmJ5dGU=",
        referral_token_key="dGVzdC1vbmx5LXJlZmVycmFsLXRva2VuLWtleS0zMmI=",
        referral_edge_secret=EDGE_SECRET,
    )


@pytest.fixture
def services(test_settings: Any, db: Database, redis: Any, email: Any) -> Any:
    from app.bootstrap import build_services  # noqa: PLC0415

    built = build_services(test_settings, db=db, redis=redis, email=email)
    built.extras.update(sse_max_s=0.5, sse_heartbeat_s=0.1, sse_revalidate_s=0.2)  # short streams in tests
    return built


@pytest.fixture
async def client(services: Any) -> AsyncIterator[Any]:
    import httpx2  # noqa: PLC0415

    from app.entrypoints.partner_api import build  # noqa: PLC0415

    app = build(services.settings, services)
    transport = httpx2.ASGITransport(app=app, client=("203.0.113.10", 51000))
    async with httpx2.AsyncClient(transport=transport, base_url="https://partner.tijori.ai") as http:
        yield http


@pytest.fixture
async def worker_db(clean_db: PgCluster) -> AsyncIterator[Database]:
    """Connects as partner_worker: the relay, scheduler and consumers' role."""
    database = Database(clean_db.sqlalchemy_url("partner_worker"), use_null_pool=True)
    yield database
    await database.dispose()


# ---------------------------------------------------------------- M2: admin surface and event pipeline


@pytest.fixture
def admin_idp() -> object:
    from tests.support.auth import AdminIdP  # noqa: PLC0415

    return AdminIdP()


@pytest.fixture
async def admin_db(clean_db: PgCluster) -> AsyncIterator[Database]:
    """Connects as admin_partner_app, like the deployed admin API."""
    database = Database(clean_db.sqlalchemy_url("admin_partner_app"), use_null_pool=True)
    yield database
    await database.dispose()


@pytest.fixture
def admin_services(
    test_settings: Any, admin_db: Database, redis: Any, email: Any, services: Any, admin_idp: Any
) -> Any:
    from app.bootstrap import build_services  # noqa: PLC0415
    from tests.support.auth import ADMIN_ISSUER  # noqa: PLC0415

    settings = test_settings.model_copy(
        update={"admin_jwks": admin_idp.jwks_json(), "admin_token_issuer": ADMIN_ISSUER}
    )
    # Same keys and object store as the partner API, as in a real deployment.
    return build_services(
        settings, db=admin_db, redis=redis, email=email, store=services.store, kyc=services.kyc
    )


@pytest.fixture
async def admin_client(admin_services: Any) -> AsyncIterator[Any]:
    import httpx2  # noqa: PLC0415

    from app.entrypoints.admin_partner_api import build as build_admin  # noqa: PLC0415

    app = build_admin(admin_services.settings, admin_services)
    transport = httpx2.ASGITransport(app=app, client=("198.51.100.7", 52000))
    async with httpx2.AsyncClient(transport=transport, base_url="https://admin.tijori.ai") as http:
        yield http


@pytest.fixture
async def pipeline(services: Any, worker_db: Database) -> Any:
    """Relay + in-memory broker + the worker consumers, running as partner_worker.

    Consumers share the API's fake core platform and object store, as one dev stack would.
    """
    from app.audit.export import AuditExporter  # noqa: PLC0415
    from app.audit.seal import AuditSealer  # noqa: PLC0415
    from app.audit.writer import AuditWriter  # noqa: PLC0415
    from app.core.broker import InMemoryBroker  # noqa: PLC0415
    from app.core.clock import utcnow  # noqa: PLC0415
    from app.core.consumer import ConsumerRuntime  # noqa: PLC0415
    from app.core.relay import OutboxRelay  # noqa: PLC0415
    from app.modules.checklists.service import ChecklistService  # noqa: PLC0415
    from app.modules.commissions.service import CommissionService  # noqa: PLC0415
    from app.modules.dashboard import counters  # noqa: PLC0415
    from app.modules.families.projections import SnapshotProjector  # noqa: PLC0415
    from app.modules.families.service import FamilyService  # noqa: PLC0415
    from app.modules.files.service import FileService  # noqa: PLC0415
    from app.modules.grants.service import GrantService  # noqa: PLC0415
    from app.modules.notifications.service import NotificationService, Publisher  # noqa: PLC0415
    from app.modules.onboarding.verifications import KycWorker  # noqa: PLC0415
    from app.modules.organisations.termination import TerminationService  # noqa: PLC0415
    from app.modules.privacy.retention import RetentionService  # noqa: PLC0415
    from app.modules.referrals.attribution import AttributionService  # noqa: PLC0415
    from app.modules.referrals.codes import CodeService  # noqa: PLC0415
    from app.modules.referrals.funnel import FunnelService  # noqa: PLC0415
    from app.modules.shares.rewrap import RewrapService  # noqa: PLC0415
    from app.modules.team.offboarding import family_notice_consumer  # noqa: PLC0415

    broker = InMemoryBroker(max_deliveries=3)
    runtime = ConsumerRuntime(worker_db, broker)
    audit = AuditWriter(services.cipher, worker_db)
    projector = SnapshotProjector(services.core, services.redis)
    checklists = ChecklistService(audit, services.core)
    grants = GrantService(audit)
    notifications = NotificationService(services.email, Publisher(services.redis))
    commissions = CommissionService(audit)
    sealer = AuditSealer(services.store)
    retention = RetentionService(audit, services.store)
    families = FamilyService(
        db=worker_db,
        audit=audit,
        cipher=services.cipher,
        blind_index=services.blind_index,
        limiter=services.limiter,
        core=services.core,
    )
    for consumer in (
        KycWorker(services.kyc, services.onboarding.crypto, services.cipher, audit).consumer(),
        FileService(services.store, services.antivirus, audit).scanner_consumer(),
        projector.link_consumer(),
        projector.core_consumer(),
        checklists.activation_consumer(),
        checklists.signal_consumer(),
        families.expiry_consumer(),
        *grants.consumers(),
        *RewrapService(audit, services.core).consumers(),
        *notifications.consumers(),
        *counters.consumers(),
        CodeService(audit).activation_consumer(),
        AttributionService(services.referral_tokens, audit).consumer(),
        FunnelService().consumer(),
        *commissions.consumers(),
        family_notice_consumer(services.core),
        TerminationService(audit).consumer(),
        sealer.consumer(),
        *AuditExporter(services.store).consumers(),
        retention.consumer(),
    ):
        await runtime.register(consumer)
    relay = OutboxRelay(worker_db, broker)

    class Pipeline:
        def __init__(self) -> None:
            self.broker = broker
            self.projector = projector
            self.families = families
            self.grants = grants
            self.notifications = notifications
            self.commissions = commissions
            self.sealer = sealer
            self.retention = retention
            self.db = worker_db

        async def drain(self) -> None:
            for _ in range(5):  # consumers may emit further events
                await relay.publish_batch()
                await broker.drain()

        async def core_event(
            self, event_type: str, family_id: Any, *, at: Any = None, event_id: Any = None, **data: Any
        ) -> Any:
            """Deliver an event as the core platform would (it has no organisation)."""
            from app.core.events import Event  # noqa: PLC0415
            from app.core.ids import uuid7  # noqa: PLC0415

            event = Event(
                event_id or uuid7(), event_type, 1, at or utcnow(), "family", family_id, None, None,
                family_id, {"family_id": str(family_id), **data},
            )  # fmt: skip
            await broker.publish(event_type, event.to_bytes(), message_id=str(event.id))
            await broker.drain()
            return event

    return Pipeline()


@pytest.fixture
def customer_idp() -> object:
    from tests.support.auth import CustomerIdP  # noqa: PLC0415

    return CustomerIdP()


@pytest.fixture
async def customer_db(clean_db: PgCluster) -> AsyncIterator[Database]:
    database = Database(clean_db.sqlalchemy_url("customer_partner_app"), use_null_pool=True)
    yield database
    await database.dispose()


@pytest.fixture
async def customer_client(
    test_settings: Any, customer_db: Database, redis: Any, email: Any, services: Any, customer_idp: Any
) -> AsyncIterator[Any]:
    import httpx2  # noqa: PLC0415

    from app.bootstrap import build_services  # noqa: PLC0415
    from app.entrypoints.customer_partner_api import build as build_customer  # noqa: PLC0415
    from tests.support.auth import CUSTOMER_ISSUER  # noqa: PLC0415

    settings = test_settings.model_copy(
        update={"customer_jwks": customer_idp.jwks_json(), "customer_token_issuer": CUSTOMER_ISSUER}
    )
    built = build_services(
        settings, db=customer_db, redis=redis, email=email, core=services.core, store=services.store
    )
    app = build_customer(settings, built)
    transport = httpx2.ASGITransport(app=app, client=("198.51.100.20", 53000))
    async with httpx2.AsyncClient(transport=transport, base_url="https://app.tijori.ai") as http:
        yield http
