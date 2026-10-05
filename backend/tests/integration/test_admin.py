"""Admin surface (T-056, PRIN-07, REQ-SEC-015): token checks, admin roles, isolation."""

from __future__ import annotations

import re
import uuid
from typing import Any

import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.authz.guards import _api_routes
from app.bootstrap import Services
from app.core.config import Surface
from app.core.db import Database, RlsContext
from app.core.ids import Prefix, encode_id
from app.entrypoints.admin_partner_api import ROUTERS as ADMIN_ROUTERS
from tests.support.auth import AdminIdP, bearer, login
from tests.support.factories import create_org, create_user

pytestmark = pytest.mark.usefixtures("clean_db")
Client = Any
LIST = "/api/v1/admin/partners/organisations"


async def test_partner_tokens_never_work_on_the_admin_surface(
    client: Client, admin_client: Client, services: Services
) -> None:
    org = await create_org(services)
    owner = await create_user(services, org, email="own@firm.in", roles=(("PARTNER_OWNER", "ORG", None),))
    partner_token = await login(client, owner)
    r = await admin_client.get(LIST, headers=bearer(partner_token))
    assert r.status_code == 401
    # ... and the partner surface does not even mount admin routes.
    assert (await client.get(LIST, headers=bearer(partner_token))).status_code == 404


@pytest.mark.parametrize(
    ("kwargs", "code"),
    [
        ({"audience": "partner"}, "AUTH_REQUIRED"),
        ({"issuer": "https://evil.example"}, "AUTH_REQUIRED"),
        ({"amr": ("pwd",)}, "AUTH_MFA_REQUIRED"),
        ({"lifetime_s": 4 * 3600}, "AUTH_REQUIRED"),
        ({"lifetime_s": -60}, "AUTH_REQUIRED"),
        ({"key": ec.generate_private_key(ec.SECP256R1())}, "AUTH_REQUIRED"),
    ],
    ids=["wrong-audience", "wrong-issuer", "no-mfa", "too-long-lived", "expired", "foreign-key"],
)
async def test_admin_token_validation(
    admin_client: Client, admin_idp: AdminIdP, kwargs: dict[str, Any], code: str
) -> None:
    r = await admin_client.get(LIST, headers={"Authorization": f"Bearer {admin_idp.token(**kwargs)}"})
    assert r.status_code in (401, 403)
    assert r.json()["code"] == code


async def test_admin_roles_are_narrow(admin_client: Client, services: Services, admin_idp: AdminIdP) -> None:
    org = await create_org(services, status="ACTIVE")
    base = f"{LIST}/{encode_id(Prefix.ORGANISATION, org)}"
    body = {"reason_code": "POLICY_BREACH", "reason": "Test"}
    reviewer, finance, compliance = (
        admin_idp.headers(r) for r in ("PARTNER_REVIEWER", "PARTNER_FINANCE", "PARTNER_COMPLIANCE")
    )
    assert (await admin_client.post(f"{base}/suspend", headers=reviewer, json=body)).json()[
        "code"
    ] == "AUTHZ_FORBIDDEN"
    assert (await admin_client.post(f"{base}/suspend", headers=finance, json=body)).json()[
        "code"
    ] == "AUTHZ_FORBIDDEN"
    assert (await admin_client.post(f"{base}/suspend", headers=compliance, json=body)).json()[
        "status"
    ] == "SUSPENDED"
    unknown_role = admin_idp.headers("SUPERUSER")
    assert (await admin_client.get(LIST, headers=unknown_role)).json()["code"] == "AUTHZ_FORBIDDEN"
    # Illegal transitions are 409 whatever the role.
    assert (await admin_client.post(f"{base}/approve", headers=compliance, json={})).json()[
        "code"
    ] == "CONFLICT_STATE"


