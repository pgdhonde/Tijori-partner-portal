"""M4b tasks, notifications, live events, dashboard and next-best action (T-105 – T-109)."""

from __future__ import annotations

import asyncio
import json
import uuid
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import select, text

from app.bootstrap import Services
from app.core.clock import utcnow
from app.core.config import Surface
from app.core.db import RlsContext
from app.core.ids import Prefix, decode_id, encode_id
from app.modules.dashboard import counters
from app.modules.families.models import FamilyLink
from app.modules.notifications.models import Delivery
from app.modules.notifications.router_partner import stream_events
from app.modules.notifications.service import channel
from app.ports.core_platform import FamilyProfile
from tests.integration.test_families import readiness
from tests.support.auth import AdminIdP, CustomerIdP, bearer, login
from tests.support.factories import create_user
from tests.support.sharing import Client, World, approve, ask, make_world
from tests.support.zk_client import ReferenceCustomer

pytestmark = pytest.mark.usefixtures("clean_db")


@pytest.fixture
async def world(client: Client, services: Services, customer_idp: CustomerIdP) -> World:
    return await make_world(client, services, customer_idp)


async def snapshot(services: Services, pipeline: Any, w: World, *, overall: int = 40) -> None:
    """Give the world's family a core profile and readiness, then project it."""
    core: Any = services.core
    core.families[w.family_id] = FamilyProfile(
        w.family_id, "Mehta Family", "R. Mehta", 4, "FAMILY_PLUS", "Pune", version=1
    )
    core.readiness[w.family_id] = readiness(w.family_id, overall)
    link_id = decode_id(Prefix.FAMILY_LINK, w.link)
    async with pipeline.db.transaction(RlsContext(Surface.PARTNER, w.org)) as s:
        await s.execute(
            text("UPDATE partner_family_links SET summary_scope = CAST(:sc AS jsonb) WHERE id = :id"),
            {"id": link_id, "sc": json.dumps({"readiness": True, "members_count": True})},
        )
        link = (await s.execute(select(FamilyLink).where(FamilyLink.id == link_id))).scalar_one()
        await pipeline.projector.refresh_link(s, link)


def task_body(w: World, **over: Any) -> dict[str, Any]:
    return {
        "title": "Call about nominee details",
        "owner": {"type": "PARTNER_USER", "id": w.advisor.user_id},
        "family_id": w.link,
        "due_at": (utcnow() + timedelta(days=2)).isoformat(),
        "priority": "HIGH",
        **over,
    }


async def notifications(client: Client, w: World) -> dict[str, Any]:
    return dict((await client.get("/api/v1/partner/notifications", headers=w.advisor.h)).json())


# ================================================================ tasks (T-105)


async def test_task_lifecycle_and_history(client: Client, world: World) -> None:
    r = await client.post("/api/v1/partner/tasks", headers=world.advisor.h, json=task_body(world))
    assert r.status_code == 201, r.text
    task = r.json()
    assert (task["status"], task["owner"]["name"], task["family"]["id"]) == ("OPEN", "Adv", world.link)
    url = f"/api/v1/partner/tasks/{task['id']}"
    assert (await client.patch(url, headers=world.advisor.h, json={"status": "WAITING"})).status_code == 428
    bad = await client.patch(url, headers={**world.advisor.h, "If-Match": '"1"'}, json={"status": "WAITING"})
    assert bad.json()["code"] == "CONFLICT_STATE"  # OPEN -> WAITING is not a transition
    step = await client.patch(
        url, headers={**world.advisor.h, "If-Match": '"1"'}, json={"status": "IN_PROGRESS"}
    )
    assert step.status_code == 200, step.text
    done = await client.patch(
        url,
        headers={**world.advisor.h, "If-Match": step.headers["etag"]},
        json={"status": "COMPLETED", "priority": "LOW"},
    )
    body = done.json()
    assert (body["status"], body["priority"]) == ("COMPLETED", "LOW")
    assert body["completed_at"]
    assert [sorted(h["changes"]) for h in body["history"]] == [
        ["status"],
        ["status"],
        ["completed_at", "priority", "status"],
    ]
    reopen = await client.patch(
        url, headers={**world.advisor.h, "If-Match": done.headers["etag"]}, json={"status": "OPEN"}
    )
    assert reopen.json()["status"] == "OPEN"
    assert reopen.json()["completed_at"] is None
    listed = (
        await client.get("/api/v1/partner/tasks", headers=world.advisor.h, params={"mine": True})
    ).json()["data"]
    assert [t["id"] for t in listed] == [task["id"]]


