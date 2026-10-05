"""M3 families end to end against real PostgreSQL (T-070–T-079)."""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.bootstrap import Services
from app.core.clock import utcnow
from app.core.config import Surface
from app.core.db import Database, RlsContext
from app.core.ids import Prefix, encode_id
from app.ports.core_platform import CategoryReadiness, FamilyProfile, MissingItem, ReadinessSnapshot
from tests.support.auth import CustomerIdP, bearer, login
from tests.support.factories import SeedUser, create_branch, create_org, create_user

pytestmark = pytest.mark.usefixtures("clean_db")
Client = Any
FULL_SCOPE = {"primary_contact": True, "members_count": True, "plan": True, "city": True, "readiness": True}


def seed_family(
    services: Services, *, email: str = "ravi@mehta.in", name: str = "Mehta Family", overall: int = 54
) -> uuid.UUID:
    core = services.core
    family_id = uuid.uuid4()
    core.customers_by_contact[email] = family_id  # type: ignore[attr-defined]
    core.families[family_id] = FamilyProfile(  # type: ignore[attr-defined]
        family_id, name, "R. Mehta", 4, "FAMILY_PLUS", "Pune", version=1
    )
    core.readiness[family_id] = readiness(family_id, overall)  # type: ignore[attr-defined]
    return family_id


def readiness(family_id: uuid.UUID, overall: int, *, minutes_ago: int = 10) -> ReadinessSnapshot:
    return ReadinessSnapshot(
        family_id,
        utcnow() - timedelta(minutes=minutes_ago),
        overall,
        {"information": 66, "document": 52, "continuity": 70},
        (
            CategoryReadiness(
                "PROPERTY",
                62,
                (
                    MissingItem("property.insurance_policy", "DOCUMENT"),
                    MissingItem("property.lawyer_contact", "FIELD"),
                ),
            ),
            CategoryReadiness("IDENTITY", 100),
        ),
    )


@pytest.fixture
async def org(services: Services) -> uuid.UUID:
    return await create_org(services, name="Rao & Co")


@pytest.fixture
async def owner(services: Services, org: uuid.UUID) -> SeedUser:
    return await create_user(services, org, email="owner@rao.in", roles=(("PARTNER_OWNER", "ORG", None),))


@pytest.fixture
async def h(client: Client, owner: SeedUser) -> dict[str, str]:
    return bearer(await login(client, owner))


async def invite(client: Client, h: dict[str, str], email: str, key: str = "inv-0001") -> Any:
    return await client.post(
        "/api/v1/partner/families/invitations",
        headers={**h, "Idempotency-Key": key},
        json={
            "display_name": "Mehta Family",
            "email": email,
            "message": "We would like to help.",
            "purpose_code": "ONBOARDING_SUPPORT",
        },
    )


async def linked(
    client: Client,
    customer_client: Client,
    customer_idp: CustomerIdP,
    services: Services,
    pipeline: Any,
    h: dict[str, str],
    *,
    scope: dict[str, bool] | None = None,
) -> tuple[uuid.UUID, str]:
    family_id = seed_family(services)
    created = await invite(client, h, "ravi@mehta.in")
    assert created.status_code == 201, created.text
    link_id = created.json()["id"]
    accepted = await customer_client.post(
        f"/api/v1/app/partner-links/{link_id}/accept",
        headers=customer_idp.headers(family_id),
        json={"summary_scope": scope or FULL_SCOPE},
    )
    assert accepted.status_code == 200, accepted.text
    await pipeline.drain()
    return family_id, link_id


# ======================================================================== invitations and links (T-071)


