"""Shared setup for the M4 sharing and request tests: a linked family, an advisor with a device
key, and the family-side reference client driving consent decisions (T-099)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import text

from app.bootstrap import Services
from app.core.config import Surface
from app.core.db import RlsContext
from app.core.ids import Prefix, encode_id
from app.core.storage import BucketClass
from tests.support.auth import CustomerIdP, bearer, login
from tests.support.device_keys import FakeDevice
from tests.support.factories import SeedUser, create_link, create_org, create_user
from tests.support.zk_client import ReferenceCustomer, SharePlan, b64

Client = Any
CANARY = b"%PDF-1.7 CANARY-4b1d-the-family-secret-sale-deed"


@dataclass
class Partner:
    user: SeedUser
    h: dict[str, str]
    user_id: str
    device_id: str
    device: FakeDevice
    key_id: str


@dataclass
class World:
    org: uuid.UUID
    link: str
    family_id: uuid.UUID
    advisor: Partner
    customer: dict[str, str]


async def partner_session(
    client: Client, user: SeedUser, *, new_device: bool = False, step: int = 0
) -> tuple[dict[str, str], dict[str, Any]]:
    if new_device:
        client.cookies.clear()
    h = bearer(await login(client, user, step=step))  # each TOTP code is accepted once
    me = (await client.get("/api/v1/partner/me", headers=h)).json()
    return h, me


async def partner_with_key(
    client: Client, user: SeedUser, *, endorse_with: Partner | None = None, suite: str = "TJ-SHARE-v1"
) -> Partner:
    again = endorse_with is not None
    h, me = await partner_session(client, user, new_device=again, step=1 if again else 0)
    device = FakeDevice(suite)
    endorsement: dict[str, Any] = {"type": "FIRST_DEVICE"}
    if endorse_with is not None:
        endorsement = {
            "type": "CROSS_SIGN",
            "by_key_id": endorse_with.key_id,
            "signature": endorse_with.device.endorse(device, user_id=me["id"]),
        }
    challenge = (await client.post("/api/v1/partner/keys/challenge", headers=h)).json()
    body = device.registration(
        challenge=challenge, user_id=me["id"], device_id=me["session"]["device_id"], endorsement=endorsement
    )
    r = await client.post("/api/v1/partner/keys", headers=h, json=body)
    assert r.status_code == 201, r.text
    return Partner(user, h, me["id"], me["session"]["device_id"], device, r.json()["id"])


async def make_world(client: Client, services: Services, customer_idp: CustomerIdP) -> World:
    org = await create_org(services, name="Rao & Co")
    user = await create_user(services, org, email="adv@rao.in", roles=(("ADVISOR", "ASSIGNED", None),))
    link_id = await create_link(services, org, assign_user=user.id)
    async with services.db.transaction(RlsContext(Surface.PARTNER, org)) as s:
        family_id = (
            await s.execute(
                text("SELECT family_id FROM partner_family_links WHERE id = :id"), {"id": link_id}
            )
        ).scalar_one()
    advisor = await partner_with_key(client, user)
    return World(
        org, encode_id(Prefix.FAMILY_LINK, link_id), family_id, advisor, customer_idp.headers(family_id)
    )


def consent_body(w: World, **over: Any) -> dict[str, Any]:
    return {
        "family_id": w.link,
        "items": [{"scope_level": "CATEGORY", "category_code": "PROPERTY", "permission_types": ["VIEW"]}],
        "purpose_code": "READINESS_REVIEW",
        "purpose_detail": "Annual continuity review",
        "duration_type": "7D",
        "recipients": [w.advisor.user_id],
        **over,
    }


async def ask(client: Client, w: World, key: str = "cons-0001", **over: Any) -> dict[str, Any]:
    r = await client.post(
        "/api/v1/partner/permissions/request",
        headers={**w.advisor.h, "Idempotency-Key": key},
        json=consent_body(w, **over),
    )
    assert r.status_code == 201, r.text
    return dict(r.json())


async def approve(
    customer_client: Client,
    w: World,
    consent_id: str,
    ref: ReferenceCustomer,
    *,
    plaintext: bytes = CANARY,
    inline: bool = True,
    store: Any = None,
    tamper: Any = None,
    **body_over: Any,
) -> Any:
    consent = (
        await customer_client.get(f"/api/v1/app/partner-consent-requests/{consent_id}", headers=w.customer)
    ).json()
    items = [i["id"] for i in consent["items"]]
    prep = await customer_client.post(
        "/api/v1/app/partner-shares/prepare",
        headers=w.customer,
        json={
            "consent_request_id": consent_id,
            "objects": [
                {
                    "object_kind": "DOCUMENT",
                    "object_ref": "vault:doc:sale-deed",
                    "media_type": "application/pdf",
                    "ciphertext_length": len(plaintext) + 16,
                    "inline": inline,
                }
            ],
        },
    )
    assert prep.status_code == 201, prep.text
    prepared = prep.json()
    share, wrapped = ref.seal_share(
        consent, prepared["shares"][0], SharePlan("vault:doc:sale-deed", plaintext, items[:1], inline=inline),
        prepared["schema_version"],
    )  # fmt: skip
    blob = share.pop("_blob", None)
    if blob is not None and store is not None:
        key = prepared["shares"][0]["upload_fields"]["key"]
        store.put(BucketClass.SHARES, key, blob)
    body = {
        "decision": "APPROVE",
        "items": [{"item_id": i, "decision": "APPROVED"} for i in items],
        "shares": [share],
        "wrapped_keys": wrapped,
        "approval_sig": b64(b"\x01" * 64),
        "issuer_customer_key_id": ref.key_id,
        **body_over,
    }
    if tamper:
        tamper(body)
    return await customer_client.post(
        f"/api/v1/app/partner-consent-requests/{consent_id}/decision", headers=w.customer, json=body
    )


async def fetch(client: Client, p: Partner, share_id: str) -> tuple[Any, Any]:
    meta = await client.get(f"/api/v1/partner/shares/{share_id}", headers=p.h)
    key = await client.get(f"/api/v1/partner/shares/{share_id}/key", headers=p.h, params={"key_id": p.key_id})
    return meta, key


async def approve_each_item(
    customer_client: Client, w: World, consent_id: str, ref: ReferenceCustomer
) -> tuple[Any, list[str]]:
    """Approve every item, releasing one inline share per item. Returns the response and share IDs."""
    consent = (
        await customer_client.get(f"/api/v1/app/partner-consent-requests/{consent_id}", headers=w.customer)
    ).json()
    items = [i["id"] for i in consent["items"]]
    plaintexts = [CANARY + f"-{n}".encode() for n in range(len(items))]
    prep = await customer_client.post(
        "/api/v1/app/partner-shares/prepare",
        headers=w.customer,
        json={
            "consent_request_id": consent_id,
            "objects": [
                {
                    "object_kind": "DOCUMENT",
                    "object_ref": f"vault:doc:{n}",
                    "media_type": "application/pdf",
                    "ciphertext_length": len(p) + 16,
                    "inline": True,
                }
                for n, p in enumerate(plaintexts)
            ],
        },
    )
    assert prep.status_code == 201, prep.text
    prepared = prep.json()
    shares, wrapped = [], []
    for n, item_id in enumerate(items):
        share, keys = ref.seal_share(
            consent,
            prepared["shares"][n],
            SharePlan(f"vault:doc:{n}", plaintexts[n], [item_id]),
            prepared["schema_version"],
        )
        shares.append(share)
        wrapped += keys
    r = await customer_client.post(
        f"/api/v1/app/partner-consent-requests/{consent_id}/decision",
        headers=w.customer,
        json={
            "decision": "APPROVE",
            "items": [{"item_id": i, "decision": "APPROVED"} for i in items],
            "shares": shares,
            "wrapped_keys": wrapped,
        },
    )
    return r, [s["share_id"] for s in shares]
