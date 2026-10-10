"""M6 offboarding, termination, audit, access log, retention and DSR (T-125 – T-129)."""

from __future__ import annotations

import importlib.util
import json
import sys
import uuid
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Any

import asyncpg
import pytest
from sqlalchemy import select, text

from app.bootstrap import Services
from app.core.clock import utcnow
from app.core.config import Surface
from app.core.db import RlsContext
from app.core.ids import Prefix, decode_id, encode_id
from app.core.storage import BucketClass
from app.modules.families.models import FamilyAssignment
from app.modules.grants.models import Grant
from app.modules.keys.models import UserKey
from app.modules.organisations.termination import TerminationService
from app.modules.team.models import PartnerUser
from tests.support.auth import CustomerIdP, bearer, login
from tests.support.factories import SeedUser, create_org, create_user
from tests.support.sharing import Client, World, approve, ask, fetch, make_world
from tests.support.zk_client import ReferenceCustomer

pytestmark = pytest.mark.usefixtures("clean_db")


@dataclass
class Team:
    world: World
    owner: SeedUser
    owner_h: dict[str, str]
    peer: SeedUser  # an advisor who can take over

    @property
    def org(self) -> uuid.UUID:
        return self.world.org

    @property
    def leaver_id(self) -> str:
        return self.world.advisor.user_id


@pytest.fixture
async def team(client: Client, services: Services, customer_idp: CustomerIdP) -> Team:
    world = await make_world(client, services, customer_idp)
    owner = await create_user(
        services, world.org, email="owner@rao.in", roles=(("PARTNER_OWNER", "ORG", None),)
    )
    peer = await create_user(services, world.org, email="peer@rao.in", roles=(("ADVISOR", "ASSIGNED", None),))
    return Team(world, owner, bearer(await login(client, owner)), peer)


def offboard_url(t: Team, user_id: str | None = None) -> str:
    return f"/api/v1/partner/team/{user_id or t.leaver_id}/offboard"


def plan(t: Team, *, tasks: list[str] = (), to: str | None = None) -> dict[str, Any]:  # type: ignore[assignment]
    to = to or encode_id(Prefix.USER, t.peer.id)
    return {
        "reassignments": {
            "families": [{"family_link_id": t.world.link, "to_user_id": to}],
            "tasks": [{"task_id": x, "to_user_id": to} for x in tasks],
        },
        "reason": "LEFT_FIRM",
    }


async def make_task(client: Client, t: Team) -> str:
    r = await client.post(
        "/api/v1/partner/tasks",
        headers=t.world.advisor.h,
        json={
            "title": "Call",
            "owner": {"type": "PARTNER_USER", "id": t.leaver_id},
            "family_id": t.world.link,
            "due_at": (utcnow() + timedelta(days=2)).isoformat(),
        },
    )
    assert r.status_code == 201, r.text
    return str(r.json()["id"])


# ================================================================ offboarding (T-125)


async def test_incomplete_reassignment_is_blocked_and_changes_nothing(
    client: Client, services: Services, team: Team
) -> None:
    task = await make_task(client, team)
    r = await client.post(offboard_url(team), headers=team.owner_h, json={"reassignments": {}})
    assert r.status_code == 202, r.text
    body = r.json()
    assert body["status"] == "BLOCKED"
    assert body["offboarding_id"] is None
    assert {(u["type"], u["id"], u["reason"]) for u in body["unresolved"]} == {
        ("FAMILY", team.world.link, "NOT_REASSIGNED"),
        ("TASK", task, "NOT_REASSIGNED"),
    }
    # A receiver who cannot take the work (the leaver themselves) is not accepted either.
    r = await client.post(
        offboard_url(team), headers=team.owner_h, json=plan(team, tasks=[task], to=team.leaver_id)
    )
    assert {u["reason"] for u in r.json()["unresolved"]} == {"INVALID_RECEIVER"}
    me = await client.get("/api/v1/partner/me", headers=team.world.advisor.h)
    assert me.status_code == 200  # still signed in: nothing happened


