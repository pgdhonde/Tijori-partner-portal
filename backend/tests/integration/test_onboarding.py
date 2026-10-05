"""M2 onboarding end to end against real PostgreSQL (T-050–T-056)."""

from __future__ import annotations

import hashlib
import uuid
from typing import Any

import pyotp
import pytest
from sqlalchemy import text

from app.bootstrap import Services
from app.core.config import Surface
from app.core.db import RlsContext
from app.core.storage import BucketClass
from tests.support.auth import AdminIdP, bearer, login
from tests.support.factories import SeedUser, create_org, create_user

pytestmark = pytest.mark.usefixtures("clean_db")
Client = Any

PAN = "ABCPE1234F"
APPLICATION = {
    "organisation_name": "Rao & Associates",
    "partner_type": "CHARTERED_ACCOUNTANT",
    "owner_name": "Meera Rao",
    "email": "meera@rao.in",
    "phone": "+919876543210",
    "website": "https://rao.in",
    "turnstile_token": "ok",
    "privacy_notice_accepted": True,
}
SECTIONS = {
    "organisation": {
        "legal_name": "Rao & Associates LLP",
        "display_name": "Rao & Associates",
        "pan": PAN,
        "registered_address": {
            "line1": "12 MG Road",
            "city": "Pune",
            "state": "Maharashtra",
            "pincode": "411001",
        },
    },
    "contacts": {
        "primary_contact": {"name": "Meera Rao", "email": "meera@rao.in", "phone": "+919876543210"},
        "phone": "+912012345678",
        "email": "office@rao.in",
    },
    "professional": {
        "professional_registrations": [{"body": "ICAI", "number": "123456"}],
        "years_experience": 12,
        "languages": ["English", "Marathi"],
    },
    "locations": {"office_locations": [{"city": "Pune", "state": "Maharashtra", "pincode": "411001"}]},
    "commercial": {"client_base_desc": "Families with inherited property.", "expected_families": "11-50"},
}


def _gstin(pan: str = PAN) -> str:
    from app.modules.onboarding.validators import gstin_check_char  # noqa: PLC0415

    body = f"27{pan}1Z"
    return body + gstin_check_char(body)


async def _audit_types(services: Services, org_id: uuid.UUID) -> list[str]:
    async with services.db.transaction(RlsContext(Surface.PARTNER, org_id)) as s:
        return list(
            (
                await s.execute(text("SELECT event_type FROM partner_audit_events ORDER BY occurred_at"))
            ).scalars()
        )


async def _apply_and_activate_owner(client: Client, services: Services, email: Any) -> tuple[str, SeedUser]:
    """Public application -> invitation accepted -> TOTP enrolled. Returns an access token."""
    response = await client.post("/api/v1/public/partner-applications", json=APPLICATION)
    assert response.status_code == 202, response.text
    link = email.last_to(APPLICATION["email"]).params["link"]
    token = link.split("#token=", 1)[1]
    accepted = await client.post(
        "/api/v1/partner/auth/invitations/accept",
        json={"token": token, "password": "a long and unusual passphrase 7"},
    )
    assert accepted.status_code == 204, accepted.text
    first = await client.post(
        "/api/v1/partner/auth/login",
        json={"email": APPLICATION["email"], "password": "a long and unusual passphrase 7"},
    )
    access = first.json()["access_token"]
    assert first.json()["mfa_enrolment_required"] is True
    enrol = (await client.post("/api/v1/partner/auth/mfa/totp/enroll", headers=bearer(access))).json()
    confirm = await client.post(
        "/api/v1/partner/auth/mfa/totp/confirm",
        headers=bearer(access),
        json={"factor_id": enrol["factor_id"], "code": pyotp.TOTP(enrol["secret"]).now()},
    )
    assert confirm.status_code == 200, confirm.text
    me = (await client.get("/api/v1/partner/me", headers=bearer(access))).json()
    assert me["organisation"]["status"] == "DRAFT"
    assert me["roles"] == [{"code": "PARTNER_OWNER", "scope_type": "ORG"}]
    from app.core.ids import Prefix, decode_id  # noqa: PLC0415

    user_id = decode_id(Prefix.USER, me["id"])
    org_id = decode_id(Prefix.ORGANISATION, me["organisation"]["id"])
    assert user_id
    assert org_id
    return access, SeedUser(
        user_id, org_id, APPLICATION["email"], "a long and unusual passphrase 7", enrol["secret"]
    )


