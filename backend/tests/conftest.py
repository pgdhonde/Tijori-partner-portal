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