async def test_invitation_does_not_reveal_whether_someone_is_a_customer(
    client: Client, services: Services, h: dict[str, str]
) -> None:
    seed_family(services, email="known@x.in")
    known = await invite(client, h, "known@x.in", "inv-known-1")
    unknown = await invite(client, h, "stranger@x.in", "inv-unknown")

    def strip(r: Any) -> dict[str, Any]:
        return {k: v for k, v in r.json().items() if k not in ("id", "created_at", "expires_at", "contact")}

    assert known.status_code == unknown.status_code == 201
    assert strip(known) == strip(unknown)
    assert known.json()["contact"] == "k***@x.in"
    notified = [template for _, template, _ in services.core.notifications]  # type: ignore[attr-defined]
    assert notified == ["partner_link_invitation", "partner_link_signup_invitation"]
    again = await invite(client, h, "known@x.in", "inv-known-2")  # same person: no second invitation
    assert again.json()["id"] == known.json()["id"]


async def test_pending_link_shows_only_the_invitation(
    client: Client, services: Services, h: dict[str, str]
) -> None:
    seed_family(services)
    link_id = (await invite(client, h, "ravi@mehta.in")).json()["id"]
    assert (await client.get(f"/api/v1/partner/families/{link_id}", headers=h)).status_code == 404
    assert (await client.get("/api/v1/partner/families", headers=h)).json()["data"] == []
    invitations = (await client.get("/api/v1/partner/families/invitations", headers=h)).json()["data"]
    assert [i["status"] for i in invitations] == ["PENDING_CUSTOMER_ACCEPTANCE"]
    assert set(invitations[0]) == {"id", "display_name", "contact", "status", "created_at", "expires_at"}


async def test_full_family_journey(
    client: Client,
    customer_client: Client,
    customer_idp: CustomerIdP,
    services: Services,
    pipeline: Any,
    h: dict[str, str],
) -> None:
    family_id, link_id = await linked(
        client, customer_client, customer_idp, services, pipeline, h,
        scope={**FULL_SCOPE, "plan": False},
    )  # fmt: skip

    page = (await client.get("/api/v1/partner/families", headers=h)).json()
    assert len(page["data"]) == 1
    row = page["data"][0]
    assert row["id"] == link_id
    assert row["display_name"] == "Mehta Family"
    assert row["plan"] is None
    assert row["redacted"] == ["plan"]  # the family did not share its plan
    assert row["readiness_score"] == 54
    assert row["missing_information_count"] == 2
    assert row["onboarding_status"] == "ACCOUNT_CREATED"
    assert "family_id" not in str(page)  # no core IDs leak
    assert str(family_id) not in str(page)

    summary = (await client.get(f"/api/v1/partner/families/{link_id}", headers=h)).json()
    assert summary["members_count"] == 4
    assert summary["categories_completed"] == ["IDENTITY"]
    assert summary["link"]["summary_scope"]["plan"] is False

    rdy = (await client.get(f"/api/v1/partner/readiness/{link_id}", headers=h)).json()
    assert rdy["status"] == "AVAILABLE"
    assert rdy["overall"] == 54
    property_cat = next(c for c in rdy["categories"] if c["code"] == "PROPERTY")
    assert property_cat["missing"][0] == {
        "item_code": "property.insurance_policy",
        "label": "Property insurance",
        "kind": "DOCUMENT",
    }

    checklist = (await client.get(f"/api/v1/partner/families/{link_id}/checklist", headers=h)).json()
    items = {i["item_code"]: i for i in checklist["items"]}
    assert len(items) == 10
    assert items["account.created"]["status"] == "DONE"

    base = f"/api/v1/partner/families/{link_id}/checklist/items"
    protected = await client.patch(
        f"{base}/{items['contact.email_verified']['id']}", headers=h, json={"status": "DONE"}
    )
    assert protected.status_code == 422  # REQ-CHK-005: the family verifies its own email
    assert protected.json()["errors"][0]["code"] == "customer_action"
    call = items["intro.call_held"]["id"]
    early_review = await client.patch(f"{base}/{call}", headers=h, json={"status": "REVIEWED"})
    assert early_review.json()["code"] == "CONFLICT_STATE"
    assert (await client.patch(f"{base}/{call}", headers=h, json={"status": "DONE"})).status_code == 200
    reviewed = await client.patch(f"{base}/{call}", headers=h, json={"status": "REVIEWED"})
    assert next(i for i in reviewed.json()["items"] if i["id"] == call)["status"] == "REVIEWED"

    remind = f"{base}/{items['contact.email_verified']['id']}/remind"
    assert (await client.post(remind, headers=h)).status_code == 200
    assert services.core.notifications[-1][1] == "checklist_reminder"  # type: ignore[attr-defined]
    again = await client.post(remind, headers=h)
    assert again.json()["code"] == "RATE_LIMITED"
    assert int(again.headers["Retry-After"]) > 80_000
    comment = await client.post(f"{base}/{call}/comments", headers=h, json={"body": "Spoke for 30 minutes."})
    assert comment.status_code == 201

    await pipeline.core_event("core.customer.email_verified", family_id)
    after = (await client.get(f"/api/v1/partner/families/{link_id}/checklist", headers=h)).json()
    assert next(i for i in after["items"] if i["item_code"] == "contact.email_verified")["status"] == "DONE"
    assert after["onboarding_status"] == "CONTACT_VERIFIED"

    feed = (await client.get(f"/api/v1/partner/families/{link_id}/activity", headers=h)).json()["data"]
    labels = [e["label"] for e in feed]
    assert "The family accepted the link" in labels
    assert "The family completed a checklist step" in labels
    assert "Reminder sent to the family" in labels


