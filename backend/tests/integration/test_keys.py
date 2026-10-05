"""Device keys: registration, proof of possession, cross-signing, attestation (T-065, T-067)."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from sqlalchemy import text

from app.bootstrap import Services
from app.core.config import Surface
from app.core.db import RlsContext
from tests.support.auth import bearer, login
from tests.support.device_keys import FakeDevice
from tests.support.factories import SeedUser, create_org, create_user

pytestmark = pytest.mark.usefixtures("clean_db")
Client = Any


@pytest.fixture
async def org(services: Services) -> uuid.UUID:
    return await create_org(services)


@pytest.fixture
async def advisor(services: Services, org: uuid.UUID) -> SeedUser:
    return await create_user(services, org, email="adv@firm.in")


async def _session(
    client: Client, user: SeedUser, *, step: int = 0, new_device: bool = False
) -> dict[str, Any]:
    """Log in (optionally as a brand-new browser) and return headers plus identity from /me."""
    if new_device:
        client.cookies.clear()
    h = bearer(await login(client, user, step=step))
    me = (await client.get("/api/v1/partner/me", headers=h)).json()
    return {"h": h, "user_id": me["id"], "device_id": me["session"]["device_id"]}


async def _register(
    client: Client, sess: dict[str, Any], device: FakeDevice, endorsement: dict[str, Any]
) -> Any:
    challenge = (await client.post("/api/v1/partner/keys/challenge", headers=sess["h"])).json()
    body = device.registration(
        challenge=challenge, user_id=sess["user_id"], device_id=sess["device_id"], endorsement=endorsement
    )
    return await client.post("/api/v1/partner/keys", headers=sess["h"], json=body)


@pytest.mark.parametrize("suite", ["TJ-SHARE-v1", "TJ-SHARE-v1-P256"])
async def test_first_device_registration(client: Client, advisor: SeedUser, email: Any, suite: str) -> None:
    sess = await _session(client, advisor)
    device = FakeDevice(suite)
    r = await _register(client, sess, device, {"type": "FIRST_DEVICE"})
    assert r.status_code == 201, r.text
    key = r.json()
    assert key["status"] == "ACTIVE"
    assert key["current_device"] is True
    assert key["fingerprint"] == device.fingerprint
    assert len(key["fingerprint"].split(" ")) == 8
    assert email.last_to("adv@firm.in").template == "device_key_registered"
    listed = (await client.get("/api/v1/partner/keys", headers=sess["h"])).json()["data"]
    assert [k["id"] for k in listed] == [key["id"]]


async def test_forged_proof_of_possession_is_rejected(client: Client, advisor: SeedUser) -> None:
    sess = await _session(client, advisor)
    device, impostor = FakeDevice(), FakeDevice()
    challenge = (await client.post("/api/v1/partner/keys/challenge", headers=sess["h"])).json()
    body = device.registration(
        challenge=challenge,
        user_id=sess["user_id"],
        device_id=sess["device_id"],
        endorsement={"type": "FIRST_DEVICE"},
    )
    body["sig_public_key"] = impostor.sig_public_key  # claims a key it cannot sign with
    r = await client.post("/api/v1/partner/keys", headers=sess["h"], json=body)
    assert r.status_code == 422
    assert r.json()["errors"][0]["field"] == "pop_signature"


async def test_challenge_is_single_use(client: Client, advisor: SeedUser) -> None:
    sess = await _session(client, advisor)
    device = FakeDevice()
    challenge = (await client.post("/api/v1/partner/keys/challenge", headers=sess["h"])).json()
    body = device.registration(
        challenge=challenge,
        user_id=sess["user_id"],
        device_id=sess["device_id"],
        endorsement={"type": "FIRST_DEVICE"},
    )
    assert (await client.post("/api/v1/partner/keys", headers=sess["h"], json=body)).status_code == 201
    revoked = await client.post(
        f"/api/v1/partner/keys/{(await client.get('/api/v1/partner/keys', headers=sess['h'])).json()['data'][0]['id']}/revoke",
        headers=sess["h"],
        json={},
    )
    assert revoked.status_code == 200
    replay = await client.post("/api/v1/partner/keys", headers=sess["h"], json=body)
    assert replay.json()["errors"][0]["field"] == "challenge"


@pytest.mark.parametrize(
    "payload_patch",
    [
        {"private_key": "abc"},
        {"privKey": "abc"},
        {"secret": "abc"},
        {"endorsement": {"type": "FIRST_DEVICE", "d": "abc"}},
        {"enc_public_key": "-----BEGIN PRIVATE KEY-----"},
        {"endorsement": {"type": "FIRST_DEVICE", "signature": "-----BEGIN OPENSSH PRIVATE KEY-----"}},
    ],
    ids=["private_key", "privKey", "secret", "jwk-d", "pem", "openssh"],
)
async def test_private_key_material_is_refused(
    client: Client, advisor: SeedUser, payload_patch: dict[str, Any]
) -> None:
    sess = await _session(client, advisor)
    challenge = (await client.post("/api/v1/partner/keys/challenge", headers=sess["h"])).json()
    body = FakeDevice().registration(
        challenge=challenge,
        user_id=sess["user_id"],
        device_id=sess["device_id"],
        endorsement={"type": "FIRST_DEVICE"},
    )
    r = await client.post("/api/v1/partner/keys", headers=sess["h"], json={**body, **payload_patch})
    assert r.status_code == 422, r.text
    count = await _key_count(client, sess)
    assert count == 0


async def _key_count(client: Client, sess: dict[str, Any]) -> int:
    return len((await client.get("/api/v1/partner/keys", headers=sess["h"])).json()["data"])


async def test_second_device_needs_endorsement(client: Client, advisor: SeedUser) -> None:
    first = await _session(client, advisor)
    phone = FakeDevice()
    assert (await _register(client, first, phone, {"type": "FIRST_DEVICE"})).status_code == 201

    laptop_sess = await _session(client, advisor, step=1, new_device=True)
    assert laptop_sess["device_id"] != first["device_id"]
    laptop = FakeDevice("TJ-SHARE-v1-P256")
    refused = await _register(client, laptop_sess, laptop, {"type": "FIRST_DEVICE"})
    assert refused.status_code == 422  # FIRST_DEVICE only while no key is active

    # Pairing: the laptop publishes its public keys, the phone looks them up by code and signs.
    pairing = (
        await client.post(
            "/api/v1/partner/keys/pairings",
            headers=laptop_sess["h"],
            json={
                "suite": laptop.suite,
                "enc_public_key": laptop.enc_public_key,
                "sig_public_key": laptop.sig_public_key,
            },
        )
    ).json()
    assert pairing["fingerprint"] == laptop.fingerprint
    found = await client.get(
        "/api/v1/partner/keys/pairings/lookup", headers=first["h"], params={"code": pairing["code"].lower()}
    )
    assert found.status_code == 200
    assert found.json()["fingerprint"] == laptop.fingerprint
    phone_key = (await client.get("/api/v1/partner/keys", headers=first["h"])).json()["data"][0]["id"]
    signature = phone.endorse(laptop, user_id=first["user_id"])
    bad = await client.post(
        f"/api/v1/partner/keys/pairings/{pairing['pairing_id']}/endorse",
        headers=first["h"],
        json={"by_key_id": phone_key, "signature": FakeDevice().endorse(laptop, user_id=first["user_id"])},
    )
    assert bad.status_code == 422
    ok = await client.post(
        f"/api/v1/partner/keys/pairings/{pairing['pairing_id']}/endorse",
        headers=first["h"],
        json={"by_key_id": phone_key, "signature": signature},
    )
    assert ok.status_code == 204, ok.text
    status = (
        await client.get(f"/api/v1/partner/keys/pairings/{pairing['pairing_id']}", headers=laptop_sess["h"])
    ).json()
    assert status["status"] == "ENDORSED"

    registered = await _register(
        client,
        laptop_sess,
        laptop,
        {"type": "CROSS_SIGN", "by_key_id": status["by_key_id"], "signature": status["signature"]},
    )
    assert registered.status_code == 201, registered.text
    assert registered.json()["status"] == "ACTIVE"
    assert registered.json()["endorsed_by_key_id"] == phone_key


async def test_revoked_key_cannot_endorse(client: Client, advisor: SeedUser) -> None:
    first = await _session(client, advisor)
    phone = FakeDevice()
    phone_key = (await _register(client, first, phone, {"type": "FIRST_DEVICE"})).json()["id"]
    assert (
        await client.post(
            f"/api/v1/partner/keys/{phone_key}/revoke", headers=first["h"], json={"reason": "DEVICE_LOST"}
        )
    ).json()["status"] == "REVOKED"
    laptop_sess = await _session(client, advisor, step=1, new_device=True)
    laptop = FakeDevice()
    r = await _register(
        client,
        laptop_sess,
        laptop,
        {
            "type": "CROSS_SIGN",
            "by_key_id": phone_key,
            "signature": phone.endorse(laptop, user_id=first["user_id"]),
        },
    )
    assert r.status_code == 422
    assert r.json()["errors"][0]["field"] == "endorsement.by_key_id"


async def test_admin_attestation_flow(
    client: Client, services: Services, org: uuid.UUID, advisor: SeedUser
) -> None:
    owner = await create_user(services, org, email="own@firm.in", roles=(("PARTNER_OWNER", "ORG", None),))
    first = await _session(client, advisor)
    await _register(client, first, FakeDevice(), {"type": "FIRST_DEVICE"})
    laptop_sess = await _session(client, advisor, step=1, new_device=True)
    pending = (await _register(client, laptop_sess, FakeDevice(), {"type": "ADMIN_ATTESTATION"})).json()
    assert pending["status"] == "PENDING_ATTESTATION"

    self_attest = await client.post(
        f"/api/v1/partner/team/{first['user_id']}/keys/{pending['id']}/attest", headers=first["h"]
    )
    assert self_attest.json()["code"] == "AUTHZ_FORBIDDEN"  # advisors lack key.attest
    owner_sess = await _session(client, owner, new_device=True)
    team_keys = (
        await client.get(f"/api/v1/partner/team/{first['user_id']}/keys", headers=owner_sess["h"])
    ).json()["data"]
    assert {k["status"] for k in team_keys} == {"ACTIVE", "PENDING_ATTESTATION"}
    attested = await client.post(
        f"/api/v1/partner/team/{first['user_id']}/keys/{pending['id']}/attest", headers=owner_sess["h"]
    )
    assert attested.status_code == 200
    assert attested.json()["status"] == "ACTIVE"
    again = await client.post(
        f"/api/v1/partner/team/{first['user_id']}/keys/{pending['id']}/attest", headers=owner_sess["h"]
    )
    assert again.json()["code"] == "CONFLICT_STATE"


async def test_keys_are_never_deleted_and_registration_needs_step_up(
    client: Client, services: Services, org: uuid.UUID, advisor: SeedUser
) -> None:
    sess = await _session(client, advisor)
    async with services.db.transaction(RlsContext(Surface.PARTNER, org)) as s:
        await s.execute(text("UPDATE partner_sessions SET step_up_at = now() - interval '1 hour'"))
    r = await _register(client, sess, FakeDevice(), {"type": "FIRST_DEVICE"})
    assert r.json()["code"] == "AUTH_STEP_UP_REQUIRED"
    from sqlalchemy.exc import DBAPIError  # noqa: PLC0415

    with pytest.raises(DBAPIError, match="permission denied"):
        async with services.db.transaction(RlsContext(Surface.PARTNER, org)) as s:
            await s.execute(text("DELETE FROM partner_user_keys"))