async def test_offboarding_revokes_everything_and_hands_work_over(
    client: Client,
    customer_client: Client,
    services: Services,
    pipeline: Any,
    team: Team,
) -> None:
    consent = await ask(client, team.world)
    assert (await approve(customer_client, team.world, consent["id"], ReferenceCustomer())).status_code == 200
    task = await make_task(client, team)
    r = await client.post(offboard_url(team), headers=team.owner_h, json=plan(team, tasks=[task]))
    assert r.status_code == 202, r.text
    body = r.json()
    assert body["status"] == "COMPLETED"
    assert body["offboarding_id"].startswith("aud_")
    assert body["follow_up"] == [
        {"family_id": team.world.link, "replacement_user_id": encode_id(Prefix.USER, team.peer.id)}
    ]
    # The leaver's token fails at once.
    me = await client.get("/api/v1/partner/me", headers=team.world.advisor.h)
    assert me.status_code == 401
    leaver = decode_id(Prefix.USER, team.leaver_id)
    async with services.db.transaction(RlsContext(Surface.PARTNER, team.org)) as s:
        user = (await s.execute(select(PartnerUser).where(PartnerUser.id == leaver))).scalar_one()
        assert (user.status, user.offboarded_at is not None, user.full_name) == ("OFFBOARDED", True, "Adv")
        keys = (await s.execute(select(UserKey.status).where(UserKey.user_id == leaver))).scalars().all()
        assert set(keys) == {"REVOKED"}
        grants = (await s.execute(select(Grant).where(Grant.recipient_user_id == leaver))).scalars().all()
        assert grants
        assert all(g.revoked_reason == "OFFBOARDED" for g in grants)
        owners = (
            (
                await s.execute(
                    select(FamilyAssignment.user_id).where(
                        FamilyAssignment.family_link_id == decode_id(Prefix.FAMILY_LINK, team.world.link),
                        FamilyAssignment.ended_at.is_(None),
                    )
                )
            )
            .scalars()
            .all()
        )
        assert owners == [team.peer.id]
        assert (
            await s.execute(
                text("SELECT owner_ref FROM partner_tasks WHERE id = :id"),
                {"id": decode_id(Prefix.TASK, task)},
            )
        ).scalar_one() == team.peer.id
        # The audit history is kept.
        assert (
            await s.execute(
                text("SELECT count(*) FROM partner_audit_events WHERE event_type = 'user.offboarded'")
            )
        ).scalar_one() == 1
    await pipeline.drain()
    core: Any = services.core
    assert (team.world.family_id, "PARTNER_ACCESS_WITHDRAWN", {}) in core.notifications
    # Offboarding is final.
    again = await client.post(offboard_url(team), headers=team.owner_h, json=plan(team))
    assert again.json()["code"] == "CONFLICT_STATE"


async def test_owners_are_protected(client: Client, services: Services, team: Team) -> None:
    me = encode_id(Prefix.USER, team.owner.id)
    own = await client.post(offboard_url(team, me), headers=team.owner_h, json={"reassignments": {}})
    assert own.json()["code"] == "CONFLICT_STATE"  # nobody offboards themselves (or the last Owner)
    admin = await create_user(
        services, team.org, email="admin@rao.in", roles=(("PARTNER_ADMIN", "ORG", None),)
    )
    h = bearer(await login(client, admin))
    r = await client.post(offboard_url(team, me), headers=h, json={"reassignments": {}})
    assert r.json()["code"] == "AUTHZ_FORBIDDEN"  # only an Owner offboards an Owner
    stranger = encode_id(Prefix.USER, uuid.uuid4())
    assert (await client.post(offboard_url(team, stranger), headers=team.owner_h, json={})).status_code == 404


# ================================================================ termination (T-126)


