"""M5 referrals, attribution, funnel and the commission ledger (T-115 – T-122)."""

from __future__ import annotations

import hashlib
import hmac
import json
import time
import uuid
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from app.bootstrap import Services
from app.core.clock import utcnow
from app.core.config import Surface
from app.core.db import Database, RlsContext
from app.core.events import Event
from app.core.ids import Prefix, decode_id, encode_id, uuid7
from app.modules.commissions.models import Commission
from app.modules.referrals import codes as codes_module
from app.modules.referrals.attribution import identifier_hash
from app.modules.referrals.clicks import Touch
from app.modules.referrals.models import Referral, ReferralCode, ReferralEvent
from tests.conftest import EDGE_SECRET
from tests.integration.test_m4b import snapshot
from tests.support.auth import AdminIdP, CustomerIdP, bearer, login
from tests.support.factories import create_org, create_user, set_org_status
from tests.support.sharing import Client, World, make_world

pytestmark = pytest.mark.usefixtures("clean_db")
CLICK = "/api/v1/public/referrals/click"
VISITOR = "a" * 64


@dataclass
class Growth:
    world: World
    owner: dict[str, str]  # PARTNER_OWNER headers
    owner_email: str
    code: str
    code_id: uuid.UUID

    @property
    def org(self) -> uuid.UUID:
        return self.world.org


async def partner_event(pipeline: Any, event_type: str, org: uuid.UUID, **data: Any) -> None:
    event = Event(uuid7(), event_type, 1, utcnow(), "organisation", org, None, org, None, data)
    await pipeline.broker.publish(event_type, event.to_bytes(), message_id=str(event.id))
    await pipeline.drain()


async def default_code(services: Services, org: uuid.UUID) -> ReferralCode | None:
    async with services.db.transaction(RlsContext(Surface.PARTNER, org)) as s:
        return (
            await s.execute(
                select(ReferralCode).where(ReferralCode.org_id == org, ReferralCode.kind == "DEFAULT")
            )
        ).scalar_one_or_none()


@pytest.fixture
async def growth(client: Client, services: Services, pipeline: Any, customer_idp: CustomerIdP) -> Growth:
    world = await make_world(client, services, customer_idp)
    owner = await create_user(
        services, world.org, email="owner@rao.in", roles=(("PARTNER_OWNER", "ORG", None),)
    )
    await partner_event(pipeline, "partner.org.activated", world.org, org_id=str(world.org))
    code = await default_code(services, world.org)
    assert code is not None
    return Growth(world, bearer(await login(client, owner)), "owner@rao.in", code.code, code.id)


def signed(
    body: dict[str, Any], *, secret: str = EDGE_SECRET, ts: int | None = None
) -> tuple[bytes, dict[str, str]]:
    raw = json.dumps(body).encode()
    stamp = str(int(time.time()) if ts is None else ts)
    sig = hmac.new(secret.encode(), stamp.encode() + b"." + raw, hashlib.sha256).hexdigest()
    return raw, {"X-Tj-Edge-Timestamp": stamp, "X-Tj-Edge-Signature": sig, "Content-Type": "application/json"}


async def click(client: Client, code: str, *, visitor: str = VISITOR, bot: int = 90, **extra: Any) -> Any:
    raw, headers = signed({"code": code, "visitor_hash": visitor, "bot_score": bot, **extra})
    return await client.post(CLICK, content=raw, headers=headers)


async def signup(
    pipeline: Any, g: Growth, token: str | None, *, customer: uuid.UUID | None = None, **extra: Any
) -> uuid.UUID:
    customer = customer or uuid.uuid4()
    await pipeline.core_event(
        "core.customer.signed_up", g.world.family_id, customer_id=str(customer), ref_token=token, **extra
    )
    await pipeline.drain()
    return customer


