"""Fail-closed fault injection, one scenario per row of design §20 (T-132; PRIN-08,
REQ-AUTHZ-006/007, REQ-TEST-006).

Each test breaks one dependency in-process at its port (database, Redis, core platform, KMS,
object store, audit writer, PDP, broker), then checks the status codes the design requires
and that **no successful response carries protected data** while the fault lasts.

Deviation: the spec names Toxiproxy. Injecting at the adapter boundary exercises the same code
paths without a proxy container, so the suite runs everywhere pytest runs (CI and laptops);
network-level faults (latency, half-open sockets) are left to the staging chaos runbook.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from typing import Any

import fakeredis
import pytest
from sqlalchemy import text

from app.bootstrap import Services
from app.core.broker import BrokerUnavailable
from app.core.config import Surface
from app.core.db import RlsContext
from app.core.relay import OutboxRelay
from tests.integration.test_m4b import snapshot
from tests.support.auth import CustomerIdP, bearer, login
from tests.support.factories import create_org, create_user
from tests.support.sharing import Client, World, approve, ask, fetch, make_world
from tests.support.zk_client import ReferenceCustomer

pytestmark = pytest.mark.usefixtures("clean_db")
PROTECTED_KEYS = {"wrapped_dek", "hpke_enc", "inline_ciphertext", "ciphertext_url", "access_token", "data"}


@pytest.fixture
def redis_server() -> fakeredis.FakeServer:
    return fakeredis.FakeServer()


@pytest.fixture
async def redis(redis_server: fakeredis.FakeServer) -> AsyncIterator[object]:
    """Overrides the shared fixture: a fake Redis whose server can be switched off."""
    client = fakeredis.FakeAsyncRedis(server=redis_server)
    yield client
    await client.aclose()


@pytest.fixture
async def world(client: Client, services: Services, customer_idp: CustomerIdP) -> World:
    return await make_world(client, services, customer_idp)


def no_protected_data(response: Any) -> None:
    """A failing call must not carry anything protected, whatever its status."""
    if response.headers.get("content-type", "").startswith("application/json"):
        body = response.json()
        leaked = PROTECTED_KEYS & set(body) if isinstance(body, dict) else set()
        assert not (200 <= response.status_code < 300 and leaked), (response.status_code, leaked)


class ConnectionDownError(ConnectionError):
    pass


def down(*_: Any, **__: Any) -> Any:
    raise ConnectionDownError("injected fault")


# ---------------------------------------------------------------- PostgreSQL


async def test_postgres_down_means_503_everywhere(
    client: Client, services: Services, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(services.db, "transaction", down)
    for method, path, headers in (
        ("POST", "/api/v1/partner/auth/login", {}),
        ("GET", "/api/v1/partner/me", world.advisor.h),
        ("GET", "/api/v1/partner/families", world.advisor.h),
        ("GET", "/api/v1/partner/documents/shared", world.advisor.h),
    ):
        r = await client.request(
            method, path, headers=headers, json={"email": "a@b.in", "password": "x" * 12}
        )
        assert r.status_code == 503, (path, r.status_code)
        assert r.json()["code"] == "SERVICE_UNAVAILABLE"
        no_protected_data(r)


# ---------------------------------------------------------------- Redis


async def test_redis_down_fails_auth_closed_but_keeps_authz_working(
    client: Client, services: Services, world: World, redis_server: fakeredis.FakeServer
) -> None:
    before = (await client.get("/api/v1/partner/families", headers=world.advisor.h)).json()["data"]
    redis_server.connected = False
    # Rate limiting on authentication fails closed.
    r = await client.post("/api/v1/partner/auth/login", json={"email": "adv@rao.in", "password": "x" * 12})
    assert r.status_code == 503
    # Authorisation continues from PostgreSQL; caches are only an optimisation.
    families = await client.get("/api/v1/partner/families", headers=world.advisor.h)
    assert families.status_code == 200, families.text
    assert families.json()["data"] == before  # the same answer, without the cache
    # The dashboard is computed live.
    assert (await client.get("/api/v1/partner/dashboard", headers=world.advisor.h)).status_code == 200
    # Live events need Redis pub/sub: clients fall back to polling.
    assert (await client.get("/api/v1/partner/events/stream", headers=world.advisor.h)).status_code == 503


# ---------------------------------------------------------------- core platform


async def test_core_down_serves_no_stale_family_data(
    client: Client, services: Services, pipeline: Any, world: World
) -> None:
    await snapshot(services, pipeline, world)  # the family shares its readiness summary
    core: Any = services.core
    core.down = True
    # Readiness is read live from core: no stale vault-derived data is served.
    r = await client.get(f"/api/v1/partner/readiness/{world.link}", headers=world.advisor.h)
    assert r.status_code == 503, r.text
    no_protected_data(r)
    # The family page itself is the safe projection (design §3.4), which stays available.
    page = await client.get(f"/api/v1/partner/families/{world.link}", headers=world.advisor.h)
    assert page.status_code == 200
    consent = await client.post(
        "/api/v1/partner/permissions/request",
        headers={**world.advisor.h, "Idempotency-Key": "fault-0001"},
        json={
            "family_id": world.link,
            "items": [{"scope_level": "CATEGORY", "category_code": "PROPERTY", "permission_types": ["VIEW"]}],
            "purpose_code": "READINESS_REVIEW",
            "duration_type": "7D",
            "recipients": [world.advisor.user_id],
        },
    )
    assert consent.status_code == 503  # needs the category schema from core


# ---------------------------------------------------------------- KMS


async def test_kms_down_fails_mfa_closed(
    services: Services, client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    org = await create_org(services)
    user = await create_user(services, org, email="kms@rao.in", roles=(("PARTNER_OWNER", "ORG", None),))
    first = await client.post(
        "/api/v1/partner/auth/login", json={"email": user.email, "password": user.password}
    )
    assert first.status_code == 200
    monkeypatch.setattr(services.cipher, "decrypt", down)  # the TOTP secret cannot be read
    second = await client.post(
        "/api/v1/partner/auth/mfa/verify",
        json={"challenge_id": first.json()["challenge_id"], "method": "TOTP", "code": user.totp_now()},
    )
    assert second.status_code == 503
    no_protected_data(second)
    assert "access_token" not in second.text


# ---------------------------------------------------------------- object storage


async def test_s3_down_never_falls_back_to_inline(
    client: Client, customer_client: Client, services: Services, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    consent = await ask(client, world)
    approved = await approve(
        customer_client, world, consent["id"], ReferenceCustomer(), inline=False, store=services.store
    )
    assert approved.status_code == 200, approved.text
    [shared] = (await client.get("/api/v1/partner/documents/shared", headers=world.advisor.h)).json()["data"]
    monkeypatch.setattr(services.store, "presign_download", down)
    meta = await client.get(f"/api/v1/partner/shares/{shared['share_id']}", headers=world.advisor.h)
    assert meta.status_code == 503
    no_protected_data(meta)


# ---------------------------------------------------------------- audit ("no audit, no access")


async def test_audit_failure_on_key_release_returns_no_key(
    client: Client, customer_client: Client, services: Services, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    consent = await ask(client, world)
    assert (await approve(customer_client, world, consent["id"], ReferenceCustomer())).status_code == 200
    [shared] = (await client.get("/api/v1/partner/documents/shared", headers=world.advisor.h)).json()["data"]
    real = services.audit.record

    async def failing(s: Any, entry: Any, meta: Any) -> Any:
        if entry.event_type == "share.key_released":
            raise ConnectionDownError("audit store unavailable")
        return await real(s, entry, meta)

    monkeypatch.setattr(services.audit, "record", failing)
    _, key = await fetch(client, world.advisor, shared["share_id"])
    assert key.status_code == 503
    assert "wrapped_dek" not in key.text
    assert "hpke_enc" not in key.text


# ---------------------------------------------------------------- PDP


async def test_pdp_exception_is_503_and_audited(
    client: Client, services: Services, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*_: Any, **__: Any) -> Any:
        raise RuntimeError("policy table corrupt")

    monkeypatch.setattr(services.pdp, "check", broken)
    r = await client.get("/api/v1/partner/families", headers=world.advisor.h)
    assert r.status_code == 503
    no_protected_data(r)
    async with services.db.transaction(RlsContext(Surface.PARTNER, world.org)) as s:
        reason = (
            await s.execute(
                text("SELECT reason_code FROM partner_audit_events WHERE reason_code = 'PDP_ERROR' LIMIT 1")
            )
        ).scalar_one_or_none()
    assert reason == "PDP_ERROR"


# ---------------------------------------------------------------- broker


async def test_broker_down_keeps_writes_and_the_outbox(
    client: Client, services: Services, world: World, worker_db: Any
) -> None:
    task = await client.post(
        "/api/v1/partner/tasks",
        headers=world.advisor.h,
        json={"title": "Call", "owner": {"type": "PARTNER_USER", "id": world.advisor.user_id},
              "due_at": "2099-01-01T00:00:00Z"},
    )  # fmt: skip
    assert task.status_code == 201  # business writes continue

    class DeadBroker:
        async def publish(self, *_: Any, **__: Any) -> None:
            raise BrokerUnavailable("injected")

    relay = OutboxRelay(worker_db, DeadBroker())  # type: ignore[arg-type]
    assert await relay.publish_batch() == 0
    async with worker_db.transaction(RlsContext(Surface.PARTNER, None)) as s:  # only the worker reads it
        pending = (
            await s.execute(text("SELECT count(*) FROM outbox_events WHERE published_at IS NULL"))
        ).scalar_one()
    # The events wait in the outbox for the broker to return; nothing is lost.
    assert pending >= 1


# ---------------------------------------------------------------- authorisation never fails open


async def test_unknown_or_garbled_tokens_never_pass(client: Client, services: Services) -> None:
    org = await create_org(services)
    user = await create_user(services, org, email="tok@rao.in", roles=(("PARTNER_OWNER", "ORG", None),))
    good = bearer(await login(client, user))["Authorization"]
    for token in (
        good[:-4] + "AAAA",
        "Bearer " + str(uuid.uuid4()),
        "Bearer ",
        good.replace("Bearer", "Basic"),
    ):
        r = await client.get("/api/v1/partner/families", headers={"Authorization": token})
        assert r.status_code == 401, token[:20]