async def test_pause_and_end_hide_the_family_at_once(
    client: Client,
    customer_client: Client,
    customer_idp: CustomerIdP,
    services: Services,
    pipeline: Any,
    h: dict[str, str],
) -> None:
    family_id, link_id = await linked(client, customer_client, customer_idp, services, pipeline, h)
    ch = customer_idp.headers(family_id)
    paused = await customer_client.post(f"/api/v1/app/partner-links/{link_id}/pause", headers=ch)
    assert paused.json()["status"] == "PAUSED"
    assert (await client.get(f"/api/v1/partner/families/{link_id}", headers=h)).status_code == 404
    assert (await client.get("/api/v1/partner/families", headers=h)).json()["data"] == []
    await customer_client.post(f"/api/v1/app/partner-links/{link_id}/resume", headers=ch)
    assert (await client.get(f"/api/v1/partner/families/{link_id}", headers=h)).status_code == 200
    ended = await customer_client.post(f"/api/v1/app/partner-links/{link_id}/end", headers=ch)
    assert ended.json()["status"] == "ENDED"
    await pipeline.drain()
    assert (await client.get(f"/api/v1/partner/families/{link_id}", headers=h)).status_code == 404
    async with services.db.transaction(RlsContext(Surface.PARTNER, None)) as s:
        assert (await s.execute(text("SELECT 1"))).scalar_one() == 1
    reaccept = await customer_client.post(
        f"/api/v1/app/partner-links/{link_id}/accept", headers=ch, json={"summary_scope": FULL_SCOPE}
    )
    assert reaccept.json()["code"] == "CONFLICT_STATE"


async def test_signup_claim_binds_the_invitation(
    client: Client, customer_client: Client, customer_idp: CustomerIdP, services: Services, h: dict[str, str]
) -> None:
    link_id = (await invite(client, h, "new@person.in")).json()["id"]
    claim_token = services.core.notifications[-1][2]["claim_token"]  # type: ignore[attr-defined]
    family_id = uuid.uuid4()
    services.core.families[family_id] = FamilyProfile(family_id, "Shah Family", "N. Shah", 2, None, None, 1)  # type: ignore[attr-defined]
    ch = customer_idp.headers(family_id)
    assert (await customer_client.get("/api/v1/app/partner-links", headers=ch)).json()["data"] == []
    bad = await customer_client.post(
        "/api/v1/app/partner-links/claim", headers=ch, json={"token": claim_token[:-4] + "AAAA"}
    )
    assert bad.status_code == 404
    ok = await customer_client.post(
        "/api/v1/app/partner-links/claim", headers=ch, json={"token": claim_token}
    )
    assert ok.status_code == 204, ok.text
    links = (await customer_client.get("/api/v1/app/partner-links", headers=ch)).json()["data"]
    assert [link["id"] for link in links] == [link_id]
    assert links[0]["organisation"]["display_name"] == "Rao & Co"
    other = customer_idp.headers(uuid.uuid4())
    reuse = await customer_client.post(
        "/api/v1/app/partner-links/claim", headers=other, json={"token": claim_token}
    )
    assert reuse.status_code == 404  # single use