async def pay(pipeline: Any, g: Growth, customer: uuid.UUID, kind: str = "paid", **over: Any) -> Event:
    data = {"customer_id": str(customer), "payment_id": "pay_1", "plan_code": "FAMILY_PLUS",
            "gross_minor": 118_000, "tax_minor": 18_000, **over}  # fmt: skip
    event: Event = await pipeline.core_event(f"core.subscription.{kind}", g.world.family_id, **data)
    await pipeline.drain()
    return event


async def ledger(pipeline: Any, org: uuid.UUID) -> list[Commission]:
    async with pipeline.db.transaction(RlsContext(Surface.PARTNER, org)) as s:
        return list(
            (await s.execute(select(Commission).order_by(Commission.created_at, Commission.id))).scalars()
        )


async def referral_row(services: Services, org: uuid.UUID) -> Referral | None:
    async with services.db.transaction(RlsContext(Surface.PARTNER, org)) as s:
        return (await s.execute(select(Referral).order_by(Referral.attributed_at))).scalars().first()


async def attributed(client: Client, pipeline: Any, g: Growth, **extra: Any) -> uuid.UUID:
    token = (await click(client, g.code)).json()["token"]
    customer = await signup(pipeline, g, token, **extra)
    assert await referral_row(pipeline, g.org) is not None
    return customer


# ================================================================ codes, links and QR (T-115)


async def test_activation_issues_one_default_code(
    client: Client, services: Services, pipeline: Any, growth: Growth
) -> None:
    await partner_event(pipeline, "partner.org.activated", growth.org, org_id=str(growth.org))  # again
    code = await default_code(services, growth.org)
    assert code is not None
    assert code.code == growth.code  # idempotent
    links = (await client.get("/api/v1/partner/referrals/links", headers=growth.owner)).json()
    assert links["limit"] == 5  # STARTER
    [link] = links["data"]
    assert (link["kind"], link["url"]) == ("DEFAULT", f"https://tijori.ai/r/{growth.code}")


async def test_links_are_tier_limited(client: Client, growth: Growth) -> None:
    url = "/api/v1/partner/referrals/links"
    bad = await client.post(url, headers=growth.owner, json={"kind": "CAMPAIGN", "label": "Diwali"})
    assert bad.status_code == 422
    made = await client.post(
        url, headers=growth.owner, json={"kind": "CAMPAIGN", "label": "Diwali", "campaign_code": "DIWALI"}
    )
    assert made.status_code == 201, made.text
    assert made.json()["url"].endswith("?c=DIWALI")
    for i in range(3):
        r = await client.post(url, headers=growth.owner, json={"kind": "USER", "label": f"Mine {i}"})
        assert r.status_code == 201, r.text
    over = await client.post(url, headers=growth.owner, json={"kind": "USER", "label": "One too many"})
    assert over.json()["code"] == "TIER_LIMIT_REACHED"  # 5 links including the default


async def test_qr_download(client: Client, growth: Growth) -> None:
    [link] = (await client.get("/api/v1/partner/referrals/links", headers=growth.owner)).json()["data"]
    base = f"/api/v1/partner/referrals/links/{link['id']}/qr"
    svg = await client.get(base, headers=growth.owner)
    assert svg.headers["content-type"] == "image/svg+xml"
    assert svg.content.startswith(b"<svg")
    png = await client.get(base, headers=growth.owner, params={"format": "png"})
    assert png.content.startswith(b"\x89PNG")
    assert "attachment" in png.headers["content-disposition"]
    other = encode_id(Prefix.REFERRAL_LINK, uuid.uuid4())
    missing = await client.get(f"/api/v1/partner/referrals/links/{other}/qr", headers=growth.owner)
    assert missing.status_code == 404


async def test_code_collisions_are_retried(services: Services, growth: Growth, monkeypatch: Any) -> None:
    draws = iter([growth.code, growth.code, "ZZZZ2222"])
    monkeypatch.setattr(codes_module, "new_code", lambda: next(draws))
    org2 = await create_org(services, name="Other LLP")
    async with services.db.transaction(RlsContext(Surface.PARTNER, org2)) as s:
        code = await services.referral_codes.issue_default(s, org2)
    assert code is not None
    assert code.code == "ZZZZ2222"


