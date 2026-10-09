"""Work counters and next-best action on the family snapshot (T-108, T-109).

The snapshot's work fields (open tasks and requests, active and expiring grants, permission
status) are recomputed by the worker whenever a task, request, consent or grant of that family
changes, and hourly for time-based changes (a grant entering its last 7 days). The next-best
action is then re-evaluated from the snapshot alone (PRIN-11).
"""

from __future__ import annotations

import uuid
from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import utcnow
from app.core.consumer import Consumer
from app.core.db import use_org, use_system
from app.core.events import Event
from app.modules.consents.models import ConsentRequest, ConsentStatus
from app.modules.dashboard import nba
from app.modules.families.models import FamilyLink, FamilySnapshot, LinkStatus
from app.modules.grants.evaluate import active_now
from app.modules.grants.models import Grant
from app.modules.requests.models import InformationRequest, RequestStatus
from app.modules.tasks.models import Task, TaskStatus

REFRESH_JOB = "dashboard.refresh_counters"
EXPIRING = timedelta(days=7)


async def refresh_counters(s: AsyncSession, link_id: uuid.UUID) -> None:
    """Recompute one link's work counters and next action (organisation context set)."""
    snap = (
        await s.execute(
            select(FamilySnapshot).where(FamilySnapshot.family_link_id == link_id).with_for_update()
        )
    ).scalar_one_or_none()
    link = (await s.execute(select(FamilyLink).where(FamilyLink.id == link_id))).scalar_one_or_none()
    if snap is None or link is None or link.family_id is None:
        return
    now = utcnow()

    async def count(q: object) -> int:
        return int((await s.execute(q)).scalar_one())  # type: ignore[call-overload]

    snap.open_tasks = await count(
        select(func.count())
        .select_from(Task)
        .where(Task.family_link_id == link_id, Task.status.in_(TaskStatus.ACTIVE))
    )
    snap.open_requests = await count(
        select(func.count())
        .select_from(InformationRequest)
        .where(
            InformationRequest.family_link_id == link_id,
            InformationRequest.status.not_in((*RequestStatus.TERMINAL, RequestStatus.DRAFT)),
        )
    )
    live = (Grant.org_id == link.org_id, Grant.family_id == link.family_id, active_now())
    snap.active_grants = await count(select(func.count()).select_from(Grant).where(*live))
    snap.expiring_grants = await count(
        select(func.count()).select_from(Grant).where(*live, Grant.expires_at <= now + EXPIRING)
    )
    pending = await count(
        select(func.count())
        .select_from(ConsentRequest)
        .where(ConsentRequest.family_link_id == link_id, ConsentRequest.status == ConsentStatus.PENDING)
    )
    snap.permission_status = (
        "ACTIVE_EXPIRING"
        if snap.expiring_grants
        else "ACTIVE"
        if snap.active_grants
        else "PENDING"
        if pending
        else "NONE"
    )
    facts = {
        "readiness_overall": snap.readiness_overall,
        "missing_info_count": snap.missing_info_count,
        "onboarding_stage": snap.onboarding_stage,
        "open_requests": snap.open_requests,
        "open_tasks": snap.open_tasks,
        "active_grants": snap.active_grants,
        "expiring_grants": snap.expiring_grants,
        "permission_status": snap.permission_status,
        "days_since_interaction": (now - snap.last_interaction_at).days,
    }
    rule = nba.evaluate(await nba.active_rules(s), facts)
    snap.next_action_code = rule["code"] if rule else None
    snap.updated_at = now


async def _link_of(s: AsyncSession, event: Event) -> uuid.UUID | None:
    data = event.data
    if event.type.startswith("partner.task."):
        return uuid.UUID(str(data["family_link_id"])) if data.get("family_link_id") else None
    if event.type.startswith("partner.request."):
        return (
            await s.execute(
                select(InformationRequest.family_link_id).where(
                    InformationRequest.id == uuid.UUID(str(data["request_id"]))
                )
            )
        ).scalar_one_or_none()
    if event.type.startswith("partner.consent."):
        return (
            await s.execute(
                select(ConsentRequest.family_link_id).where(
                    ConsentRequest.id == uuid.UUID(str(data["consent_request_id"]))
                )
            )
        ).scalar_one_or_none()
    if event.type.startswith("partner.grant."):
        grant = (
            await s.execute(
                select(Grant.org_id, Grant.family_id).where(Grant.id == uuid.UUID(str(data["grant_id"])))
            )
        ).first()
        if grant is None:
            return None
        return (
            await s.execute(
                select(FamilyLink.id).where(FamilyLink.org_id == grant[0], FamilyLink.family_id == grant[1])
            )
        ).scalar_one_or_none()
    return None


async def refresh_all(s: AsyncSession) -> int:
    await use_system(s)
    rows = (
        await s.execute(
            select(FamilyLink.id, FamilyLink.org_id).where(
                FamilyLink.status.in_((LinkStatus.ACTIVE, LinkStatus.PAUSED))
            )
        )
    ).all()
    for link_id, org_id in rows:
        await use_org(s, org_id)
        await refresh_counters(s, link_id)
    return len(rows)


def consumers() -> list[Consumer]:
    async def on_change(event: Event, s: AsyncSession) -> None:
        link_id = await _link_of(s, event)
        if link_id is not None:
            await refresh_counters(s, link_id)

    async def on_job(event: Event, s: AsyncSession) -> None:
        if event.data.get("job") == REFRESH_JOB:
            await refresh_all(s)

    return [
        Consumer(f"dashboard.counters_{kind}", f"partner.{kind}.*", on_change)
        for kind in ("task", "request", "consent", "grant")
    ] + [Consumer("dashboard.counters_job", "system.job.due", on_job)]