async def test_termination_ends_everything_but_the_audit_export(
    client: Client,
    customer_client: Client,
    admin_client: Client,
    admin_idp: Any,
    services: Services,
    pipeline: Any,
    team: Team,
) -> None:
    consent = await ask(client, team.world)
    assert (await approve(customer_client, team.world, consent["id"], ReferenceCustomer())).status_code == 200
    org_id = encode_id(Prefix.ORGANISATION, team.org)
    r = await admin_client.post(
        f"/api/v1/admin/partners/organisations/{org_id}/terminate",
        headers=admin_idp.headers("PARTNER_COMPLIANCE"),
        json={"reason_code": "CONTRACT_BREACH", "reason": "Breach of the partner agreement"},
    )
    assert r.status_code == 200, r.text
    await pipeline.drain()
    # The advisor is disabled and signed out; the Owner may only export the audit trail.
    assert (await client.get("/api/v1/partner/me", headers=team.world.advisor.h)).status_code == 401
    for path in ("/api/v1/partner/families", "/api/v1/partner/team", "/api/v1/partner/dashboard"):
        denied = await client.get(path, headers=team.owner_h)
        assert denied.json()["code"] == "ORG_NOT_ACTIVE", path
    async with services.db.transaction(RlsContext(Surface.PARTNER, team.org)) as s:
        links = (await s.execute(text("SELECT status, ended_reason FROM partner_family_links"))).all()
        assert [tuple(x) for x in links] == [("ENDED", "ORG_TERMINATED")]
        statuses = dict((await s.execute(text("SELECT email, status FROM partner_users"))).tuples().all())
        assert statuses == {"adv@rao.in": "DISABLED", "owner@rao.in": "ACTIVE", "peer@rao.in": "DISABLED"}
        active_grants = (
            await s.execute(text("SELECT count(*) FROM partner_permissions WHERE revoked_at IS NULL"))
        ).scalar_one()
        assert active_grants == 0
    report = await admin_client.get(
        f"/api/v1/admin/partners/organisations/{org_id}/termination", headers=admin_idp.headers()
    )
    body = report.json()
    assert body["report"]["links_ended"] == 1
    assert body["report"]["users_disabled"] == 2
    assert body["completed_at"] is None
    compliance = admin_idp.headers("PARTNER_COMPLIANCE")
    for item in body["checklist"]:
        done = await admin_client.patch(
            f"/api/v1/admin/partners/organisations/{org_id}/termination/checklist/{item['code']}",
            headers=compliance,
            json={"done": True},
        )
        assert done.status_code == 200, done.text
    assert done.json()["completed_at"] is not None
    # Re-delivering the event changes nothing.
    async with pipeline.db.transaction(RlsContext(Surface.PARTNER, team.org)) as s:
        again = await TerminationService(services.audit).apply(s, team.org)
    assert again["links_ended"] == 0


# ================================================================ audit (T-127, T-128)


async def shared_and_opened(client: Client, customer_client: Client, t: Team) -> str:
    consent = await ask(client, t.world)
    assert (await approve(customer_client, t.world, consent["id"], ReferenceCustomer())).status_code == 200
    [shared] = (await client.get("/api/v1/partner/documents/shared", headers=t.world.advisor.h)).json()[
        "data"
    ]
    meta, key = await fetch(client, t.world.advisor, shared["share_id"])
    assert (meta.status_code, key.status_code) == (200, 200)
    return str(shared["share_id"])


async def test_audit_search_is_scoped_and_minimal(
    client: Client, customer_client: Client, services: Services, team: Team
) -> None:
    await shared_and_opened(client, customer_client, team)
    url = "/api/v1/partner/audit"
    body = (await client.get(url, headers=team.owner_h, params={"action": "share."})).json()
    events = {r["event_type"] for r in body["data"]}
    assert {"share.metadata_read", "share.key_released"} <= events
    row = next(r for r in body["data"] if r["event_type"] == "share.key_released")
    assert (row["actor"]["type"], row["actor"]["id"], row["actor"]["name"]) == (
        "PARTNER_USER",
        team.leaver_id,
        "Adv",
    )
    assert row["purpose_code"] == "READINESS_REVIEW"
    assert row["family"]["id"] == team.world.link
    assert row["permission_id"].startswith("pgr_")
    assert set(row) == {
        "event_id", "occurred_at", "event_type", "actor", "family", "object", "action",
        "purpose_code", "permission_id", "result", "request_id", "ip_prefix",
    }  # fmt: skip
    # Filters: by actor and result, and paging.
    by_actor = (await client.get(url, headers=team.owner_h, params={"actor_id": team.leaver_id})).json()[
        "data"
    ]
    assert by_actor
    assert {r["actor"]["id"] for r in by_actor} == {team.leaver_id}
    page = (await client.get(url, headers=team.owner_h, params={"limit": 2})).json()
    assert page["page"]["has_more"] is True
    nxt = (
        await client.get(
            url, headers=team.owner_h, params={"limit": 2, "cursor": page["page"]["next_cursor"]}
        )
    ).json()
    assert {r["event_id"] for r in nxt["data"]}.isdisjoint({r["event_id"] for r in page["data"]})
    denied = (await client.get(url, headers=team.owner_h, params={"result": "DENIED"})).json()["data"]
    assert all(r["result"] == "DENIED" for r in denied)
    # Advisors cannot read the audit trail.
    assert (await client.get(url, headers=team.world.advisor.h)).json()["code"] == "AUTHZ_FORBIDDEN"
    # Another organisation sees none of it.
    other_org = await create_org(services, name="Other LLP")
    other = await create_user(
        services, other_org, email="o@other.in", roles=(("PARTNER_OWNER", "ORG", None),)
    )
    theirs = (await client.get(url, headers=bearer(await login(client, other)))).json()["data"]
    assert {r["event_id"] for r in theirs}.isdisjoint({r["event_id"] for r in body["data"]})
    assert all(r["actor"]["id"] == encode_id(Prefix.USER, other.id) for r in theirs)  # only their own logins


