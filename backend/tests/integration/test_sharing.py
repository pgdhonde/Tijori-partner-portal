"""M4 zero-knowledge sharing end to end against real PostgreSQL (T-089–T-099).

The family's side is the reference client in ``tests/support/zk_client.py`` (pyhpke +
cryptography); the partner side unwraps with the device's private key. The server only stores
ciphertext and wrapped keys, which ``test_server_never_sees_plaintext`` checks byte for byte.
"""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

import asyncpg
import pytest
from sqlalchemy import text

from app.bootstrap import Services
from app.core.clock import utcnow
from app.core.config import Surface
from app.core.db import RlsContext
from app.core.ids import Prefix, encode_id
from app.core.storage import BucketClass
from tests.support.auth import CustomerIdP, bearer, login
from tests.support.factories import create_user
from tests.support.pg import PgCluster
from tests.support.sharing import (
    CANARY,
    Client,
    World,
    approve,
    ask,
    consent_body,
    fetch,
    make_world,
    partner_session,
    partner_with_key,
)
from tests.support.zk_client import ReferenceCustomer, b64, open_share

pytestmark = pytest.mark.usefixtures("clean_db")


@pytest.fixture
async def world(client: Client, services: Services, customer_idp: CustomerIdP) -> World:
    return await make_world(client, services, customer_idp)


# ================================================================ the happy path


async def test_zero_knowledge_round_trip(client: Client, customer_client: Client, world: World) -> None:
    w = world
    consent = await ask(client, w)
    assert consent["status"] == "PENDING"
    assert consent["warnings"] == ["BROAD_SCOPE"]

    listed = (await customer_client.get("/api/v1/app/partner-consent-requests", headers=w.customer)).json()[
        "data"
    ]
    assert [c["id"] for c in listed] == [consent["id"]]
    view = listed[0]
    assert view["family_ref"] == w.link
    assert view["organisation"]["display_name"] == "Rao & Co"
    assert view["purpose_label"]
    [recipient] = view["recipients"]
    assert [k["key_id"] for k in recipient["keys"]] == [w.advisor.key_id]
    assert recipient["keys"][0]["fingerprint"] == w.advisor.device.fingerprint

    ref = ReferenceCustomer()
    r = await approve(customer_client, w, consent["id"], ref)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "APPROVED"

    shared = (await client.get("/api/v1/partner/documents/shared", headers=w.advisor.h)).json()["data"]
    assert len(shared) == 1
    share_id = shared[0]["share_id"]
    assert shared[0]["family_id"] == w.link
    meta, key = await fetch(client, w.advisor, share_id)
    assert meta.status_code == 200, meta.text
    assert meta.headers["cache-control"] == "no-store"
    assert key.status_code == 200, key.text
    assert key.headers["cache-control"] == "no-store"
    assert meta.json()["family_id"] == w.link
    assert meta.json()["download_allowed"] is False
    assert open_share(w.advisor.device, meta.json(), key.json()) == CANARY

    mine = (await client.get("/api/v1/partner/permissions/mine", headers=w.advisor.h)).json()["data"]
    assert [(g["permission_type"], g["status"], g["scope"]["scope_level"]) for g in mine] == [
        ("VIEW", "ACTIVE", "CATEGORY")
    ]
    assert mine[0]["family_id"] == w.link
    register = (await customer_client.get("/api/v1/app/partner-permissions", headers=w.customer)).json()[
        "data"
    ]
    assert [g["id"] for g in register] == [mine[0]["id"]]
    assert register[0]["organisation"]["display_name"] == "Rao & Co"