async def test_customer_surface_isolation(
    client: Client,
    customer_client: Client,
    customer_idp: CustomerIdP,
    services: Services,
    owner: SeedUser,
    h: dict[str, str],
) -> None:
    family_id = seed_family(services)
    link_id = (await invite(client, h, "ravi@mehta.in")).json()["id"]
    stranger = customer_idp.headers(uuid.uuid4())
    for path in (f"/api/v1/app/partner-links/{link_id}/accept",):
        r = await customer_client.post(path, headers=stranger, json={"summary_scope": FULL_SCOPE})
        assert r.status_code == 404
    member = customer_idp.headers(family_id, role="MEMBER")
    r = await customer_client.post(
        f"/api/v1/app/partner-links/{link_id}/accept", headers=member, json={"summary_scope": FULL_SCOPE}
    )
    assert r.json()["code"] == "AUTHZ_FORBIDDEN"  # only family approvers decide
    stale = customer_idp.headers(family_id, auth_age_s=3600)
    r = await customer_client.post(
        f"/api/v1/app/partner-links/{link_id}/accept", headers=stale, json={"summary_scope": FULL_SCOPE}
    )
    assert r.json()["code"] == "AUTH_STEP_UP_REQUIRED"
    partner_token = h["Authorization"]
    assert (
        await customer_client.get("/api/v1/app/partner-links", headers={"Authorization": partner_token})
    ).status_code == 401
    customer_token = customer_idp.headers(family_id)
    assert (await client.get("/api/v1/partner/families", headers=customer_token)).status_code == 401
    wrong_aud = {"Authorization": f"Bearer {customer_idp.token(family_id, audience='partner')}"}
    assert (await customer_client.get("/api/v1/app/partner-links", headers=wrong_aud)).status_code == 401


async def test_customer_db_role_sees_only_public_org_identity(
    customer_db: Database, services: Services
) -> None:
    org = await create_org(services)
    for sql in ("SELECT pan_enc FROM partner_organisations", "SELECT count(*) FROM partner_family_snapshots"):
        with pytest.raises(DBAPIError, match="permission denied"):
            async with customer_db.transaction(RlsContext(Surface.CUSTOMER, None, uuid.uuid4())) as s:
                await s.execute(text(sql))
    async with customer_db.transaction(RlsContext(Surface.CUSTOMER, None, uuid.uuid4())) as s:
        # Not linked to this family: the organisation is invisible even by ID.
        assert (
            await s.execute(text("SELECT count(*) FROM partner_organisations WHERE id = :o"), {"o": org})
        ).scalar_one() == 0


# ======================================================================== visibility, assignment, readiness


async def test_other_orgs_and_unassigned_advisors_see_nothing(
    client: Client,
    customer_client: Client,
    customer_idp: CustomerIdP,
    services: Services,
    pipeline: Any,
    org: uuid.UUID,
    h: dict[str, str],
) -> None:
    _, link_id = await linked(client, customer_client, customer_idp, services, pipeline, h)
    advisor = await create_user(services, org, email="adv@rao.in")
    other_org = await create_org(services, name="Other")
    outsider = await create_user(
        services, other_org, email="o@other.in", roles=(("PARTNER_OWNER", "ORG", None),)
    )
    adv_h = bearer(await login(client, advisor, step=1))
    out_h = bearer(await login(client, outsider))
    for who in (adv_h, out_h):
        assert (await client.get(f"/api/v1/partner/families/{link_id}", headers=who)).status_code == 404
        assert (await client.get("/api/v1/partner/families", headers=who, params={"q": "Mehta"})).json()[
            "data"
        ] == []

    assigned = await client.put(
        f"/api/v1/partner/families/{link_id}/assignment",
        headers=h,
        json={"advisor_id": encode_id(Prefix.USER, advisor.id)},
    )
    assert assigned.status_code == 200, assigned.text
    assert assigned.json()["assigned_advisor"]["name"] == "Adv"
    assert (
        await client.get(f"/api/v1/partner/families/{link_id}", headers=adv_h)
    ).status_code == 200  # immediately
    filtered = await client.get(
        "/api/v1/partner/families", headers=h, params={"advisor_id": encode_id(Prefix.USER, advisor.id)}
    )
    assert [r["id"] for r in filtered.json()["data"]] == [link_id]