# ================================================================ clicks (T-116)


async def test_click_returns_a_token_and_dedupes(client: Client, services: Services, growth: Growth) -> None:
    first = await click(client, growth.code)
    assert first.status_code == 200, first.text
    body = first.json()
    assert body["token"]
    assert body["deduplicated"] is False
    assert body["landing_url"] == "https://tijori.ai/join"
    again = (await click(client, growth.code)).json()
    assert again["deduplicated"] is True
    assert again["token"] == body["token"]
    other = (await click(client, growth.code, visitor="b" * 64)).json()
    assert other["deduplicated"] is False
    async with services.db.transaction(RlsContext(Surface.PARTNER, growth.org)) as s:
        rows = (await s.execute(select(ReferralEvent).where(ReferralEvent.type == "CLICK"))).scalars().all()
        columns = set((await s.execute(text("SELECT * FROM partner_referral_events LIMIT 0"))).keys())
    assert len(rows) == 2
    assert not {"ip", "ip_address", "user_agent", "ua"} & columns  # REQ-REF-004


async def test_bots_unknown_codes_and_forged_calls(client: Client, growth: Growth) -> None:
    bot = (await click(client, growth.code, bot=5)).json()
    assert bot["token"] is None
    assert (await click(client, "ZZZZZZZZ")).status_code == 404
    body = {"code": growth.code, "visitor_hash": VISITOR, "bot_score": 90}
    raw, headers = signed(body, secret="x" * 40)
    assert (await client.post(CLICK, content=raw, headers=headers)).status_code == 401
    raw, headers = signed(body, ts=int(time.time()) - 900)
    assert (await client.post(CLICK, content=raw, headers=headers)).status_code == 401  # replayed late
    raw, headers = signed(body)
    tampered = raw.replace(b"90", b"95")
    assert (await client.post(CLICK, content=tampered, headers=headers)).status_code == 401
    assert (await client.post(CLICK, json={"code": growth.code})).status_code == 401


async def test_click_on_a_suspended_partner_is_not_found(
    client: Client, services: Services, growth: Growth
) -> None:
    await set_org_status(services, growth.org, "SUSPENDED")
    assert (await click(client, growth.code)).status_code == 404


# ================================================================ attribution (T-117)


async def test_signup_locks_an_explainable_attribution(
    client: Client, services: Services, pipeline: Any, growth: Growth
) -> None:
    token = (await click(client, growth.code)).json()["token"]
    customer = await signup(pipeline, growth, token)
    ref = await referral_row(services, growth.org)
    assert ref is not None
    assert (ref.stage, ref.locked, ref.attribution_rule_version) == ("SIGNUP", True, 1)
    assert ref.customer_id == customer
    assert ref.attribution_inputs["window_days"] == 90
    assert ref.attribution_inputs["flags"] == []
    # A second organisation's token for the same customer cannot take the lock.
    org2 = await create_org(services, name="Second LLP")
    async with services.db.transaction(RlsContext(Surface.PARTNER, org2)) as s:
        code2 = await services.referral_codes.issue_default(s, org2)
    assert code2 is not None
    token2 = (await click(client, code2.code, visitor="c" * 64)).json()["token"]
    await signup(pipeline, growth, token2, customer=customer)
    async with services.db.transaction(RlsContext(Surface.PARTNER, org2)) as s:
        assert (await s.execute(select(Referral))).first() is None


@pytest.mark.parametrize(("days", "expected"), [(89, True), (90, True), (91, False)])
async def test_attribution_window_boundary(
    services: Services, pipeline: Any, growth: Growth, days: int, expected: bool
) -> None:
    assert services.referral_tokens is not None
    clicked = utcnow() - timedelta(days=days) + timedelta(minutes=1)
    touch = Touch(growth.org, growth.code_id, uuid.uuid4(), clicked, None)
    await signup(pipeline, growth, services.referral_tokens.issue(touch))
    assert (await referral_row(services, growth.org) is not None) is expected