# ======================================================================== application (T-050)


async def test_application_is_uniform_and_does_not_enumerate(
    client: Client, services: Services, email: Any
) -> None:
    org = await create_org(services)
    await create_user(services, org, email="taken@firm.in")
    new = await client.post("/api/v1/public/partner-applications", json=APPLICATION)
    dup = await client.post(
        "/api/v1/public/partner-applications", json={**APPLICATION, "email": "taken@firm.in"}
    )
    assert new.status_code == dup.status_code == 202
    assert new.json() == dup.json()
    assert email.last_to("taken@firm.in").template == "partner_application_account_exists"
    assert email.last_to(APPLICATION["email"]).template == "partner_application_invitation"
    async with services.db.transaction(RlsContext(Surface.PARTNER, None)) as s:
        users = (await s.execute(text("SELECT org_id FROM auth_find_login('taken@firm.in')"))).scalars().all()
    assert users == [org]  # no second account was created


async def test_duplicate_application_creates_one_org(client: Client, services: Services, email: Any) -> None:
    for _ in range(2):
        assert (await client.post("/api/v1/public/partner-applications", json=APPLICATION)).status_code == 202
    templates = [m.template for m in email.sent if m.to == APPLICATION["email"]]
    assert templates == ["partner_application_invitation", "partner_application_account_exists"]


async def test_application_bot_check_and_validation(client: Client) -> None:
    bot = await client.post(
        "/api/v1/public/partner-applications", json={**APPLICATION, "turnstile_token": "bot"}
    )
    assert bot.status_code == 422
    assert bot.json()["errors"][0]["field"] == "turnstile_token"
    for field, value in (
        ("partner_type", "MAGICIAN"),
        ("website", "http://insecure.example"),
        ("phone", "98765"),
    ):
        bad = await client.post("/api/v1/public/partner-applications", json={**APPLICATION, field: value})
        assert bad.status_code == 422, field
        assert bad.json()["errors"][0]["field"] == field
    missing_consent = {k: v for k, v in APPLICATION.items() if k != "privacy_notice_accepted"}
    assert (await client.post("/api/v1/public/partner-applications", json=missing_consent)).status_code == 422


# ======================================================================== full journey (T-051-T-056)