async def test_branch_scoped_manager_cannot_assign_outside_branch(
    client: Client,
    customer_client: Client,
    customer_idp: CustomerIdP,
    services: Services,
    pipeline: Any,
    org: uuid.UUID,
    h: dict[str, str],
) -> None:
    _, link_id = await linked(client, customer_client, customer_idp, services, pipeline, h)
    pune = await create_branch(services, org, "Pune")
    mumbai = await create_branch(services, org, "Mumbai")
    await client.put(
        f"/api/v1/partner/families/{link_id}/assignment",
        headers=h,
        json={"branch_id": encode_id(Prefix.BRANCH, pune)},
    )
    rm = await create_user(
        services, org, email="rm@rao.in", roles=(("RELATIONSHIP_MANAGER", "BRANCH", pune),)
    )
    rm_h = bearer(await login(client, rm, step=1))
    outside = await client.put(
        f"/api/v1/partner/families/{link_id}/assignment",
        headers=rm_h,
        json={"branch_id": encode_id(Prefix.BRANCH, mumbai)},
    )
    assert outside.json()["code"] == "AUTHZ_FORBIDDEN"


async def test_readiness_not_shared_and_core_outage(
    client: Client,
    customer_client: Client,
    customer_idp: CustomerIdP,
    services: Services,
    pipeline: Any,
    h: dict[str, str],
) -> None:
    _, link_id = await linked(
        client, customer_client, customer_idp, services, pipeline, h, scope={**FULL_SCOPE, "readiness": False}
    )
    hidden = (await client.get(f"/api/v1/partner/readiness/{link_id}", headers=h)).json()
    assert hidden == {
        "family_id": link_id,
        "status": "NOT_SHARED",
        "computed_at": None,
        "overall": None,
        "dimensions": None,
        "categories": [],
    }
    row = (await client.get("/api/v1/partner/families", headers=h)).json()["data"][0]
    assert row["readiness_score"] is None
    assert "readiness_score" in row["redacted"]


async def test_core_outage_returns_503_not_stale_data(
    client: Client,
    customer_client: Client,
    customer_idp: CustomerIdP,
    services: Services,
    pipeline: Any,
    h: dict[str, str],
) -> None:
    family_id, link_id = await linked(client, customer_client, customer_idp, services, pipeline, h)
    await services.redis.delete(f"rdy:{family_id}")  # type: ignore[union-attr]
    services.core.down = True  # type: ignore[attr-defined]
    try:
        assert (await client.get(f"/api/v1/partner/readiness/{link_id}", headers=h)).status_code == 503
    finally:
        services.core.down = False  # type: ignore[attr-defined]


