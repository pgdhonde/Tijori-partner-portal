"""Family snapshot projection (T-072, REQ-FAM-001, REQ-PERF-002, design §3.4).

``partner_family_snapshots`` holds, per organisation's link, the safe core metadata the family
list needs. It is written only by these consumers (as ``partner_worker``):

* ``partner.link.*``: a newly active link gets its snapshot; an ended link loses it.
* ``core.family.*`` and ``core.readiness.updated``: name a family, not an organisation, so the
  consumer reads the family's links across organisations in system context and updates each.

Facts are fetched from the core port (authoritative) rather than trusted from event payloads.
Older data never overwrites newer: profile versions and readiness ``computed_at`` are compared
first. Fields the family did not share in its summary scope are stored as NULL (REQ-FAM-004).
"""

from __future__ import annotations

import uuid
from typing import Any

from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import utcnow
from app.core.consumer import Consumer
from app.core.db import use_org, use_system
from app.core.events import Event
from app.core.ids import uuid7
from app.core.logging import get_logger
from app.modules.families.models import FamilyLink, FamilySnapshot, LinkStatus, ReadinessHistory
from app.ports.core_platform import CorePlatformPort, FamilyProfile, ReadinessSnapshot

log = get_logger(__name__)
LIVE = (LinkStatus.ACTIVE, LinkStatus.PAUSED)


def readiness_cache_key(family_id: uuid.UUID) -> str:
    return f"rdy:{family_id}"


def profile_fields(profile: FamilyProfile, scope: dict[str, Any]) -> dict[str, Any]:
    return {
        "display_name": profile.display_name,
        "primary_contact_name": profile.primary_contact_name if scope.get("primary_contact") else None,
        "members_count": profile.members_count if scope.get("members_count") else None,
        "plan_code": profile.plan_code if scope.get("plan") else None,
        "city": profile.city if scope.get("city") else None,
        "profile_version": profile.version,
    }


def readiness_fields(readiness: ReadinessSnapshot | None, scope: dict[str, Any]) -> dict[str, Any]:
    if readiness is None or not scope.get("readiness"):
        return {
            "readiness_overall": None,
            "readiness_sort": -1,
            "categories_completed": None,
            "missing_info_count": 0,
            "readiness_computed_at": readiness.computed_at if readiness else None,
        }
    return {
        "readiness_overall": readiness.overall,
        "readiness_sort": readiness.overall,
        "categories_completed": readiness.completed_categories,
        "missing_info_count": readiness.missing_count,
        "readiness_computed_at": readiness.computed_at,
    }


async def _refresh_counters(s: AsyncSession, link_id: uuid.UUID) -> None:
    """Work counters and next-best action depend on readiness too (T-109)."""
    from app.modules.dashboard.counters import refresh_counters  # noqa: PLC0415 - avoids an import cycle

    await s.flush()
    await refresh_counters(s, link_id)


