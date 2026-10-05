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
    )


@pytest.fixture
def services(test_settings: Any, db: Database, redis: Any, email: Any) -> Any:
    from app.bootstrap import build_services  # noqa: PLC0415

    return build_services(test_settings, db=db, redis=redis, email=email)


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
    """Relay + in-memory broker + the M2 consumers (KYC, antivirus), running as partner_worker."""
    from app.audit.writer import AuditWriter  # noqa: PLC0415
    from app.core.broker import InMemoryBroker  # noqa: PLC0415
    from app.core.consumer import ConsumerRuntime  # noqa: PLC0415
    from app.core.relay import OutboxRelay  # noqa: PLC0415
    from app.modules.files.service import FileService  # noqa: PLC0415
    from app.modules.onboarding.verifications import KycWorker  # noqa: PLC0415

    broker = InMemoryBroker(max_deliveries=3)
    runtime = ConsumerRuntime(worker_db, broker)
    audit = AuditWriter(services.cipher, worker_db)
    await runtime.register(
        KycWorker(services.kyc, services.onboarding.crypto, services.cipher, audit).consumer()
    )
    await runtime.register(FileService(services.store, services.antivirus, audit).scanner_consumer())
    relay = OutboxRelay(worker_db, broker)

    class Pipeline:
        async def drain(self) -> None:
            for _ in range(5):  # consumers may emit further events
                await relay.publish_batch()
                await broker.drain()

    return Pipeline()