async def test_projection_ignores_stale_events_and_rebuilds(
    client: Client,
    customer_client: Client,
    customer_idp: CustomerIdP,
    services: Services,
    pipeline: Any,
    h: dict[str, str],
) -> None:
    family_id, _ = await linked(client, customer_client, customer_idp, services, pipeline, h)
    latest = readiness(family_id, 80, minutes_ago=1)
    services.core.readiness[family_id] = latest  # type: ignore[attr-defined]
    await pipeline.core_event("core.readiness.updated", family_id)
    services.core.readiness[family_id] = readiness(
        family_id, 30, minutes_ago=60
    )  # older, delivered late  # type: ignore[attr-defined]
    await pipeline.core_event("core.readiness.updated", family_id)
    row = (await client.get("/api/v1/partner/families", headers=h)).json()["data"][0]
    assert row["readiness_score"] == 80
    services.core.families[family_id] = FamilyProfile(
        family_id, "Mehta-Rao Family", "R. Mehta", 5, "FAMILY_PLUS", "Pune", 2
    )  # type: ignore[attr-defined]
    await pipeline.core_event("core.family.member_added", family_id)
    assert (await client.get("/api/v1/partner/families", headers=h)).json()["data"][0][
        "display_name"
    ] == "Mehta-Rao Family"
    services.core.readiness[family_id] = latest  # core's current answer again  # type: ignore[attr-defined]
    before = (await client.get("/api/v1/partner/families", headers=h)).json()["data"]
    async with pipeline.db.transaction(RlsContext(Surface.PARTNER, None)) as s:
        assert await pipeline.projector.rebuild(s) == 1
    assert (await client.get("/api/v1/partner/families", headers=h)).json()["data"] == before
    history = (await client.get(f"/api/v1/partner/readiness/{_link(before)}/history", headers=h)).json()
    # The late, older computation never overwrote the newer one, nor entered history out of order.
    assert [p["overall"] for p in history["points"]] == [54, 80]


def _link(rows: list[dict[str, Any]]) -> str:
    return str(rows[0]["id"])


async def test_unanswered_invitations_expire(
    client: Client, services: Services, pipeline: Any, org: uuid.UUID, h: dict[str, str]
) -> None:
    link_id = (await invite(client, h, "slow@x.in")).json()["id"]
    async with services.db.transaction(RlsContext(Surface.PARTNER, org)) as s:
        await s.execute(
            text("UPDATE partner_family_links SET invitation_expires_at = now() - interval '1 minute'")
        )
    async with pipeline.db.transaction(RlsContext(Surface.PARTNER, None)) as s:
        assert await pipeline.families.expire_invitations(s) == 1
    rows = (await client.get("/api/v1/partner/families/invitations", headers=h)).json()["data"]
    assert [(r["id"], r["status"]) for r in rows] == [(link_id, "ENDED")]


async def test_list_pagination_and_filters(
    client: Client,
    customer_client: Client,
    customer_idp: CustomerIdP,
    services: Services,
    pipeline: Any,
    h: dict[str, str],
) -> None:
    for i in range(5):
        family_id = seed_family(services, email=f"f{i}@x.in", name=f"Family {i}", overall=20 * i)
        link_id = (await invite(client, h, f"f{i}@x.in", f"inv-page-{i}")).json()["id"]
        await customer_client.post(
            f"/api/v1/app/partner-links/{link_id}/accept",
            headers=customer_idp.headers(family_id),
            json={"summary_scope": FULL_SCOPE},
        )
    await pipeline.drain()
    seen: list[str] = []
    cursor = None
    while True:
        params = {"limit": 2, "sort": "-readiness", **({"cursor": cursor} if cursor else {})}
        page = (await client.get("/api/v1/partner/families", headers=h, params=params)).json()
        seen += [r["display_name"] for r in page["data"]]
        cursor = page["page"]["next_cursor"]
        if not cursor:
            break
    assert seen == ["Family 4", "Family 3", "Family 2", "Family 1", "Family 0"]
    gte = (await client.get("/api/v1/partner/families", headers=h, params={"readiness_gte": 60})).json()[
        "data"
    ]
    assert {r["display_name"] for r in gte} == {"Family 3", "Family 4"}
    q = (await client.get("/api/v1/partner/families", headers=h, params={"q": "ily 2"})).json()["data"]
    assert [r["display_name"] for r in q] == ["Family 2"]
    tampered = await client.get("/api/v1/partner/families", headers=h, params={"cursor": "abc", "limit": 2})
    assert tampered.json()["code"] == "INVALID_CURSOR"