async def test_org_onboards_from_application_to_active(
    client: Client, admin_client: Client, services: Services, email: Any, pipeline: Any, admin_idp: AdminIdP
) -> None:
    access, owner = await _apply_and_activate_owner(client, services, email)
    h = bearer(access)

    initial = (await client.get("/api/v1/partner/onboarding", headers=h)).json()
    assert initial["can_submit"] is False
    assert initial["section_status"]["professional"]["required"] is True  # CA must show registration

    early = await client.post("/api/v1/partner/onboarding/submit", headers=h)
    assert early.status_code == 422
    assert "sections.organisation.pan" in {e["field"] for e in early.json()["errors"]}

    for section, payload in SECTIONS.items():
        r = await client.patch(f"/api/v1/partner/onboarding/sections/{section}", headers=h, json=payload)
        assert r.status_code == 200, (section, r.text)
    body = r.json()
    assert all(v["status"] == "COMPLETE" for v in body["section_status"].values())
    assert body["sections"]["organisation"]["pan"] == "******234F"  # masked, never echoed in full

    await pipeline.drain()  # KYC worker: PAN verified, professional registration to manual review
    verifications = {
        v["type"]: v
        for v in (await client.get("/api/v1/partner/onboarding", headers=h)).json()["verifications"]
    }
    assert verifications["PAN"]["status"] == "VERIFIED"
    assert verifications["PROFESSIONAL_REGISTRATION"]["status"] == "IN_REVIEW"

    # Evidence for the registration certificate (presigned upload, scanned, then linked).
    pdf = b"%PDF-1.7\nICAI certificate\n%%EOF"
    upload = await client.post(
        "/api/v1/partner/onboarding/evidence/uploads",
        headers=h,
        json={
            "verification_type": "PROFESSIONAL_REGISTRATION",
            "content_type": "application/pdf",
            "size_bytes": len(pdf),
        },
    )
    assert upload.status_code == 201, upload.text
    file_id = upload.json()["file_id"]
    services.store.put(BucketClass.UPLOADS_QUARANTINE, upload.json()["fields"]["key"], pdf)  # type: ignore[attr-defined]
    assert (
        await client.post(f"/api/v1/partner/onboarding/evidence/{file_id}/complete", headers=h)
    ).status_code == 200
    await pipeline.drain()
    evidence = (await client.get("/api/v1/partner/onboarding", headers=h)).json()["verifications"]
    assert (
        next(v for v in evidence if v["type"] == "PROFESSIONAL_REGISTRATION")["evidence"][0]["status"]
        == "CLEAN"
    )

    agreements = (await client.get("/api/v1/partner/agreements", headers=h)).json()["data"]
    assert {a["kind"] for a in agreements} == {"PARTNER_AGREEMENT", "DPA"}
    for a in agreements:
        assert hashlib.sha256(a["document"].encode()).hexdigest() == a["document_sha256"]
        stale = await client.post(
            f"/api/v1/partner/agreements/{a['template_id']}/accept",
            headers=h,
            json={"document_sha256": "0" * 64},
        )
        assert stale.status_code == 422
        ok = await client.post(
            f"/api/v1/partner/agreements/{a['template_id']}/accept",
            headers=h,
            json={"document_sha256": a["document_sha256"]},
        )
        assert ok.status_code == 204, ok.text

    submitted = await client.post("/api/v1/partner/onboarding/submit", headers=h)
    assert submitted.status_code == 200, submitted.text
    assert submitted.json()["status"] == "SUBMITTED"
    locked = await client.patch(
        "/api/v1/partner/onboarding/sections/commercial", headers=h, json={"referral_interest": True}
    )
    assert locked.status_code == 409  # nothing changes while Tijori reviews

    org_ext = (await client.get("/api/v1/partner/me", headers=h)).json()["organisation"]["id"]
    reviewer = admin_idp.headers("PARTNER_REVIEWER")
    base = f"/api/v1/admin/partners/organisations/{org_ext}"
    assert (await admin_client.post(f"{base}/review/start", headers=reviewer)).json()[
        "status"
    ] == "UNDER_REVIEW"

    blocked = await admin_client.post(f"{base}/approve", headers=reviewer, json={})
    assert blocked.status_code == 422
    assert {e["field"] for e in blocked.json()["errors"]} == {"verifications.PROFESSIONAL_REGISTRATION"}

    detail = (await admin_client.get(base, headers=reviewer)).json()
    reg = next(v for v in detail["onboarding"]["verifications"] if v["type"] == "PROFESSIONAL_REGISTRATION")
    dl = await admin_client.get(f"{base}/evidence/{reg['evidence'][0]['id']}/download", headers=reviewer)
    assert dl.status_code == 200
    assert dl.json()["expires_in"] == 60
    decided = await admin_client.patch(
        f"/api/v1/admin/partners/verifications/{reg['id']}",
        headers=reviewer,
        json={"status": "VERIFIED", "notes": "ICAI register checked"},
    )
    assert decided.status_code == 200, decided.text

    assert (await admin_client.post(f"{base}/approve", headers=reviewer, json={})).json()[
        "status"
    ] == "APPROVED"
    untrained = await admin_client.post(f"{base}/activate", headers=reviewer)
    assert untrained.json()["code"] == "CERTIFICATION_REQUIRED"
    assert (await admin_client.post(f"{base}/training-attestation", headers=reviewer)).status_code == 204
    assert (await admin_client.post(f"{base}/activate", headers=reviewer)).json()["status"] == "ACTIVE"

    me = (await client.get("/api/v1/partner/me", headers=h)).json()
    assert me["organisation"]["status"] == "ACTIVE"
    assert "family.invite" in me["capabilities"]
    assert email.last_to(APPLICATION["email"]).template == "organisation_activated"
    audit = await _audit_types(services, owner.org_id)
    assert audit.count("org.status_changed") == 4  # submit, review, approve, activate