async def test_audit_export_is_watermarked_and_only_for_the_requester(
    client: Client, services: Services, pipeline: Any, team: Team
) -> None:
    await make_task(client, team)  # a task.created audit event to export
    r = await client.post("/api/v1/partner/audit/exports", headers=team.owner_h, json={"action": "task."})
    assert r.status_code == 202, r.text
    export = r.json()
    assert export["status"] == "PENDING"
    await pipeline.drain()
    url = f"/api/v1/partner/audit/exports/{export['id']}"
    ready = (await client.get(url, headers=team.owner_h)).json()
    assert ready["status"] == "READY"
    assert ready["download_url"].endswith("?ttl=900")  # 15 minutes
    store: Any = services.store
    [(_, data)] = [(k, v) for (b, k), v in store.objects.items() if k.endswith(".csv")]
    text_ = data.decode()
    assert f"# Exported by Owner ({encode_id(Prefix.USER, team.owner.id)}) of Rao & Co" in text_
    assert "ip_enc" not in text_
    rows = [line for line in text_.splitlines()[4:] if line]
    assert rows
    assert all(",task." in line for line in rows)  # only the filtered action
    # Another Owner of the same organisation cannot download it.
    second = await create_user(
        services, team.org, email="owner2@rao.in", roles=(("PARTNER_OWNER", "ORG", None),)
    )
    assert (await client.get(url, headers=bearer(await login(client, second)))).status_code == 404


async def test_seals_chain_and_detect_tampering(
    client: Client, customer_client: Client, pg: Any, pipeline: Any, services: Services, team: Team
) -> None:
    await shared_and_opened(client, customer_client, team)
    later = utcnow() + timedelta(minutes=20)
    async with pipeline.db.transaction(RlsContext(Surface.PARTNER, None)) as s:
        sealed = await pipeline.sealer.seal_due(s, now=later)
    assert sealed >= 1
    async with pipeline.db.transaction(RlsContext(Surface.PARTNER, None)) as s:
        assert await pipeline.sealer.seal_due(s, now=later) == 0  # nothing new to seal
        assert await pipeline.sealer.verify(s) == []
    store: Any = services.store
    worm = [k for (b, k) in store.objects if k.startswith("audit-seals/")]
    assert len(worm) >= 1
    with pytest.raises(PermissionError):
        await store.delete(BucketClass.AUDIT_WORM, worm[0])  # Object Lock
    # A superuser edits one audit row: the verifier notices.
    conn = await asyncpg.connect(pg.dsn(pg.admin_user))
    try:
        await conn.execute(
            "UPDATE partner_audit_events SET result = 'DENIED' "
            "WHERE id = (SELECT id FROM partner_audit_events WHERE event_type = 'share.key_released' LIMIT 1)"
        )
    finally:
        await conn.close()
    async with pipeline.db.transaction(RlsContext(Surface.PARTNER, None)) as s:
        assert await pipeline.sealer.verify(s) != []


async def test_families_see_every_partner_access(
    client: Client, customer_client: Client, customer_idp: CustomerIdP, team: Team
) -> None:
    await shared_and_opened(client, customer_client, team)
    body = (await customer_client.get("/api/v1/app/partner-access-log", headers=team.world.customer)).json()
    actions = {r["action"]: r for r in body["data"]}
    opened = actions["share.key_released"]
    assert opened["action_label"] == "Opened a shared item"
    assert opened["partner_user_name"] == "Adv"
    assert opened["organisation"]["display_name"] == "Rao & Co"
    assert opened["scope_label"]
    assert opened["purpose_code"] == "READINESS_REVIEW"
    assert "consent.requested" in actions
    for row in body["data"]:
        assert not {"ip_prefix", "device_id", "session_id", "request_id"} & set(row)
    # Another family sees nothing of this one; no session sees nothing at all.
    other = await customer_client.get(
        "/api/v1/app/partner-access-log", headers=customer_idp.headers(uuid.uuid4())
    )
    assert other.json()["data"] == []
    assert (await customer_client.get("/api/v1/app/partner-access-log")).status_code == 401