async def test_self_referral_is_refused(
    client: Client, services: Services, pipeline: Any, growth: Growth
) -> None:
    token = (await click(client, growth.code)).json()["token"]
    await signup(pipeline, growth, token, email_hash=identifier_hash("Owner@Rao.in"))
    assert await referral_row(services, growth.org) is None
    async with services.db.transaction(RlsContext(Surface.PARTNER, growth.org)) as s:
        reason = (
            await s.execute(
                text(
                    "SELECT reason_code FROM partner_audit_events "
                    "WHERE event_type = 'referral.attribution_rejected'"
                )
            )
        ).scalar_one()
    assert reason == "SELF_REFERRAL"


async def test_tampered_or_missing_tokens_attribute_nothing(
    services: Services, pipeline: Any, growth: Growth
) -> None:
    await signup(pipeline, growth, None)
    await signup(pipeline, growth, "e30.forged")
    assert await referral_row(services, growth.org) is None


async def test_a_reused_token_is_flagged_and_its_commission_held(
    client: Client, services: Services, pipeline: Any, growth: Growth
) -> None:
    token = (await click(client, growth.code)).json()["token"]
    await signup(pipeline, growth, token)
    second = await signup(pipeline, growth, token)  # the same click, a different customer
    async with services.db.transaction(RlsContext(Surface.PARTNER, growth.org)) as s:
        flagged = (await s.execute(select(Referral).where(Referral.customer_id == second))).scalar_one()
    assert flagged.flagged_reason == "TOKEN_REUSE"
    await pay(pipeline, growth, second)
    [entry] = await ledger(pipeline, growth.org)
    assert (entry.status, entry.held_from, entry.hold_reason) == ("ON_HOLD", "PENDING", "TOKEN_REUSE")


# ================================================================ funnel (T-118)


async def test_stages_only_move_forward_and_the_funnel_counts(
    client: Client, services: Services, pipeline: Any, growth: Growth
) -> None:
    await click(client, growth.code, visitor="d" * 64)  # a click that never signs up
    customer = await attributed(client, pipeline, growth)  # the core event names the family
    await pay(pipeline, growth, customer)
    await pipeline.core_event(
        "core.customer.email_verified", growth.world.family_id, customer_id=str(customer)
    )
    await pipeline.drain()  # out of order: activation after payment
    ref = await referral_row(services, growth.org)
    assert ref is not None
    assert (ref.stage, ref.plan_code) == ("PAYMENT", "FAMILY_PLUS")
    await snapshot(services, pipeline, growth.world)
    body = (await client.get("/api/v1/partner/referrals", headers=growth.owner)).json()
    assert body["funnel"] == {
        "clicks": 2,
        "leads": 0,
        "signups": 1,
        "activations": 1,
        "paid": 1,
        "conversion_rate": 0.5,
    }
    [row] = body["data"]
    assert (row["stage"], row["code"], row["family_display_name"]) == ("PAYMENT", growth.code, "Mehta Family")
    # The family's name goes once its link is no longer active.
    link_id = decode_id(Prefix.FAMILY_LINK, growth.world.link)
    async with services.db.transaction(RlsContext(Surface.PARTNER, growth.org)) as s:
        await s.execute(
            text("UPDATE partner_family_links SET status = 'PAUSED' WHERE id = :id"), {"id": link_id}
        )
    [row] = (await client.get("/api/v1/partner/referrals", headers=growth.owner)).json()["data"]
    assert row["family_display_name"] is None
    other = encode_id(Prefix.REFERRAL_LINK, uuid.uuid4())
    filtered = (
        await client.get("/api/v1/partner/referrals", headers=growth.owner, params={"code_id": other})
    ).json()
    assert filtered["data"] == []
    assert filtered["funnel"]["clicks"] == 0