async def test_request_info_and_resubmit(
    client: Client, admin_client: Client, services: Services, email: Any, admin_idp: AdminIdP
) -> None:
    access, _ = await _apply_and_activate_owner(client, services, email)
    h = bearer(access)
    for section, payload in SECTIONS.items():
        await client.patch(f"/api/v1/partner/onboarding/sections/{section}", headers=h, json=payload)
    for a in (await client.get("/api/v1/partner/agreements", headers=h)).json()["data"]:
        await client.post(
            f"/api/v1/partner/agreements/{a['template_id']}/accept",
            headers=h,
            json={"document_sha256": a["document_sha256"]},
        )
    assert (await client.post("/api/v1/partner/onboarding/submit", headers=h)).status_code == 200
    org_ext = (await client.get("/api/v1/partner/me", headers=h)).json()["organisation"]["id"]
    base = f"/api/v1/admin/partners/organisations/{org_ext}"
    reviewer = admin_idp.headers()
    await admin_client.post(f"{base}/review/start", headers=reviewer)
    asked = await admin_client.post(
        f"{base}/review/request-info",
        headers=reviewer,
        json={"questions": [{"section": "locations", "question": "Do you serve Mumbai?"}]},
    )
    assert asked.json()["status"] == "ADDITIONAL_INFO_REQUIRED"
    view = (await client.get("/api/v1/partner/onboarding", headers=h)).json()
    assert view["review_questions"] == [{"section": "locations", "question": "Do you serve Mumbai?"}]
    edit = await client.patch(
        "/api/v1/partner/onboarding/sections/locations", headers=h, json={"cities_served": ["Pune", "Mumbai"]}
    )
    assert edit.status_code == 200
    assert (await client.post("/api/v1/partner/onboarding/submit", headers=h)).json()["status"] == "SUBMITTED"


async def test_gstin_must_belong_to_pan(client: Client, services: Services, email: Any) -> None:
    access, _ = await _apply_and_activate_owner(client, services, email)
    h = bearer(access)
    mismatch = await client.patch(
        "/api/v1/partner/onboarding/sections/organisation",
        headers=h,
        json={"pan": PAN, "gstin": _gstin("ABCPE9999F")},
    )
    assert mismatch.status_code == 422
    assert mismatch.json()["errors"] == [
        {"field": "gstin", "code": "pan_mismatch", "message": "The GSTIN does not belong to this PAN."}
    ]
    checksum = await client.patch(
        "/api/v1/partner/onboarding/sections/organisation", headers=h, json={"gstin": _gstin()[:-1] + "X"}
    )
    assert checksum.status_code == 422
    assert checksum.json()["errors"][0]["message"] == "Enter a valid 15-character GSTIN."
    ok = await client.patch(
        "/api/v1/partner/onboarding/sections/organisation", headers=h, json={"pan": PAN, "gstin": _gstin()}
    )
    assert ok.status_code == 200, ok.text