async def test_server_never_sees_plaintext(
    client: Client, customer_client: Client, world: World, clean_db: PgCluster
) -> None:
    """Plaintext canary: neither the content nor the data key appears anywhere in the database."""
    ref = ReferenceCustomer()
    consent = await ask(client, world)
    assert (await approve(customer_client, world, consent["id"], ref)).status_code == 200
    [dek] = ref.deks.values()
    needles = [CANARY, CANARY.hex().encode(), dek.hex().encode(), b64(dek).encode(), b64(CANARY).encode()]
    conn = await asyncpg.connect(clean_db.dsn(clean_db.admin_user))
    try:
        tables = [
            r["relname"]
            for r in await conn.fetch(
                "SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                "WHERE n.nspname = 'public' AND c.relkind = 'r'"
            )
        ]
        hits = []
        for table in tables:
            for row in await conn.fetch(f'SELECT t::text AS v FROM "{table}" t'):  # noqa: S608
                value = row["v"].encode()
                hits += [table for n in needles if n in value]
    finally:
        await conn.close()
    assert hits == []


async def test_s3_share_needs_a_complete_upload(
    client: Client, customer_client: Client, world: World, services: Services
) -> None:
    ref = ReferenceCustomer()
    consent = await ask(client, world)
    r = await approve(customer_client, world, consent["id"], ref, inline=False)  # nothing uploaded
    assert r.status_code == 422
    assert r.json()["errors"][0]["code"] == "missing_upload"

    ok = await approve(customer_client, world, consent["id"], ref, inline=False, store=services.store)
    assert ok.status_code == 200, ok.text
    [shared] = (await client.get("/api/v1/partner/documents/shared", headers=world.advisor.h)).json()["data"]
    meta, key = await fetch(client, world.advisor, shared["share_id"])
    body = meta.json()
    assert body["inline_ciphertext"] is None
    assert body["ciphertext_url"]
    assert body["ciphertext_url_expires_in"] == 60
    blob = await services.store.read(BucketClass.SHARES, _storage_key(body["ciphertext_url"]))
    assert open_share(world.advisor.device, body, key.json(), blob) == CANARY


def _storage_key(url: str) -> str:
    return url.split("?", 1)[0].split("/", 3)[3]  # memory://<bucket>/<key>


async def test_deny_creates_nothing(client: Client, customer_client: Client, world: World) -> None:
    consent = await ask(client, world)
    r = await customer_client.post(
        f"/api/v1/app/partner-consent-requests/{consent['id']}/decision",
        headers=world.customer,
        json={"decision": "DENY"},
    )
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "DENIED"
    assert (await client.get("/api/v1/partner/permissions/mine", headers=world.advisor.h)).json()[
        "data"
    ] == []
    again = await customer_client.post(
        f"/api/v1/app/partner-consent-requests/{consent['id']}/decision",
        headers=world.customer,
        json={"decision": "DENY"},
    )
    assert again.status_code == 409


# ================================================================ decision validation


@pytest.mark.parametrize(
    ("tamper", "field", "code"),
    [
        (lambda b: b["wrapped_keys"][0].update(hpke_info=b64(b"{}")), "wrapped_keys.0", "binding"),
        (lambda b: b["wrapped_keys"].clear(), "wrapped_keys", "incomplete"),
        (lambda b: b["shares"][0]["manifest"].update(family_id="lnk_other"), "shares.0.manifest", "binding"),
        (lambda b: b["shares"][0]["manifest"].update(schema_version="x"), "shares.0.manifest", "binding"),
        (lambda b: b["items"].clear(), "items", "incomplete"),
        (lambda b: b.update(approved_expires_at=(utcnow() + timedelta(days=60)).isoformat()), "approved_expires_at", "lengthened"),
    ],
)  # fmt: skip
async def test_decision_rejects_unbound_material(
    client: Client, customer_client: Client, world: World, tamper: Any, field: str, code: str
) -> None:
    consent = await ask(client, world)
    r = await approve(customer_client, world, consent["id"], ReferenceCustomer(), tamper=tamper)
    assert r.status_code == 422, r.text
    err = r.json()["errors"][0]
    assert (err["field"], err["code"]) == (field, code)
    assert (await client.get("/api/v1/partner/permissions/mine", headers=world.advisor.h)).json()[
        "data"
    ] == []