async def test_malformed_core_events_are_ignored(
    client: Client, services: Services, pipeline: Any, growth: Growth
) -> None:
    customer = await attributed(client, pipeline, growth)
    await pay(pipeline, growth, customer, gross_minor="118000")  # a string amount is never coerced
    await pay(pipeline, growth, customer, tax_minor=200_000)  # tax above the gross
    assert await ledger(pipeline, growth.org) == []
    ref = await referral_row(services, growth.org)
    assert ref is not None
    assert ref.stage == "SIGNUP"


# ================================================================ ledger (T-120, T-121)


async def test_payment_accrues_once_and_renewals_follow(
    client: Client, pipeline: Any, growth: Growth
) -> None:
    customer = await attributed(client, pipeline, growth)
    event = await pay(pipeline, growth, customer)
    [entry] = await ledger(pipeline, growth.org)
    assert (entry.entry_type, entry.amount_minor, entry.basis_minor) == ("ACCRUAL", 20_000, 100_000)
    assert (entry.status, entry.line_id, entry.plan_version) == ("PENDING", "first_year", 1)
    assert entry.hold_until == entry.occurred_at + timedelta(days=30)
    # The core redelivers the same event (same ID): no new row.
    await pay(pipeline, growth, customer, event_id=event.id)
    assert len(await ledger(pipeline, growth.org)) == 1
    renewal = await pay(pipeline, growth, customer, "renewed", payment_id="pay_2")
    entries = await ledger(pipeline, growth.org)
    assert [(e.line_id, e.amount_minor) for e in entries] == [("first_year", 20_000), ("renewals", 10_000)]
    assert entries[1].source_event_id == renewal.id


async def test_inactive_partners_accrue_nothing(
    client: Client, services: Services, pipeline: Any, growth: Growth
) -> None:
    customer = await attributed(client, pipeline, growth)
    await set_org_status(services, growth.org, "SUSPENDED")
    await pay(pipeline, growth, customer)
    assert await ledger(pipeline, growth.org) == []


async def test_refunds_reverse_and_paid_entries_get_adjustments(
    client: Client, pipeline: Any, growth: Growth
) -> None:
    customer = await attributed(client, pipeline, growth)
    await pay(pipeline, growth, customer)
    await pay(pipeline, growth, customer, "renewed", payment_id="pay_2")
    first, second = await ledger(pipeline, growth.org)
    async with pipeline.db.transaction(RlsContext(Surface.PARTNER, growth.org)) as s:
        await s.execute(
            text("UPDATE partner_commissions SET status = 'PAID' WHERE id = :id"), {"id": second.id}
        )
    refund = await pay(pipeline, growth, customer, "refunded")
    await pay(pipeline, growth, customer, "refunded", payment_id="pay_2")
    await pay(pipeline, growth, customer, "refunded", event_id=refund.id)  # duplicate delivery
    entries = {e.id: e for e in await ledger(pipeline, growth.org)}
    assert entries[first.id].status == "REVERSED"
    assert entries[second.id].status == "PAID"  # a paid entry is never reversed in place
    corrections = sorted(
        (e.entry_type, e.amount_minor, e.status, e.reverses_id) for e in entries.values() if e.reverses_id
    )
    assert corrections == [
        ("ADJUSTMENT", -10_000, "PENDING", second.id),
        ("REVERSAL", -20_000, "REVERSED", first.id),
    ]
    assert sum(e.amount_minor for e in entries.values()) == 0