async def test_pan_cannot_be_registered_twice(client: Client, services: Services, email: Any) -> None:
    access, _ = await _apply_and_activate_owner(client, services, email)
    other = await create_org(services, status="DRAFT", name="Other")
    owner2 = await create_user(services, other, email="o2@other.in", roles=(("PARTNER_OWNER", "ORG", None),))
    r = await client.patch(
        "/api/v1/partner/onboarding/sections/organisation", headers=bearer(access), json={"pan": PAN}
    )
    assert r.status_code == 200
    token2 = await login(client, owner2)
    dup = await client.patch(
        "/api/v1/partner/onboarding/sections/organisation", headers=bearer(token2), json={"pan": PAN}
    )
    assert dup.status_code == 422
    assert dup.json()["errors"][0]["code"] == "already_registered"


async def test_legal_identity_change_after_approval_needs_step_up_and_reverification(
    client: Client, services: Services, pipeline: Any
) -> None:
    org = await create_org(services, status="ACTIVE")
    owner = await create_user(services, org, email="own@firm.in", roles=(("PARTNER_OWNER", "ORG", None),))
    token = await login(client, owner)
    h = bearer(token)
    org_view = await client.get("/api/v1/partner/organisation", headers=h)
    etag = org_view.headers["ETag"]
    first = await client.patch(
        "/api/v1/partner/organisation", headers={**h, "If-Match": etag}, json={"pan": PAN}
    )
    assert first.status_code == 200, first.text
    await pipeline.drain()
    assert (await _verification(services, org, "PAN")) == "VERIFIED"

    async with services.db.transaction(RlsContext(Surface.PARTNER, org)) as s:
        await s.execute(text("UPDATE partner_sessions SET step_up_at = now() - interval '1 hour'"))
    stale = await client.patch(
        "/api/v1/partner/organisation",
        headers={**h, "If-Match": first.headers["ETag"]},
        json={"pan": "ABCPE5678G"},
    )
    assert stale.json()["code"] == "AUTH_STEP_UP_REQUIRED"
    step = await client.post(
        "/api/v1/partner/auth/step-up", headers=h, json={"method": "TOTP", "code": owner.totp_now(1)}
    )
    assert step.status_code == 200
    changed = await client.patch(
        "/api/v1/partner/organisation",
        headers={**h, "If-Match": first.headers["ETag"]},
        json={"pan": "ABCPE5678G"},
    )
    assert changed.status_code == 200, changed.text
    assert (await _verification(services, org, "PAN")) == "PENDING"  # REQ-ORG-006: re-verify
    # Non-legal fields never need step-up, and a stale ETag is refused.
    conflict = await client.patch(
        "/api/v1/partner/organisation",
        headers={**h, "If-Match": first.headers["ETag"]},
        json={"display_name": "X"},
    )
    assert conflict.json()["code"] == "CONFLICT_VERSION"
    missing = await client.patch("/api/v1/partner/organisation", headers=h, json={"display_name": "X"})
    assert missing.json()["code"] == "PRECONDITION_REQUIRED"


async def _verification(services: Services, org: uuid.UUID, kind: str) -> str:
    async with services.db.transaction(RlsContext(Surface.PARTNER, org)) as s:
        return str(
            (
                await s.execute(text("SELECT status FROM partner_verifications WHERE type = :t"), {"t": kind})
            ).scalar_one()
        )


async def test_kyc_outage_never_verifies(
    client: Client, services: Services, email: Any, pipeline: Any
) -> None:
    access, owner = await _apply_and_activate_owner(client, services, email)
    services.kyc.down = True  # type: ignore[attr-defined]
    await client.patch(
        "/api/v1/partner/onboarding/sections/organisation", headers=bearer(access), json={"pan": PAN}
    )
    await pipeline.drain()
    assert await _verification(services, owner.org_id, "PAN") == "PENDING"
    services.kyc.down = False  # type: ignore[attr-defined]