@pytest.mark.parametrize(
    ("over", "field"),
    [
        ({"owner": {"type": "CUSTOMER", "id": "pus_x"}}, "owner.type"),
        ({"owner": {"type": "PARTNER_USER", "id": "pus_garbage"}}, "owner.id"),
        ({"due_at": (utcnow() - timedelta(hours=1)).isoformat()}, "due_at"),
        ({"request_id": "irq_garbage"}, "request_id"),
    ],
)
async def test_task_validation(client: Client, world: World, over: dict[str, Any], field: str) -> None:
    r = await client.post("/api/v1/partner/tasks", headers=world.advisor.h, json=task_body(world, **over))
    assert r.status_code == 422, r.text
    assert r.json()["errors"][0]["field"] == field


async def test_tasks_are_private_to_their_people(client: Client, world: World, services: Services) -> None:
    task = (
        await client.post(
            "/api/v1/partner/tasks", headers=world.advisor.h, json=task_body(world, family_id=None)
        )
    ).json()
    other = await create_user(
        services, world.org, email="other@rao.in", roles=(("ADVISOR", "ASSIGNED", None),)
    )
    h = bearer(await login(client, other))
    assert (await client.get(f"/api/v1/partner/tasks/{task['id']}", headers=h)).status_code == 404
    assert (await client.get("/api/v1/partner/tasks", headers=h)).json()["data"] == []
    # An unseen family cannot be attached either.
    r = await client.post(
        "/api/v1/partner/tasks",
        headers=h,
        json=task_body(world, owner={"type": "PARTNER_USER", "id": encode_id(Prefix.USER, other.id)}),
    )
    assert r.status_code == 404


# ================================================================ notifications (T-106)


async def test_consent_outcome_notifies_in_app_and_by_email(
    client: Client, customer_client: Client, world: World, services: Services, pipeline: Any, email: Any
) -> None:
    await snapshot(services, pipeline, world)
    consent = await ask(client, world)
    assert (await approve(customer_client, world, consent["id"], ReferenceCustomer())).status_code == 200
    await pipeline.drain()
    feed = await notifications(client, world)
    approved = [n for n in feed["data"] if n["event_type"] == "CONSENT_APPROVED"]
    assert len(approved) == 1
    assert approved[0]["body"] == "Mehta Family approved your access request."
    assert approved[0]["deep_link"] == f"/families/{world.link}/requests"
    assert feed["unread"] >= 1

    async with pipeline.db.transaction(RlsContext(Surface.PARTNER, None)) as s:
        assert (await pipeline.notifications.deliver(s))["sent"] >= 1
    [message] = [m for m in email.sent if m.template == "notify_consent_approved"]
    assert message.to == "adv@rao.in"
    assert set(message.params) <= {"family_name", "family_id", "link"}  # nothing beyond the display name

    r = await client.post("/api/v1/partner/notifications/read", headers=world.advisor.h, json={"all": True})
    assert r.status_code == 204
    assert (await notifications(client, world))["unread"] == 0