async def test_daily_approval_and_notification(client: Client, pipeline: Any, growth: Growth) -> None:
    customer = await attributed(client, pipeline, growth)
    await pay(pipeline, growth, customer)
    async with pipeline.db.transaction(RlsContext(Surface.PARTNER, None)) as s:
        assert await pipeline.commissions.approve_due(s) == 0  # the hold has not passed
    async with pipeline.db.transaction(RlsContext(Surface.PARTNER, None)) as s:
        assert await pipeline.commissions.approve_due(s, now=utcnow() + timedelta(days=31)) == 1
    await pipeline.drain()
    [entry] = await ledger(pipeline, growth.org)
    assert entry.status == "APPROVED"
    assert entry.approved_at is not None
    notes = (await client.get("/api/v1/partner/notifications", headers=growth.owner)).json()["data"]
    assert [n["title"] for n in notes] == ["Commission approved"]
    advisor = (await client.get("/api/v1/partner/notifications", headers=growth.world.advisor.h)).json()
    assert [n for n in advisor["data"] if n["event_type"] == "COMMISSION_APPROVED"] == []  # cannot read them


# ================================================================ admin (T-119, T-121)


async def test_published_plans_are_immutable(admin_db: Database) -> None:
    with pytest.raises(DBAPIError, match="immutable"):
        async with admin_db.transaction(RlsContext(Surface.ADMIN, None)) as s:
            await s.execute(text("UPDATE partner_commission_plans SET rules = '{}' WHERE code = 'STANDARD'"))


def boost_plan(rate: int, *, code: str = "BOOST") -> dict[str, Any]:
    line = {
        "id": "all",
        "model": "PERCENTAGE",
        "trigger": ["SUBSCRIPTION_PAID"],
        "basis": "NET_OF_TAX",
        "rate_bps": rate,
    }
    return {
        "code": code,
        "name": f"{rate} bps",
        "rules": {"schema": "commission-plan.v1", "currency": "INR", "hold_days": 7, "lines": [line]},
    }


async def publish(admin_client: Client, finance: dict[str, str], body: dict[str, Any]) -> str:
    made = await admin_client.post("/api/v1/admin/partners/commission-plans", headers=finance, json=body)
    assert made.status_code == 201, made.text
    plan_id = str(made.json()["id"])
    done = await admin_client.post(
        f"/api/v1/admin/partners/commission-plans/{plan_id}/publish", headers=finance
    )
    assert done.json()["status"] == "PUBLISHED"
    return plan_id


async def test_plan_precedence_campaign_then_org_then_tier(
    client: Client, admin_client: Client, admin_idp: AdminIdP, pipeline: Any, growth: Growth
) -> None:
    plans = "/api/v1/admin/partners/commission-plans"
    finance = admin_idp.headers("PARTNER_FINANCE")
    refused = await admin_client.post(plans, headers=admin_idp.headers(), json=boost_plan(1))
    assert refused.status_code == 403  # reviewers cannot manage commissions
    bad = boost_plan(1)
    bad["rules"]["lines"][0] = {
        "id": "x",
        "model": "CUSTOM",
        "trigger": ["SUBSCRIPTION_PAID"],
        "cel": "event.secret",
    }
    invalid = await admin_client.post(plans, headers=finance, json=bad)
    assert invalid.json()["errors"][0]["field"] == "rules.lines.0.cel"
    org_plan = await publish(admin_client, finance, boost_plan(3000))
    campaign_plan = await publish(admin_client, finance, boost_plan(5000, code="DIWALI_BONUS"))
    org_id = encode_id(Prefix.ORGANISATION, growth.org)
    r = await admin_client.put(
        f"/api/v1/admin/partners/organisations/{org_id}/commission-plan",
        headers=finance,
        json={"plan_id": org_plan},
    )
    assert r.status_code == 200, r.text
    r = await admin_client.post(
        "/api/v1/admin/partners/commission-plan-assignments",
        headers=finance,
        json={"plan_id": campaign_plan, "campaign_code": "DIWALI"},
    )
    assert r.status_code == 201, r.text

    customer = await attributed(client, pipeline, growth)  # the default code: the org's plan
    await pay(pipeline, growth, customer)
    camp = await client.post(
        "/api/v1/partner/referrals/links",
        headers=growth.owner,
        json={"kind": "CAMPAIGN", "label": "Diwali", "campaign_code": "DIWALI"},
    )
    token = (await click(client, camp.json()["code"], visitor="e" * 64)).json()["token"]
    customer2 = await signup(pipeline, growth, token)
    await pay(pipeline, growth, customer2, payment_id="pay_9")
    got = [(e.amount_minor, e.hold_until - e.occurred_at) for e in await ledger(pipeline, growth.org)]
    assert got == [(30_000, timedelta(days=7)), (50_000, timedelta(days=7))]