class SnapshotProjector:
    def __init__(self, core: CorePlatformPort, redis: Redis | None = None) -> None:
        self.core = core
        self.redis = redis

    async def refresh_link(self, s: AsyncSession, link: FamilyLink) -> None:
        """Rebuild one link's snapshot from the core port (org context must already be set)."""
        if link.family_id is None or link.status not in LIVE:
            await s.execute(delete(FamilySnapshot).where(FamilySnapshot.family_link_id == link.id))
            return
        scope = link.summary_scope or {}
        profile = await self.core.get_family_profile(link.family_id)
        readiness = await self.core.get_readiness(link.family_id)
        now = utcnow()
        values = {
            "family_link_id": link.id,
            "org_id": link.org_id,
            **profile_fields(profile, scope),
            **readiness_fields(readiness, scope),
            "onboarding_stage": await self._stage(s, link.id),
            "last_interaction_at": link.accepted_at or now,
            "referral_source": link.origin,
            "updated_at": now,
        }
        update = {
            k: v for k, v in values.items() if k not in ("family_link_id", "org_id", "last_interaction_at")
        }
        await s.execute(
            insert(FamilySnapshot)
            .values(**values)
            .on_conflict_do_update(index_elements=["family_link_id"], set_=update)
        )
        if readiness is not None:
            await self._record_history(s, link.org_id, readiness)
        await _refresh_counters(s, link.id)

    @staticmethod
    async def _stage(s: AsyncSession, link_id: uuid.UUID) -> str | None:
        """Checklist and snapshot are built by separate consumers, in either order."""
        from app.modules.checklists.models import ChecklistItem, FamilyChecklist  # noqa: PLC0415
        from app.modules.checklists.service import onboarding_stage  # noqa: PLC0415

        items = (
            (
                await s.execute(
                    select(ChecklistItem)
                    .join(FamilyChecklist, FamilyChecklist.id == ChecklistItem.checklist_id)
                    .where(FamilyChecklist.family_link_id == link_id)
                )
            )
            .scalars()
            .all()
        )
        return onboarding_stage(list(items)) if items else None

    async def _record_history(self, s: AsyncSession, org_id: uuid.UUID, readiness: ReadinessSnapshot) -> None:
        scores = {"overall": readiness.overall, **readiness.dimensions}
        await s.execute(
            insert(ReadinessHistory)
            .values(
                id=uuid7(),
                org_id=org_id,
                family_id=readiness.family_id,
                computed_at=readiness.computed_at,
                overall=readiness.overall,
                scores=scores,
            )
            .on_conflict_do_nothing(constraint="uq_partner_readiness_history_point")
        )

    async def _links_of_family(
        self, s: AsyncSession, family_id: uuid.UUID
    ) -> list[tuple[uuid.UUID, uuid.UUID]]:
        await use_system(s)
        return [
            (link_id, org_id)
            for link_id, org_id in (
                await s.execute(
                    select(FamilyLink.id, FamilyLink.org_id).where(
                        FamilyLink.family_id == family_id, FamilyLink.status.in_(LIVE)
                    )
                )
            ).all()
        ]

    async def on_core_family(self, s: AsyncSession, family_id: uuid.UUID) -> None:
        profile = await self.core.get_family_profile(family_id)
        for link_id, org_id in await self._links_of_family(s, family_id):
            await use_org(s, org_id)
            link = (await s.execute(select(FamilyLink).where(FamilyLink.id == link_id))).scalar_one()
            current = (
                await s.execute(
                    select(FamilySnapshot).where(FamilySnapshot.family_link_id == link_id).with_for_update()
                )
            ).scalar_one_or_none()
            if current is None:
                await self.refresh_link(s, link)
                continue
            if profile.version <= current.profile_version:
                continue  # stale or duplicate event
            for key, value in profile_fields(profile, link.summary_scope or {}).items():
                setattr(current, key, value)
            current.updated_at = utcnow()
            await _refresh_counters(s, link_id)

    async def on_core_readiness(self, s: AsyncSession, family_id: uuid.UUID) -> None:
        readiness = await self.core.get_readiness(family_id)
        if readiness is None:
            return
        for link_id, org_id in await self._links_of_family(s, family_id):
            await use_org(s, org_id)
            link = (await s.execute(select(FamilyLink).where(FamilyLink.id == link_id))).scalar_one()
            current = (
                await s.execute(
                    select(FamilySnapshot).where(FamilySnapshot.family_link_id == link_id).with_for_update()
                )
            ).scalar_one_or_none()
            if current is None:
                await self.refresh_link(s, link)
                continue
            if current.readiness_computed_at and readiness.computed_at <= current.readiness_computed_at:
                continue  # out-of-order delivery: keep the newer readiness
            for key, value in readiness_fields(readiness, link.summary_scope or {}).items():
                setattr(current, key, value)
            current.updated_at = utcnow()
            await self._record_history(s, org_id, readiness)
            await _refresh_counters(s, link_id)
        await self._invalidate(family_id)

    async def _invalidate(self, family_id: uuid.UUID) -> None:
        if self.redis is None:
            return
        try:
            await self.redis.delete(readiness_cache_key(family_id))
        except (RedisError, OSError):
            log.warning("readiness_cache_unavailable")  # entries also expire after 5 minutes

    async def rebuild(self, s: AsyncSession) -> int:
        """Recovery: recompute every live link's snapshot from the core port."""
        await use_system(s)
        rows = (
            await s.execute(select(FamilyLink.id, FamilyLink.org_id).where(FamilyLink.status.in_(LIVE)))
        ).all()
        for link_id, org_id in rows:
            await use_org(s, org_id)
            link = (await s.execute(select(FamilyLink).where(FamilyLink.id == link_id))).scalar_one()
            await self.refresh_link(s, link)
        return len(rows)

    # ---------------------------------------------------------------- consumers

    def link_consumer(self) -> Consumer:
        async def handle(event: Event, s: AsyncSession) -> None:
            link_id = uuid.UUID(event.data["link_id"])
            link = (await s.execute(select(FamilyLink).where(FamilyLink.id == link_id))).scalar_one_or_none()
            if link is not None:
                await self.refresh_link(s, link)

        return Consumer("families.snapshots", "partner.link.*", handle)

    def core_consumer(self) -> Consumer:
        async def handle(event: Event, s: AsyncSession) -> None:
            family_id = event.family_id or uuid.UUID(event.data["family_id"])
            if event.type == "core.readiness.updated":
                await self.on_core_readiness(s, family_id)
            elif event.type.startswith("core.family."):
                await self.on_core_family(s, family_id)

        return Consumer("families.core_projection", "core.#", handle)