async def test_decision_needs_a_recent_approver(
    client: Client, customer_client: Client, world: World, customer_idp: CustomerIdP
) -> None:
    consent = await ask(client, world)
    url = f"/api/v1/app/partner-consent-requests/{consent['id']}/decision"
    member = customer_idp.headers(world.family_id, role="MEMBER")
    assert (await customer_client.post(url, headers=member, json={"decision": "DENY"})).status_code == 403
    stale = customer_idp.headers(world.family_id, auth_age_s=3600)
    r = await customer_client.post(url, headers=stale, json={"decision": "DENY"})
    assert r.json()["code"] == "AUTH_STEP_UP_REQUIRED"


async def test_other_family_cannot_see_or_decide(
    client: Client, customer_client: Client, world: World, customer_idp: CustomerIdP
) -> None:
    consent = await ask(client, world)
    other = customer_idp.headers(uuid.uuid4())
    assert (await customer_client.get("/api/v1/app/partner-consent-requests", headers=other)).json()[
        "data"
    ] == []
    r = await customer_client.get(f"/api/v1/app/partner-consent-requests/{consent['id']}", headers=other)
    assert r.status_code == 404
    r = await customer_client.post(
        f"/api/v1/app/partner-consent-requests/{consent['id']}/decision",
        headers=other,
        json={"decision": "DENY"},
    )
    assert r.status_code == 404


# ================================================================ consent request validation


@pytest.mark.parametrize(
    ("over", "status", "code"),
    [
        ({"purpose_code": "LEGAL_ADVICE"}, 422, "PURPOSE_NOT_ALLOWED"),
        ({"duration_type": "UNTIL_CASE_COMPLETION"}, 422, "VALIDATION_FAILED"),
        ({"duration_type": "90D"}, 422, "DURATION_EXCEEDS_PURPOSE_MAX"),
        ({"items": [{"scope_level": "CATEGORY", "category_code": "NOPE", "permission_types": ["VIEW"]}]}, 422, "VALIDATION_FAILED"),
        ({"items": [{"scope_level": "CATEGORY", "category_code": "PROPERTY", "permission_types": ["EDIT"]}]}, 422, "VALIDATION_FAILED"),
        ({"recipients": ["pus_garbage"]}, 422, "VALIDATION_FAILED"),
        ({"family_id": "lnk_garbage"}, 404, "RESOURCE_NOT_FOUND"),
    ],
)  # fmt: skip
async def test_consent_request_validation(
    client: Client, world: World, over: dict[str, Any], status: int, code: str
) -> None:
    r = await client.post(
        "/api/v1/partner/permissions/request",
        headers={**world.advisor.h, "Idempotency-Key": "cons-bad-1"},
        json=consent_body(world, **over),
    )
    assert r.status_code == status, r.text
    assert r.json()["code"] == code


async def test_recipient_without_device_key_is_refused(
    client: Client, services: Services, world: World
) -> None:
    other = await create_user(services, world.org, email="nokey@rao.in", roles=(("ADVISOR", "ORG", None),))
    r = await client.post(
        "/api/v1/partner/permissions/request",
        headers={**world.advisor.h, "Idempotency-Key": "cons-nokey"},
        json=consent_body(world, recipients=[encode_id(Prefix.USER, other.id)]),
    )
    assert r.status_code == 422
    assert r.json()["errors"][0]["code"] == "no_device_key"


async def test_consent_requests_are_rate_limited_per_family(client: Client, world: World) -> None:
    for n in range(5):
        await ask(client, world, key=f"cons-rl-{n}")
    r = await client.post(
        "/api/v1/partner/permissions/request",
        headers={**world.advisor.h, "Idempotency-Key": "cons-rl-6"},
        json=consent_body(world),
    )
    assert r.status_code == 429


async def test_cancel_consent_request(client: Client, customer_client: Client, world: World) -> None:
    consent = await ask(client, world)
    r = await client.post(
        f"/api/v1/partner/permissions/requests/{consent['id']}/cancel", headers=world.advisor.h
    )
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "CANCELLED"
    r = await customer_client.post(
        f"/api/v1/app/partner-consent-requests/{consent['id']}/decision",
        headers=world.customer,
        json={"decision": "DENY"},
    )
    assert r.status_code == 409
    listed = (await client.get("/api/v1/partner/permissions/requests", headers=world.advisor.h)).json()[
        "data"
    ]
    assert [c["status"] for c in listed] == ["CANCELLED"]