async def test_attribution_rules_are_versioned(admin_client: Client, admin_idp: AdminIdP) -> None:
    url = "/api/v1/admin/partners/attribution-rules"
    [v1] = (await admin_client.get(url, headers=admin_idp.headers())).json()
    assert v1["version"] == 1
    assert v1["rule"]["window_days"] == 90
    rule = {**v1["rule"], "window_days": 30}
    assert (await admin_client.post(url, headers=admin_idp.headers(), json={"rule": rule})).status_code == 403
    compliance = admin_idp.headers("PARTNER_COMPLIANCE")
    bad = await admin_client.post(url, headers=compliance, json={"rule": {**rule, "window_days": 0}})
    assert bad.status_code == 422
    yesterday = (utcnow() - timedelta(days=1)).isoformat()
    past = await admin_client.post(url, headers=compliance, json={"rule": rule, "effective_from": yesterday})
    assert past.status_code == 422  # never retroactive
    made = await admin_client.post(url, headers=compliance, json={"rule": rule})
    assert made.status_code == 201
    assert made.json()["version"] == 2


async def test_finance_holds_releases_and_approves(
    client: Client, admin_client: Client, admin_idp: AdminIdP, pipeline: Any, growth: Growth
) -> None:
    customer = await attributed(client, pipeline, growth)
    await pay(pipeline, growth, customer)
    [entry] = await ledger(pipeline, growth.org)
    finance = admin_idp.headers("PARTNER_FINANCE")
    base = f"/api/v1/admin/partners/commissions/{encode_id(Prefix.COMMISSION, entry.id)}"
    assert (await admin_client.post(f"{base}/release", headers=finance, json={})).status_code == 409
    held = (
        await admin_client.post(f"{base}/hold", headers=finance, json={"reason_code": "FRAUD_REVIEW"})
    ).json()
    assert (held["status"], held["hold_reason"]) == ("ON_HOLD", "FRAUD_REVIEW")
    async with pipeline.db.transaction(RlsContext(Surface.PARTNER, None)) as s:
        assert await pipeline.commissions.approve_due(s, now=utcnow() + timedelta(days=60)) == 0
    released = await admin_client.post(f"{base}/release", headers=finance, json={})
    assert released.json()["status"] == "PENDING"
    approved = await admin_client.post(f"{base}/approve", headers=finance, json={})
    assert approved.json()["status"] == "APPROVED"
    assert (await admin_client.post(f"{base}/approve", headers=finance, json={})).status_code == 409
    listed = await admin_client.get(
        "/api/v1/admin/partners/commissions",
        headers=admin_idp.headers(),
        params={"org_id": encode_id(Prefix.ORGANISATION, growth.org)},
    )
    assert [e["status"] for e in listed.json()] == ["APPROVED"]
    async with pipeline.db.transaction(RlsContext(Surface.PARTNER, growth.org)) as s:
        audited = (
            (
                await s.execute(
                    text(
                        "SELECT event_type FROM partner_audit_events WHERE object_type = 'commission' "
                        "AND actor_type = 'ADMIN' ORDER BY occurred_at"
                    )
                )
            )
            .scalars()
            .all()
        )
    assert audited == ["commission.held", "commission.released", "commission.approved"]


# ================================================================ partner ledger and summary (T-122)