async def test_cross_org_listing_and_tiers(
    admin_client: Client, services: Services, admin_idp: AdminIdP
) -> None:
    a = await create_org(services, status="SUBMITTED", name="A")
    b = await create_org(services, status="ACTIVE", name="B")
    reviewer = admin_idp.headers()
    all_orgs = (await admin_client.get(LIST, headers=reviewer)).json()["data"]
    assert {o["id"] for o in all_orgs} >= {
        encode_id(Prefix.ORGANISATION, a),
        encode_id(Prefix.ORGANISATION, b),
    }
    submitted = (await admin_client.get(LIST, headers=reviewer, params={"status": "SUBMITTED"})).json()[
        "data"
    ]
    assert [o["display_name"] for o in submitted] == ["A"]

    finance = admin_idp.headers("PARTNER_FINANCE")
    tiers = (await admin_client.get("/api/v1/admin/partners/tiers", headers=finance)).json()
    assert {t["code"] for t in tiers} == {"STARTER", "PROFESSIONAL", "ENTERPRISE"}
    bad = await admin_client.post(
        "/api/v1/admin/partners/tiers",
        headers=finance,
        json={"code": "STARTER", "name": "Starter", "entitlements": {"x": 1}},
    )
    assert bad.status_code == 422
    v2 = await admin_client.post(
        "/api/v1/admin/partners/tiers",
        headers=finance,
        json={
            "code": "STARTER",
            "name": "Starter",
            "entitlements": {
                "max_team_users": 7,
                "max_branches": 1,
                "max_referral_links": 5,
                "max_active_families": 50,
                "features": [],
            },
        },
    )
    assert v2.status_code == 201
    assert v2.json()["version"] == 2
    assign = await admin_client.put(
        f"{LIST}/{encode_id(Prefix.ORGANISATION, b)}/tier", headers=finance, json={"tier_id": v2.json()["id"]}
    )
    assert assign.status_code == 200
    reviewer_assign = await admin_client.put(
        f"{LIST}/{encode_id(Prefix.ORGANISATION, b)}/tier",
        headers=reviewer,
        json={"tier_id": v2.json()["id"]},
    )
    assert reviewer_assign.json()["code"] == "AUTHZ_FORBIDDEN"


async def test_admin_actions_are_audited_as_admin(
    admin_client: Client, services: Services, admin_idp: AdminIdP
) -> None:
    org = await create_org(services, status="SUBMITTED")
    admin_id = uuid.uuid4()
    r = await admin_client.post(
        f"{LIST}/{encode_id(Prefix.ORGANISATION, org)}/review/start",
        headers=admin_idp.headers(admin_id=admin_id),
    )
    assert r.status_code == 200
    async with services.db.transaction(RlsContext(Surface.PARTNER, org)) as s:
        row = (
            await s.execute(
                text(
                    "SELECT actor_type, actor_id FROM partner_audit_events WHERE event_type = 'org.status_changed'"
                )
            )
        ).one()
    assert tuple(row) == ("ADMIN", admin_id)


def test_admin_surface_has_no_share_or_key_routes() -> None:
    """PRIN-07: route inventory of the admin process."""
    paths = [r.path for r in _api_routes(list(ADMIN_ROUTERS))]
    assert paths, "admin routes should be mounted"
    forbidden = re.compile(r"share|wrapped|/keys|grant|permission|impersonat|/me\b")
    assert [p for p in paths if forbidden.search(p)] == []


async def test_admin_db_role_cannot_touch_keys_or_bank_numbers(admin_db: Database) -> None:
    for sql in (
        "SELECT count(*) FROM partner_user_keys",
        "SELECT count(*) FROM partner_key_pairings",
        "SELECT account_no_enc FROM partner_bank_accounts",
    ):
        with pytest.raises(DBAPIError, match="permission denied"):
            async with admin_db.transaction(RlsContext(Surface.ADMIN, None)) as s:
                await s.execute(text(sql))


async def test_partner_app_cannot_read_bank_account_numbers(db: Database) -> None:
    with pytest.raises(DBAPIError, match="permission denied"):
        async with db.transaction(RlsContext(Surface.PARTNER, uuid.uuid4())) as s:
            await s.execute(text("SELECT account_no_enc FROM partner_bank_accounts"))


async def test_admin_read_policy_needs_the_admin_surface(admin_db: Database, services: Services) -> None:
    """The cross-org read policy applies only to admin_partner_app *and* app.surface = 'admin'."""
    await create_org(services)
    async with admin_db.transaction(RlsContext(Surface.ADMIN, None)) as s:
        assert (await s.execute(text("SELECT count(*) FROM partner_organisations"))).scalar_one() == 1
    async with admin_db.transaction(RlsContext(Surface.PARTNER, None)) as s:
        assert (await s.execute(text("SELECT count(*) FROM partner_organisations"))).scalar_one() == 0
    async with services.db.transaction(RlsContext(Surface.ADMIN, None)) as s:  # partner_app claiming admin
        assert (await s.execute(text("SELECT count(*) FROM partner_organisations"))).scalar_one() == 0