async def test_preferences_respected_but_security_locked(
    client: Client, customer_client: Client, world: World, services: Services, pipeline: Any
) -> None:
    url = "/api/v1/partner/notifications/preferences"
    prefs = (await client.get(url, headers=world.advisor.h)).json()["data"]
    assert {"event_type": "ACCESS_REVOKED", "in_app": True, "email": True, "locked": True} in prefs
    locked = await client.put(
        url,
        headers=world.advisor.h,
        json={"data": [{"event_type": "ACCESS_REVOKED", "in_app": False, "email": False}]},
    )
    assert locked.status_code == 422
    r = await client.put(
        url,
        headers=world.advisor.h,
        json={"data": [{"event_type": "CONSENT_APPROVED", "in_app": False, "email": False}]},
    )
    assert r.status_code == 200
    await snapshot(services, pipeline, world)
    consent = await ask(client, world)
    assert (await approve(customer_client, world, consent["id"], ReferenceCustomer())).status_code == 200
    await pipeline.drain()
    feed = await notifications(client, world)
    approved = [n for n in feed["data"] if n["event_type"] == "CONSENT_APPROVED"]
    assert [n["read"] for n in approved] == [True]  # kept in the record, never unread
    async with services.db.transaction(RlsContext(Surface.PARTNER, world.org)) as s:
        templates = {d.template for d in (await s.execute(select(Delivery))).scalars()}
    assert "notify_consent_approved" not in templates
    assert "notify_new_device" in templates  # security email, sent regardless


async def test_revocation_is_pushed_and_notified(
    client: Client, customer_client: Client, world: World, services: Services, pipeline: Any
) -> None:
    await snapshot(services, pipeline, world)
    consent = await ask(client, world)
    assert (await approve(customer_client, world, consent["id"], ReferenceCustomer())).status_code == 200
    await pipeline.drain()
    pubsub = services.redis.pubsub()  # type: ignore[union-attr]
    await pubsub.subscribe(channel(uuid.UUID(str(decode_id(Prefix.USER, world.advisor.user_id)))))
    await pubsub.get_message(timeout=0.2)  # subscription confirmation
    [grant] = (await client.get("/api/v1/partner/permissions/mine", headers=world.advisor.h)).json()["data"]
    r = await customer_client.post(
        f"/api/v1/app/partner-permissions/{grant['id']}/revoke", headers=world.customer, json={}
    )
    assert r.status_code == 200
    await pipeline.drain()
    pushed = []
    for _ in range(10):
        m = await pubsub.get_message(ignore_subscribe_messages=True, timeout=0.2)
        if m:
            pushed.append(json.loads(m["data"]))
    await pubsub.aclose()
    revoked = [p for p in pushed if p["type"] == "access.revoked"]
    assert revoked
    assert revoked[0]["permission_ids"] == [grant["id"]]
    assert revoked[0]["share_ids"]
    assert any(n["event_type"] == "ACCESS_REVOKED" for n in (await notifications(client, world))["data"])


async def test_task_due_and_overdue_once_each(
    client: Client, world: World, pipeline: Any, services: Services
) -> None:
    task = (
        await client.post(
            "/api/v1/partner/tasks",
            headers=world.advisor.h,
            json=task_body(world, due_at=(utcnow() + timedelta(hours=3)).isoformat()),
        )
    ).json()
    for _ in range(2):
        async with pipeline.db.transaction(RlsContext(Surface.PARTNER, None)) as s:
            await pipeline.notifications.tasks_due(s)
    async with services.db.transaction(RlsContext(Surface.PARTNER, world.org)) as s:
        await s.execute(
            text("UPDATE partner_tasks SET due_at = now() - interval '1 hour' WHERE id = :id"),
            {"id": decode_id(Prefix.TASK, task["id"])},
        )
    for _ in range(2):
        async with pipeline.db.transaction(RlsContext(Surface.PARTNER, None)) as s:
            await pipeline.notifications.tasks_due(s)
    kinds = [n["event_type"] for n in (await notifications(client, world))["data"]]
    assert sorted(kinds) == ["TASK_DUE", "TASK_OVERDUE"]
    assert all(n["deep_link"] == f"/tasks/{task['id']}" for n in (await notifications(client, world))["data"])