async def test_summary_ledger_and_dashboard(client: Client, pipeline: Any, growth: Growth) -> None:
    customer = await attributed(client, pipeline, growth)
    token = (await click(client, growth.code, visitor="f" * 64)).json()["token"]
    await signup(pipeline, growth, token)  # a second referral that never pays
    await pay(pipeline, growth, customer)
    await pay(pipeline, growth, customer, "renewed", payment_id="pay_2", gross_minor=59_000, tax_minor=9_000)
    async with pipeline.db.transaction(RlsContext(Surface.PARTNER, None)) as s:
        await pipeline.commissions.approve_due(s, now=utcnow() + timedelta(days=31))
    await pipeline.drain()
    summary = (await client.get("/api/v1/partner/commissions/summary", headers=growth.owner)).json()
    assert summary == {
        "total_referrals": 2,
        "paid_customers": 1,
        "conversion_rate": 0.5,
        "revenue_generated_minor": 150_000,
        "commission_earned_minor": 25_000,
        "approved_minor": 25_000,
        "pending_minor": 0,
        "paid_minor": 0,
        "next_payout": None,
        "currency": "INR",
    }
    url = "/api/v1/partner/commissions"
    page = (await client.get(url, headers=growth.owner, params={"limit": 1})).json()
    assert len(page["data"]) == 1
    assert page["page"]["has_more"] is True
    cursor = page["page"]["next_cursor"]
    rest = (await client.get(url, headers=growth.owner, params={"limit": 1, "cursor": cursor})).json()
    assert {page["data"][0]["plan"]["code"], rest["data"][0]["plan"]["code"]} == {"STANDARD"}
    assert rest["page"]["has_more"] is False
    dash = (await client.get("/api/v1/partner/dashboard", headers=growth.owner)).json()["counters"]
    assert dash["new_referrals_30d"] == 2
    assert dash["revenue_this_month_minor"] == 150_000
    assert dash["commission_payable_minor"] == 25_000
    advisor = (await client.get("/api/v1/partner/dashboard", headers=growth.world.advisor.h)).json()[
        "counters"
    ]
    assert "commission_payable_minor" not in advisor
    assert "new_referrals_30d" not in advisor


@pytest.mark.parametrize(
    ("role", "scope", "allowed"),
    [
        ("PARTNER_OWNER", "ORG", True),
        ("PARTNER_ADMIN", "ORG", True),
        ("FINANCE_USER", "NONE", True),
        ("AUDITOR", "NONE", True),
        ("ADVISOR", "ASSIGNED", False),
    ],
)
async def test_who_may_read_commissions(
    client: Client, services: Services, growth: Growth, role: str, scope: str, allowed: bool
) -> None:
    user = await create_user(
        services, growth.org, email=f"{role.lower()}@rao.in", roles=((role, scope, None),)
    )
    h = bearer(await login(client, user))
    for path in ("/api/v1/partner/commissions", "/api/v1/partner/commissions/summary"):
        r = await client.get(path, headers=h)
        assert (r.status_code == 200) is allowed, (role, path, r.text)
        if not allowed:
            assert r.json()["code"] == "AUTHZ_FORBIDDEN"


async def test_referrals_are_isolated_between_partners(
    client: Client, services: Services, pipeline: Any, growth: Growth
) -> None:
    await attributed(client, pipeline, growth)
    org2 = await create_org(services, name="Other LLP")
    other = await create_user(services, org2, email="o@other.in", roles=(("PARTNER_OWNER", "ORG", None),))
    h = bearer(await login(client, other))
    body = (await client.get("/api/v1/partner/referrals", headers=h)).json()
    assert body["data"] == []
    assert body["funnel"]["signups"] == 0
    [link] = (await client.get("/api/v1/partner/referrals/links", headers=growth.owner)).json()["data"]
    assert (
        await client.get(f"/api/v1/partner/referrals/links/{link['id']}/qr", headers=h)
    ).status_code == 404