# ================================================================ retention and DSR (T-129)


async def superuser(pg: Any) -> Any:
    return await asyncpg.connect(pg.dsn(pg.admin_user))


async def test_retention_purges_old_data_and_audits_counts(
    pg: Any, pipeline: Any, services: Services, team: Team
) -> None:
    # Older partitions, created as the migrator (the owner of every partition in real life).
    migrator = await asyncpg.connect(pg.dsn("partner_migrator"))
    try:
        await migrator.execute("SELECT tj_ensure_monthly_partitions('partner_referral_events', 6, 1)")
        await migrator.execute("SELECT tj_ensure_monthly_partitions('partner_notifications', 15, 1)")
    finally:
        await migrator.close()
    conn = await superuser(pg)
    try:
        code = await conn.fetchval(
            "INSERT INTO partner_referral_codes (id, org_id, code, kind, label) "
            "VALUES (gen_random_uuid(), $1, 'ABCD2345', 'DEFAULT', 'Default') RETURNING id",
            team.org,
        )
        for days in (120, 100, 10):  # two old clicks, one recent
            await conn.execute(
                "INSERT INTO partner_referral_events (id, org_id, code_id, type, occurred_at, visitor_hash, bot_score) "
                "VALUES (gen_random_uuid(), $1, $2, 'CLICK', now() - make_interval(days => $3), $4, 90)",
                team.org, code, days, "a" * 64,
            )  # fmt: skip
        await conn.execute(
            "INSERT INTO partner_notifications (id, org_id, user_id, event_type, title, body_safe, deep_link, created_at) "
            "VALUES (gen_random_uuid(), $1, $2, 'TASK_DUE', 'Old', 'Old', '/tasks', now() - interval '14 months')",
            team.org, team.owner.id,
        )  # fmt: skip
        await conn.execute(
            "UPDATE partner_family_links SET status = 'ENDED', ended_at = now() - interval '100 days', "
            "invitation_display_name = 'Mehta Family' WHERE org_id = $1",
            team.org,
        )
    finally:
        await conn.close()
    async with pipeline.db.transaction(RlsContext(Surface.PARTNER, None)) as s:
        counts = await pipeline.retention.run(s)
    assert counts["REFERRAL_CLICKS"] == 2
    assert counts["NOTIFICATIONS"] == 1
    assert counts["INVITATION_CONTACTS"] == 1
    conn = await superuser(pg)
    try:
        assert await conn.fetchval("SELECT count(*) FROM partner_referral_events WHERE type = 'CLICK'") == 1
        assert (
            await conn.fetchval("SELECT sum(clicks) FROM partner_referral_click_daily") == 2
        )  # kept as counts
        assert await conn.fetchval("SELECT invitation_display_name FROM partner_family_links") is None
        details = await conn.fetchval(
            "SELECT details FROM partner_audit_events WHERE event_type = 'privacy.retention_run'"
        )
        assert '"REFERRAL_CLICKS": 2' in details  # counts only
    finally:
        await conn.close()


async def test_the_purge_function_refuses_recent_cutoffs(pipeline: Any) -> None:
    from sqlalchemy.exc import DBAPIError  # noqa: PLC0415

    with pytest.raises(DBAPIError, match="inside the retention period"):
        async with pipeline.db.transaction(RlsContext(Surface.PARTNER, None)) as s:
            await s.execute(text("SELECT tj_retention_purge('NOTIFICATIONS', now() - interval '1 day')"))
    # And the worker cannot delete the rows itself.
    with pytest.raises(DBAPIError, match="permission denied"):
        async with pipeline.db.transaction(RlsContext(Surface.PARTNER, None)) as s:
            await s.execute(text("DELETE FROM partner_notifications"))