async def test_email_retries_with_backoff_then_fails(
    client: Client, customer_client: Client, world: World, services: Services, pipeline: Any
) -> None:
    class Broken:
        async def send(self, message: Any) -> None:
            raise ConnectionError("smtp down")

    await snapshot(services, pipeline, world)
    consent = await ask(client, world)
    assert (await approve(customer_client, world, consent["id"], ReferenceCustomer())).status_code == 200
    await pipeline.drain()
    pipeline.notifications.email = Broken()
    for attempt in range(1, 7):
        async with pipeline.db.transaction(RlsContext(Surface.PARTNER, None)) as s:
            await pipeline.notifications.deliver(s)
        async with services.db.transaction(RlsContext(Surface.PARTNER, world.org)) as s:
            await s.execute(
                text(
                    "UPDATE partner_notification_deliveries SET next_attempt_at = now() WHERE status = 'PENDING'"
                )
            )
            rows = (
                (await s.execute(select(Delivery).where(Delivery.template == "notify_consent_approved")))
                .scalars()
                .all()
            )
        assert {d.attempts for d in rows} == {attempt}
    assert {(d.status, d.last_error) for d in rows} == {("FAILED", "ConnectionError")}


# ================================================================ live events (T-107)


class _Svc:
    def __init__(self, redis: Any, alive: bool = True) -> None:
        self.redis = redis
        self.alive = alive
        self.identity = self

    async def session_alive(self, ctx: Any) -> bool:
        return self.alive


async def _collect(gen: Any, until: str | None = None, limit_s: float = 2.0) -> list[bytes]:
    frames: list[bytes] = []

    async def run() -> None:
        async for frame in gen:
            frames.append(frame)
            if until and until.encode() in frame:
                return

    await asyncio.wait_for(run(), timeout=limit_s)
    return frames


async def test_stream_delivers_own_channel_with_heartbeats(redis: Any, world: World) -> None:
    ctx: Any = type("Ctx", (), {"user_id": uuid.uuid4()})()
    gen = stream_events(_Svc(redis), ctx, heartbeat_s=0.05, revalidate_s=10, max_s=1.5)

    async def publish() -> None:
        await asyncio.sleep(0.3)
        await redis.publish(channel(uuid.uuid4()), json.dumps({"type": "notification", "title": "not yours"}))
        await redis.publish(channel(ctx.user_id), json.dumps({"type": "notification", "title": "yours"}))

    task = asyncio.create_task(publish())
    frames = await _collect(gen, until="yours")
    await task
    joined = b"".join(frames)
    assert b": ping" in joined
    assert b'"title":"yours"' in joined
    assert b"not yours" not in joined


async def test_stream_closes_when_the_session_ends(redis: Any) -> None:
    ctx: Any = type("Ctx", (), {"user_id": uuid.uuid4()})()
    frames = await _collect(
        stream_events(_Svc(redis, alive=False), ctx, heartbeat_s=10, revalidate_s=0.1, max_s=5)
    )
    assert b"event: session.revoked" in frames[-1]


async def test_stream_endpoint(client: Client, world: World, services: Services) -> None:
    r = await client.get("/api/v1/partner/events/stream", headers=world.advisor.h)
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/event-stream")
    assert r.headers["cache-control"] == "no-store"
    assert r.text.startswith("retry: 5000")
    services.redis = None
    r = await client.get("/api/v1/partner/events/stream", headers=world.advisor.h)
    assert r.status_code == 503  # the client polls instead


# ================================================================ dashboard and next-best action (T-108, T-109)


async def test_dashboard_counts_within_visibility(
    client: Client, customer_client: Client, world: World, services: Services, pipeline: Any
) -> None:
    await snapshot(services, pipeline, world, overall=40)
    await client.post(
        "/api/v1/partner/tasks",
        headers=world.advisor.h,
        json=task_body(world, due_at=(utcnow() + timedelta(minutes=30)).isoformat()),
    )
    await ask(client, world)  # pending consent
    await pipeline.drain()
    async with services.db.transaction(RlsContext(Surface.PARTNER, world.org)) as s:
        await s.execute(
            text("DELETE FROM partner_readiness_history")
        )  # history from the seed is not "this month"
    dash = (await client.get("/api/v1/partner/dashboard", headers=world.advisor.h)).json()
    c = dash["counters"]
    assert c["active_clients"] == 1
    assert c["assigned_families"] == 1
    assert c["tasks_due_7d"] == 1
    assert c["awaiting_customer_approval"] == 1
    assert c["expiring_permissions_7d"] == 0  # explicit zero
    assert c["pending_invitations"] == 0
    assert "revenue_this_month_minor" not in c
    lists = dash["lists"]
    assert [t["title"] for t in lists["todays_follow_ups"]] == ["Call about nominee details"]
    assert lists["families_needing_attention"][0]["reason_code"] == "LOW_READINESS"
    actions = lists["next_best_actions"]
    assert actions[0]["family_id"] == world.link
    assert actions[0]["cta"]["route"].startswith(f"/families/{world.link}")
    assert dash["freshness_s"] == 0
    again = (await client.get("/api/v1/partner/dashboard", headers=world.advisor.h)).json()
    assert again["generated_at"] == dash["generated_at"]  # served from the 60 s cache