# ================================================================ key release rules


async def test_revocation_stops_key_release_immediately(
    client: Client, customer_client: Client, world: World
) -> None:
    consent = await ask(client, world)
    assert (await approve(customer_client, world, consent["id"], ReferenceCustomer())).status_code == 200
    [grant] = (await client.get("/api/v1/partner/permissions/mine", headers=world.advisor.h)).json()["data"]
    [shared] = (await client.get("/api/v1/partner/documents/shared", headers=world.advisor.h)).json()["data"]

    r = await customer_client.post(
        f"/api/v1/app/partner-permissions/{grant['id']}/revoke", headers=world.customer, json={}
    )
    assert r.status_code == 200, r.text
    assert r.json()["data"][0]["status"] == "REVOKED"
    meta, key = await fetch(client, world.advisor, shared["share_id"])
    assert (meta.status_code, meta.json()["code"]) == (403, "PERMISSION_REVOKED")
    assert (key.status_code, key.json()["code"]) == (403, "PERMISSION_REVOKED")
    assert (await client.get("/api/v1/partner/documents/shared", headers=world.advisor.h)).json()[
        "data"
    ] == []
    again = await customer_client.post(
        f"/api/v1/app/partner-permissions/{grant['id']}/revoke", headers=world.customer, json={}
    )
    assert again.status_code == 409


async def test_relinquish_and_revoke_whole_consent(
    client: Client, customer_client: Client, world: World
) -> None:
    consent = await ask(
        client,
        world,
        items=[{"scope_level": "CATEGORY", "category_code": "PROPERTY", "permission_types": ["DOWNLOAD"]}],
    )
    assert (await approve(customer_client, world, consent["id"], ReferenceCustomer())).status_code == 200
    mine = (await client.get("/api/v1/partner/permissions/mine", headers=world.advisor.h)).json()["data"]
    assert sorted(g["permission_type"] for g in mine) == ["DOWNLOAD", "VIEW"]  # DOWNLOAD implies VIEW
    view = next(g for g in mine if g["permission_type"] == "VIEW")
    r = await client.post(f"/api/v1/partner/permissions/{view['id']}/relinquish", headers=world.advisor.h)
    assert r.status_code == 204
    mine = (await client.get("/api/v1/partner/permissions/mine", headers=world.advisor.h)).json()["data"]
    assert {g["status"] for g in mine} == {"REVOKED"}  # siblings go with it
    r = await customer_client.post(
        f"/api/v1/app/partner-consent-requests/{consent['id']}/revoke", headers=world.customer, json={}
    )
    assert r.status_code == 409  # nothing left to revoke


async def test_shares_are_invisible_to_other_users(
    client: Client, customer_client: Client, world: World, services: Services
) -> None:
    consent = await ask(client, world)
    assert (await approve(customer_client, world, consent["id"], ReferenceCustomer())).status_code == 200
    [shared] = (await client.get("/api/v1/partner/documents/shared", headers=world.advisor.h)).json()["data"]
    colleague = await create_user(services, world.org, email="col@rao.in", roles=(("ADVISOR", "ORG", None),))
    other = await partner_with_key(client, colleague)
    meta, key = await fetch(client, other, shared["share_id"])
    assert meta.status_code == 404
    assert key.status_code == 404
    # Neither a tampered ID nor someone else's key works for the recipient either.
    bad = await client.get(
        f"/api/v1/partner/shares/{shared['share_id']}/key",
        headers=world.advisor.h,
        params={"key_id": other.key_id},
    )
    assert bad.status_code == 404
    assert (
        await client.get("/api/v1/partner/shares/shr_garbage", headers=world.advisor.h)
    ).status_code == 404