async def test_evidence_is_private_to_the_org(client: Client, services: Services, email: Any) -> None:
    access, _ = await _apply_and_activate_owner(client, services, email)
    await client.patch(
        "/api/v1/partner/onboarding/sections/organisation", headers=bearer(access), json={"pan": PAN}
    )
    upload = await client.post(
        "/api/v1/partner/onboarding/evidence/uploads",
        headers=bearer(access),
        json={"verification_type": "PAN", "content_type": "application/pdf", "size_bytes": 100},
    )
    file_id = upload.json()["file_id"]
    other = await create_org(services, status="DRAFT", name="Other")
    intruder = await create_user(services, other, email="x@other.in", roles=(("PARTNER_OWNER", "ORG", None),))
    token = await login(client, intruder)
    for path in (f"/onboarding/evidence/{file_id}/download", f"/onboarding/evidence/{file_id}/complete"):
        method = "GET" if path.endswith("download") else "POST"
        r = await client.request(method, f"/api/v1/partner{path}", headers=bearer(token))
        assert r.status_code == 404, path
    too_big = await client.post(
        "/api/v1/partner/onboarding/evidence/uploads",
        headers=bearer(access),
        json={"verification_type": "PAN", "content_type": "application/pdf", "size_bytes": 11 * 1024 * 1024},
    )
    assert too_big.status_code == 422
    wrong_type = await client.post(
        "/api/v1/partner/onboarding/evidence/uploads",
        headers=bearer(access),
        json={"verification_type": "PAN", "content_type": "text/html", "size_bytes": 10},
    )
    assert wrong_type.status_code == 422


async def test_reacceptance_gates_active_orgs(
    client: Client, admin_client: Client, services: Services, admin_idp: AdminIdP
) -> None:
    org = await create_org(services, status="ACTIVE")
    owner = await create_user(services, org, email="own@firm.in", roles=(("PARTNER_OWNER", "ORG", None),))
    advisor = await create_user(services, org, email="adv@firm.in")
    tokens = {u.email: await login(client, u, step=i) for i, u in enumerate((owner, advisor))}
    assert (await client.get("/api/v1/partner/team", headers=bearer(tokens[owner.email]))).status_code == 200

    compliance = admin_idp.headers("PARTNER_COMPLIANCE")
    draft = await admin_client.post(
        "/api/v1/admin/partners/agreement-templates",
        headers=compliance,
        json={
            "kind": "DPA",
            "title": "DPA v2",
            "document": "# DPA v2\nNew terms.",
            "requires_reacceptance": True,
        },
    )
    assert draft.status_code == 201, draft.text
    published = await admin_client.post(
        f"/api/v1/admin/partners/agreement-templates/{draft.json()['id']}/publish", headers=compliance
    )
    assert published.json()["status"] == "PUBLISHED"

    gated = "/api/v1/partner/organisation/bank-account"  # payout.read: not usable until re-accepted
    for user in (owner, advisor):
        r = await client.get(gated, headers=bearer(tokens[user.email]))
        assert r.json()["code"] == "AGREEMENT_ACCEPTANCE_REQUIRED", (user.email, r.text)
    # Reading the organisation and accepting stay possible.
    assert (
        await client.get("/api/v1/partner/organisation", headers=bearer(tokens[owner.email]))
    ).status_code == 200
    v2 = next(
        a
        for a in (await client.get("/api/v1/partner/agreements", headers=bearer(tokens[owner.email]))).json()[
            "data"
        ]
        if a["kind"] == "DPA"
    )
    assert v2["version"] == 2
    assert v2["accepted"] is False
    await client.post(
        f"/api/v1/partner/agreements/{v2['template_id']}/accept",
        headers=bearer(tokens[owner.email]),
        json={"document_sha256": v2["document_sha256"]},
    )
    after = await client.get(gated, headers=bearer(tokens[owner.email]))
    assert after.json()["code"] == "RESOURCE_NOT_FOUND"  # allowed again; there is simply no account yet