async def test_dsr_corrects_and_deletes_invitation_details(
    admin_client: Client, admin_idp: Any, pg: Any, team: Team
) -> None:
    url = "/api/v1/admin/partners/dsr-requests"
    body = {
        "org_id": encode_id(Prefix.ORGANISATION, team.org),
        "family_link_id": team.world.link,
        "kind": "CORRECTION",
        "subject": "INVITATION_NAME",
    }
    assert (await admin_client.post(url, headers=admin_idp.headers(), json=body)).status_code == 403
    compliance = admin_idp.headers("PARTNER_COMPLIANCE")
    made = await admin_client.post(url, headers=compliance, json=body)
    assert made.status_code == 201, made.text
    dsr = made.json()
    assert (dsr["status"], dsr["overdue"]) == ("RECEIVED", False)
    done_url = f"{url}/{dsr['id']}/complete"
    missing = await admin_client.post(
        done_url, headers=compliance, json={"outcome": "COMPLETED", "resolution": "Fixed the name"}
    )
    assert missing.status_code == 422  # a correction needs the corrected value
    fixed = await admin_client.post(
        done_url,
        headers=compliance,
        json={
            "outcome": "COMPLETED",
            "resolution": "Fixed the name",
            "corrected_name": "Mehta Family (Pune)",
        },
    )
    assert fixed.json()["status"] == "COMPLETED", fixed.text
    assert (
        await admin_client.post(
            done_url, headers=compliance, json={"outcome": "REJECTED", "resolution": "x" * 5}
        )
    ).status_code == 409
    deletion = await admin_client.post(
        url, headers=compliance, json={**body, "kind": "DELETION", "subject": "INVITATION_CONTACT"}
    )
    gone = await admin_client.post(
        f"{url}/{deletion.json()['id']}/complete",
        headers=compliance,
        json={"outcome": "COMPLETED", "resolution": "Contact deleted at the family's request"},
    )
    assert gone.json()["status"] == "COMPLETED", gone.text
    conn = await superuser(pg)
    try:
        row = await conn.fetchrow(
            "SELECT invitation_display_name, invitation_contact_enc, invitation_contact_bidx FROM partner_family_links"
        )
        assert row["invitation_display_name"] == "Mehta Family (Pune)"
        assert row["invitation_contact_enc"] is None
        assert row["invitation_contact_bidx"] is None
        audited = await conn.fetch(
            "SELECT event_type FROM partner_audit_events WHERE object_type = 'dsr_request' ORDER BY occurred_at"
        )
        assert [r["event_type"] for r in audited] == [
            "privacy.dsr_received", "privacy.dsr_completed", "privacy.dsr_received", "privacy.dsr_completed",
        ]  # fmt: skip
    finally:
        await conn.close()
    listed = (await admin_client.get(url, headers=compliance, params={"status": "COMPLETED"})).json()
    assert len(listed) == 2


def _dr_verify() -> Any:
    path = Path(__file__).resolve().parents[2] / "scripts" / "dr_verify.py"
    spec = importlib.util.spec_from_file_location("dr_verify", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["dr_verify"] = module  # dataclasses resolve their module through sys.modules
    spec.loader.exec_module(module)
    return module


async def test_dr_verification_checks_seals_worm_copy_and_rpo(
    client: Client, customer_client: Client, pipeline: Any, services: Services, team: Team
) -> None:
    dr = _dr_verify()
    await shared_and_opened(client, customer_client, team)
    async with pipeline.db.transaction(RlsContext(Surface.PARTNER, None)) as s:
        assert await pipeline.sealer.seal_due(s, now=utcnow() + timedelta(minutes=20)) >= 1

    report = await dr.verify_restore(pipeline.db, services.store, failure_at=utcnow() + timedelta(minutes=1))
    assert report.ok, report
    assert report.seal_mismatches == []
    assert report.worm_matches_last_seal
    assert report.rpo_seconds is not None
    assert report.rpo_seconds < 120

    # The primary failed ten minutes after the last commit that reached the copy: RPO missed.
    late = await dr.verify_restore(pipeline.db, services.store, failure_at=utcnow() + timedelta(minutes=10))
    assert not late.rpo_within_objective
    assert not late.ok

    # The database and the WORM bucket disagree about the newest seal: not trusted.
    store: Any = services.store
    where = max((w for w in store.objects if w[1].startswith("audit-seals/")), key=lambda w: w[1])
    copy = json.loads(store.objects[where])
    store.objects[where] = json.dumps({**copy, "seal_hash": "00" * 32}).encode()
    forged = await dr.verify_restore(pipeline.db, services.store, failure_at=utcnow())
    assert not forged.worm_matches_last_seal
    assert not forged.ok