async def test_key_works_only_on_its_own_device(
    client: Client, customer_client: Client, world: World
) -> None:
    consent = await ask(client, world)
    assert (await approve(customer_client, world, consent["id"], ReferenceCustomer())).status_code == 200
    [shared] = (await client.get("/api/v1/partner/documents/shared", headers=world.advisor.h)).json()["data"]
    h, _ = await partner_session(
        client, world.advisor.user, new_device=True, step=1
    )  # same user, another browser
    r = await client.get(
        f"/api/v1/partner/shares/{shared['share_id']}/key", headers=h, params={"key_id": world.advisor.key_id}
    )
    assert (r.status_code, r.json()["code"]) == (403, "KEY_NOT_AUTHORISED")


async def test_report_events(client: Client, customer_client: Client, world: World) -> None:
    consent = await ask(client, world)
    assert (await approve(customer_client, world, consent["id"], ReferenceCustomer())).status_code == 200
    [shared] = (await client.get("/api/v1/partner/documents/shared", headers=world.advisor.h)).json()["data"]
    url = f"/api/v1/partner/shares/{shared['share_id']}/events"
    assert (await client.post(url, headers=world.advisor.h, json={"event": "VIEWED"})).status_code == 204
    r = await client.post(url, headers=world.advisor.h, json={"event": "DOWNLOADED"})
    assert r.status_code == 403  # VIEW only


# ================================================================ expiry, lifecycle, re-wrap


async def _age(clean_db: PgCluster, *, start: timedelta, end: timedelta) -> None:
    conn = await asyncpg.connect(clean_db.dsn(clean_db.admin_user))
    try:
        await conn.execute(
            "UPDATE partner_permissions SET start_at = now() - $1::interval, expires_at = now() - $2::interval",
            start,
            end,
        )
    finally:
        await conn.close()


async def test_expired_grant_releases_nothing_even_before_the_sweep(
    client: Client, customer_client: Client, world: World, clean_db: PgCluster, pipeline: Any
) -> None:
    consent = await ask(client, world)
    assert (await approve(customer_client, world, consent["id"], ReferenceCustomer())).status_code == 200
    [shared] = (await client.get("/api/v1/partner/documents/shared", headers=world.advisor.h)).json()["data"]
    await _age(clean_db, start=timedelta(days=8), end=timedelta(minutes=1))
    meta, key = await fetch(client, world.advisor, shared["share_id"])
    assert (meta.status_code, meta.json()["code"]) == (403, "PERMISSION_EXPIRED")
    assert key.status_code == 403

    async with pipeline.db.transaction(RlsContext(Surface.PARTNER, None)) as s:
        counts = await pipeline.grants.sweep(s)
    assert counts["expired"] == 1
    async with pipeline.db.transaction(RlsContext(Surface.PARTNER, None)) as s:
        assert (await pipeline.grants.sweep(s))["expired"] == 0  # once only
    [grant] = (await client.get("/api/v1/partner/permissions/mine", headers=world.advisor.h)).json()["data"]
    assert grant["status"] == "EXPIRED"


async def test_sweep_warns_once_per_window(
    client: Client, customer_client: Client, world: World, clean_db: PgCluster, pipeline: Any
) -> None:
    consent = await ask(client, world)
    assert (await approve(customer_client, world, consent["id"], ReferenceCustomer())).status_code == 200
    await _age(clean_db, start=timedelta(days=1), end=-timedelta(hours=20))  # expires in 20 h
    async with pipeline.db.transaction(RlsContext(Surface.PARTNER, None)) as s:
        assert (await pipeline.grants.sweep(s))["warned"] == 2  # 72 h and 24 h
    async with pipeline.db.transaction(RlsContext(Surface.PARTNER, None)) as s:
        assert (await pipeline.grants.sweep(s))["warned"] == 0


async def test_unanswered_consent_expires(
    client: Client, world: World, clean_db: PgCluster, pipeline: Any
) -> None:
    consent = await ask(client, world)
    conn = await asyncpg.connect(clean_db.dsn(clean_db.admin_user))
    try:
        await conn.execute("UPDATE partner_consent_requests SET expires_at = now() - interval '1 minute'")
    finally:
        await conn.close()
    async with pipeline.db.transaction(RlsContext(Surface.PARTNER, None)) as s:
        assert (await pipeline.grants.sweep(s))["consents_expired"] == 1
    r = await client.get(f"/api/v1/partner/permissions/requests/{consent['id']}", headers=world.advisor.h)
    assert r.json()["status"] == "EXPIRED"