async def test_dashboard_for_a_user_who_sees_nothing(
    client: Client, world: World, services: Services
) -> None:
    viewer = await create_user(
        services, world.org, email="view@rao.in", roles=(("VIEWER", "ASSIGNED", None),)
    )
    h = bearer(await login(client, viewer))
    dash = (await client.get("/api/v1/partner/dashboard", headers=h)).json()
    c = dash["counters"]
    assert c["active_clients"] == 0  # visible to them: explicit zeros (REQ-DASH-006)
    assert c["tasks_due_7d"] == 0
    for omitted in ("awaiting_customer_approval", "expiring_permissions_7d", "pending_invitations"):
        assert omitted not in c  # no capability: omitted, not zeroed (REQ-DASH-002)
    assert "recently_shared_documents" not in dash["lists"]
    assert all(v == [] for v in dash["lists"].values())


async def test_counters_follow_grants_and_rules(
    client: Client, customer_client: Client, world: World, services: Services, pipeline: Any
) -> None:
    await snapshot(services, pipeline, world, overall=80)
    consent = await ask(client, world, duration_type="24H")
    assert (await approve(customer_client, world, consent["id"], ReferenceCustomer())).status_code == 200
    await pipeline.drain()
    async with services.db.transaction(RlsContext(Surface.PARTNER, world.org)) as s:
        row = (
            await s.execute(
                text(
                    "SELECT active_grants, expiring_grants, permission_status, next_action_code FROM partner_family_snapshots"
                )
            )
        ).one()
    assert tuple(row) == (1, 1, "ACTIVE_EXPIRING", "REVIEW_EXPIRING_ACCESS")
    async with pipeline.db.transaction(RlsContext(Surface.PARTNER, None)) as s:
        assert await counters.refresh_all(s) == 1


async def test_admin_publishes_rule_versions(admin_client: Client, admin_idp: AdminIdP) -> None:
    url = "/api/v1/admin/partners/nba-rules"
    [v1] = (await admin_client.get(url, headers=admin_idp.headers())).json()
    assert (v1["version"], v1["status"]) == (1, "ACTIVE")
    rules = [
        {
            "code": "CALL_FAMILY",
            "label": "Call the family",
            "priority": 1,
            "when": {"any": [{"field": "readiness_overall", "op": "lt", "value": 30}]},
            "route": "/families/{family_id}",
        }
    ]
    refused = await admin_client.post(url, headers=admin_idp.headers(), json={"rules": rules})
    assert refused.status_code == 403  # reviewers cannot change configuration
    compliance = admin_idp.headers("PARTNER_COMPLIANCE")
    bad = [{**rules[0], "when": {"all": [{"field": "vault.secret", "op": "eq", "value": 1}]}}]
    r = await admin_client.post(url, headers=compliance, json={"rules": bad})
    assert r.status_code == 422  # only snapshot fields exist to reference
    r = await admin_client.post(url, headers=compliance, json={"rules": rules})
    assert r.status_code == 201, r.text
    assert r.json()["version"] == 2
    statuses = [(v["version"], v["status"]) for v in (await admin_client.get(url, headers=compliance)).json()]
    assert statuses == [(2, "ACTIVE"), (1, "RETIRED")]
