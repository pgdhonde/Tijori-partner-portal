"""Team, roles, branches, teams and bank account (T-057–T-060) against real PostgreSQL."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from sqlalchemy import text

from app.bootstrap import Services
from app.core.config import Surface
from app.core.db import RlsContext
from app.core.ids import Prefix, encode_id
from tests.support.auth import bearer, login
from tests.support.factories import SeedUser, create_branch, create_link, create_org, create_user

pytestmark = pytest.mark.usefixtures("clean_db")
Client = Any


@pytest.fixture
async def org(services: Services) -> uuid.UUID:
    return await create_org(services)


@pytest.fixture
async def owner(services: Services, org: uuid.UUID) -> SeedUser:
    return await create_user(services, org, email="owner@firm.in", roles=(("PARTNER_OWNER", "ORG", None),))


@pytest.fixture
async def owner_h(client: Client, owner: SeedUser) -> dict[str, str]:
    return bearer(await login(client, owner))


def ext(prefix: str, value: uuid.UUID) -> str:
    return encode_id(prefix, value)


# ======================================================================== invitations (T-060, T-057)


async def test_invite_is_idempotent_and_sends_one_email(
    client: Client, owner_h: dict[str, str], email: Any
) -> None:
    body = {
        "email": "new@firm.in",
        "full_name": "New Person",
        "roles": [{"role_code": "ADVISOR", "scope_type": "ASSIGNED"}],
    }
    headers = {**owner_h, "Idempotency-Key": "invite-new-person-1"}
    first = await client.post("/api/v1/partner/team/invitations", headers=headers, json=body)
    again = await client.post("/api/v1/partner/team/invitations", headers=headers, json=body)
    assert first.status_code == again.status_code == 201, first.text
    assert first.json() == again.json()
    assert first.json()["status"] == "INVITED"
    assert [m.template for m in email.sent if m.to == "new@firm.in"] == ["team_invitation"]
    reused = await client.post(
        "/api/v1/partner/team/invitations", headers=headers, json={**body, "full_name": "Someone Else"}
    )
    assert reused.json()["code"] == "IDEMPOTENCY_KEY_REUSED"
    no_key = await client.post("/api/v1/partner/team/invitations", headers=owner_h, json=body)
    assert no_key.json()["code"] == "PRECONDITION_REQUIRED"


async def test_invite_respects_the_tier_limit(
    client: Client, services: Services, org: uuid.UUID, owner_h: dict[str, str]
) -> None:
    for i in range(4):  # owner + 4 = STARTER's 5 users
        await create_user(services, org, email=f"u{i}@firm.in")
    r = await client.post(
        "/api/v1/partner/team/invitations",
        headers={**owner_h, "Idempotency-Key": "over-the-limit"},
        json={"email": "sixth@firm.in", "full_name": "Sixth"},
    )
    assert r.json()["code"] == "TIER_LIMIT_REACHED"


async def test_invite_email_in_another_org_is_refused(
    client: Client, services: Services, owner_h: dict[str, str]
) -> None:
    other = await create_org(services, name="Other")
    await create_user(services, other, email="busy@other.in")
    r = await client.post(
        "/api/v1/partner/team/invitations",
        headers={**owner_h, "Idempotency-Key": "dup-email-1"},
        json={"email": "busy@other.in", "full_name": "Busy"},
    )
    assert r.json()["code"] == "DUPLICATE_RESOURCE"


# ======================================================================== roles (T-060)


async def test_admin_cannot_escalate_or_grant_owner(
    client: Client, services: Services, org: uuid.UUID
) -> None:
    admin = await create_user(services, org, email="admin@firm.in", roles=(("PARTNER_ADMIN", "ORG", None),))
    target = await create_user(services, org, email="t@firm.in")
    await create_user(services, org, email="o@firm.in", roles=(("PARTNER_OWNER", "ORG", None),))
    h = bearer(await login(client, admin))
    owner_grant = await client.put(
        f"/api/v1/partner/team/{ext(Prefix.USER, target.id)}/roles",
        headers=h,
        json={"roles": [{"role_code": "PARTNER_OWNER", "scope_type": "ORG"}]},
    )
    assert owner_grant.json()["code"] == "AUTHZ_FORBIDDEN"
    ok = await client.put(
        f"/api/v1/partner/team/{ext(Prefix.USER, target.id)}/roles",
        headers=h,
        json={"roles": [{"role_code": "RELATIONSHIP_MANAGER", "scope_type": "ORG"}]},
    )
    assert ok.status_code == 200, ok.text
    assert [r["role_code"] for r in ok.json()["roles"]] == ["RELATIONSHIP_MANAGER"]
    roles = {
        r["code"]: r["assignable"]
        for r in (await client.get("/api/v1/partner/roles", headers=h)).json()["data"]
    }
    assert roles["PARTNER_OWNER"] is False
    assert roles["ADVISOR"] is True


async def test_owner_admin_roles_are_org_wide_only(
    client: Client, services: Services, org: uuid.UUID, owner_h: dict[str, str]
) -> None:
    target = await create_user(services, org, email="t@firm.in")
    branch = await create_branch(services, org, "Pune")
    r = await client.put(
        f"/api/v1/partner/team/{ext(Prefix.USER, target.id)}/roles",
        headers=owner_h,
        json={
            "roles": [
                {"role_code": "PARTNER_ADMIN", "scope_type": "BRANCH", "scope_id": ext(Prefix.BRANCH, branch)}
            ]
        },
    )
    assert r.json()["errors"][0]["code"] == "org_only"


async def test_last_owner_cannot_be_removed(client: Client, owner: SeedUser, owner_h: dict[str, str]) -> None:
    r = await client.put(
        f"/api/v1/partner/team/{ext(Prefix.USER, owner.id)}/roles",
        headers=owner_h,
        json={"roles": [{"role_code": "PARTNER_ADMIN", "scope_type": "ORG"}]},
    )
    assert r.json()["code"] == "CONFLICT_STATE"


async def test_role_change_applies_on_the_next_request(
    client: Client, services: Services, org: uuid.UUID, owner_h: dict[str, str]
) -> None:
    advisor = await create_user(services, org, email="adv@firm.in")
    adv_h = bearer(await login(client, advisor, step=1))
    assert (await client.get("/api/v1/partner/team", headers=adv_h)).json()["code"] == "AUTHZ_FORBIDDEN"
    await client.get("/api/v1/partner/me", headers=adv_h)  # warms the capability cache
    r = await client.put(
        f"/api/v1/partner/team/{ext(Prefix.USER, advisor.id)}/roles",
        headers=owner_h,
        json={"roles": [{"role_code": "AUDITOR", "scope_type": "NONE"}]},
    )
    assert r.status_code == 200
    assert (await client.get("/api/v1/partner/team", headers=adv_h)).status_code == 200  # REQ-RBAC-008


async def test_role_assignment_needs_fresh_step_up(
    client: Client, services: Services, org: uuid.UUID, owner_h: dict[str, str]
) -> None:
    target = await create_user(services, org, email="t@firm.in")
    async with services.db.transaction(RlsContext(Surface.PARTNER, org)) as s:
        await s.execute(text("UPDATE partner_sessions SET step_up_at = now() - interval '1 hour'"))
    r = await client.put(
        f"/api/v1/partner/team/{ext(Prefix.USER, target.id)}/roles",
        headers=owner_h,
        json={"roles": [{"role_code": "VIEWER", "scope_type": "ASSIGNED"}]},
    )
    assert r.json()["code"] == "AUTH_STEP_UP_REQUIRED"


async def test_disabling_a_user_ends_their_sessions(
    client: Client, services: Services, org: uuid.UUID, owner_h: dict[str, str]
) -> None:
    advisor = await create_user(services, org, email="adv@firm.in")
    adv_h = bearer(await login(client, advisor, step=1))
    member = (await client.get("/api/v1/partner/team", headers=owner_h)).json()["data"]
    row = next(m for m in member if m["email"] == "adv@firm.in")
    assert row["mfa_enrolled"] is True
    assert row["key_status"] == "NONE"
    r = await client.patch(
        f"/api/v1/partner/team/{row['id']}",
        headers={**owner_h, "If-Match": f'"{row["version"]}"'},
        json={"status": "DISABLED"},
    )
    assert r.json()["status"] == "DISABLED"
    assert (await client.get("/api/v1/partner/me", headers=adv_h)).json()["code"] == "AUTH_SESSION_REVOKED"


# ======================================================================== branches and teams (T-059)


async def test_branch_lifecycle_with_etags(
    client: Client, services: Services, org: uuid.UUID, owner_h: dict[str, str]
) -> None:
    created = await client.post(
        "/api/v1/partner/organisation/branches", headers=owner_h, json={"name": "Pune"}
    )
    assert created.status_code == 201
    bid, etag = created.json()["id"], created.headers["ETag"]
    dup = await client.post("/api/v1/partner/organisation/branches", headers=owner_h, json={"name": "Pune"})
    assert dup.json()["code"] == "DUPLICATE_RESOURCE"
    renamed = await client.patch(
        f"/api/v1/partner/organisation/branches/{bid}",
        headers={**owner_h, "If-Match": etag},
        json={"name": "Pune HQ"},
    )
    assert renamed.status_code == 200
    stale = await client.patch(
        f"/api/v1/partner/organisation/branches/{bid}",
        headers={**owner_h, "If-Match": etag},
        json={"name": "X"},
    )
    assert stale.json()["code"] == "CONFLICT_VERSION"

    from app.core.ids import decode_id  # noqa: PLC0415

    await create_link(services, org, branch_id=decode_id(Prefix.BRANCH, bid))
    blocked = await client.patch(
        f"/api/v1/partner/organisation/branches/{bid}",
        headers={**owner_h, "If-Match": renamed.headers["ETag"]},
        json={"archived": True},
    )
    assert blocked.json()["code"] == "CONFLICT_STATE"  # families still assigned


async def test_branch_count_is_limited_by_tier(client: Client, owner_h: dict[str, str]) -> None:
    assert (
        await client.post("/api/v1/partner/organisation/branches", headers=owner_h, json={"name": "One"})
    ).status_code == 201
    second = await client.post("/api/v1/partner/organisation/branches", headers=owner_h, json={"name": "Two"})
    assert second.json()["code"] == "TIER_LIMIT_REACHED"  # STARTER allows one branch


async def test_team_membership_bumps_authz_version(
    client: Client, services: Services, org: uuid.UUID, owner_h: dict[str, str]
) -> None:
    advisor = await create_user(services, org, email="adv@firm.in")
    team = (
        await client.post("/api/v1/partner/organisation/teams", headers=owner_h, json={"name": "Estates"})
    ).json()
    before = await _authz_version(services, org, advisor.id)
    add = await client.post(
        f"/api/v1/partner/organisation/teams/{team['id']}/members",
        headers=owner_h,
        json={"user_id": ext(Prefix.USER, advisor.id)},
    )
    assert add.status_code == 204
    assert await _authz_version(services, org, advisor.id) == before + 1
    members = (
        await client.get(f"/api/v1/partner/organisation/teams/{team['id']}/members", headers=owner_h)
    ).json()["data"]
    assert [m["user_id"] for m in members] == [ext(Prefix.USER, advisor.id)]


async def _authz_version(services: Services, org: uuid.UUID, user_id: uuid.UUID) -> int:
    async with services.db.transaction(RlsContext(Surface.PARTNER, org)) as s:
        return int(
            (
                await s.execute(text("SELECT authz_version FROM partner_users WHERE id = :u"), {"u": user_id})
            ).scalar_one()
        )


# ======================================================================== bank account (T-058)


async def test_bank_account_is_encrypted_masked_and_notifies_owners(
    client: Client, services: Services, org: uuid.UUID, owner_h: dict[str, str], email: Any, pipeline: Any
) -> None:
    body = {"account_holder": "Rao & Co", "account_number": "001234567890", "ifsc": "HDFC0001234"}
    put = await client.put("/api/v1/partner/organisation/bank-account", headers=owner_h, json=body)
    assert put.status_code == 200, put.text
    assert put.json()["account_number_masked"] == "XXXXXX7890"
    assert "001234567890" not in put.text
    assert email.last_to("owner@firm.in").template == "bank_account_changed"
    await pipeline.drain()  # penny drop through the KYC port
    got = (await client.get("/api/v1/partner/organisation/bank-account", headers=owner_h)).json()
    assert got["status"] == "VERIFIED"
    assert "001234567890" not in str(got)
    invalid = await client.put(
        "/api/v1/partner/organisation/bank-account", headers=owner_h, json={**body, "ifsc": "HDFC1234"}
    )
    assert invalid.status_code == 422
    async with services.db.transaction(RlsContext(Surface.PARTNER, org)) as s:
        stored = (await s.execute(text("SELECT last4, status FROM partner_bank_accounts"))).all()
    assert stored == [("7890", "VERIFIED")]


async def test_bank_account_needs_capability(client: Client, services: Services, org: uuid.UUID) -> None:
    admin = await create_user(services, org, email="admin@firm.in", roles=(("PARTNER_ADMIN", "ORG", None),))
    r = await client.put(
        "/api/v1/partner/organisation/bank-account",
        headers=bearer(await login(client, admin)),
        json={"account_holder": "X", "account_number": "001234567890", "ifsc": "HDFC0001234"},
    )
    assert r.json()["code"] == "AUTHZ_FORBIDDEN"  # org.bank.manage is Owner/Finance only