async def test_ending_the_link_revokes_everything(
    client: Client, customer_client: Client, world: World, pipeline: Any, services: Services
) -> None:
    consent = await ask(client, world)
    assert (await approve(customer_client, world, consent["id"], ReferenceCustomer())).status_code == 200
    await ask(client, world, key="cons-0002")  # still unanswered
    r = await customer_client.post(f"/api/v1/app/partner-links/{world.link}/end", headers=world.customer)
    assert r.status_code == 200, r.text
    await pipeline.drain()
    async with services.db.transaction(RlsContext(Surface.PARTNER, world.org)) as s:
        rows = (await s.execute(text("SELECT status, revoked_reason FROM partner_permissions"))).all()
        consents = (
            await s.execute(text("SELECT id, status FROM partner_consent_requests ORDER BY created_at"))
        ).all()
    assert [tuple(r) for r in rows] == [("REVOKED", "LINK_ENDED")]
    assert [c[1] for c in consents] == ["APPROVED", "CANCELLED"]


async def test_new_device_gets_existing_shares_via_rewrap(
    client: Client, customer_client: Client, world: World, pipeline: Any
) -> None:
    ref = ReferenceCustomer()
    consent = await ask(client, world)
    assert (await approve(customer_client, world, consent["id"], ref)).status_code == 200
    [shared] = (await client.get("/api/v1/partner/documents/shared", headers=world.advisor.h)).json()["data"]

    laptop = await partner_with_key(client, world.advisor.user, endorse_with=world.advisor)
    _, key = await fetch(client, laptop, shared["share_id"])
    assert (key.status_code, key.json()["code"]) == (403, "KEY_NOT_AUTHORISED")  # pending delivery
    await pipeline.drain()
    [req] = (await customer_client.get("/api/v1/app/partner-rewrap-requests", headers=world.customer)).json()[
        "data"
    ]
    assert req["status"] == "PENDING"  # cross-signed: the client can deliver without asking again
    assert req["new_key"]["key_id"] == laptop.key_id
    assert req["chain"]["endorsed_by_key_id"] == world.advisor.key_id

    bad = {**ref.rewrap(req), "hpke_info": b64(b"{}")}
    r = await customer_client.post(
        f"/api/v1/app/partner-rewrap-requests/{req['id']}/complete", headers=world.customer, json=bad
    )
    assert r.status_code == 422
    r = await customer_client.post(
        f"/api/v1/app/partner-rewrap-requests/{req['id']}/complete",
        headers=world.customer,
        json=ref.rewrap(req),
    )
    assert r.status_code == 204, r.text
    meta, key = await fetch(client, laptop, shared["share_id"])
    assert key.status_code == 200, key.text
    assert open_share(laptop.device, meta.json(), key.json()) == CANARY
    assert (await customer_client.get("/api/v1/app/partner-rewrap-requests", headers=world.customer)).json()[
        "data"
    ] == []


async def test_grant_register_for_managers(
    client: Client, customer_client: Client, world: World, services: Services
) -> None:
    consent = await ask(client, world)
    assert (await approve(customer_client, world, consent["id"], ReferenceCustomer())).status_code == 200
    auditor = await create_user(services, world.org, email="aud@rao.in", roles=(("AUDITOR", "ORG", None),))
    h = bearer(await login(client, auditor))
    data = (await client.get("/api/v1/partner/permissions", headers=h)).json()["data"]
    assert [(g["recipient_name"], g["status"]) for g in data] == [("Adv", "ACTIVE")]
    one = await client.get(f"/api/v1/partner/permissions/{data[0]['id']}", headers=h)
    assert one.status_code == 200
    assert (await client.get("/api/v1/partner/permissions", headers=h, params={"status": "REVOKED"})).json()[
        "data"
    ] == []
    assert (
        await client.get("/api/v1/partner/permissions/mine", headers=h)
    ).status_code == 403  # no grant.use
