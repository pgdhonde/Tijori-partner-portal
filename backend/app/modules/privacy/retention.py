"""Nightly retention (T-129; REQ-PRIV-005, REQ-AUD-008, design §18.4).

Each data class has a row in ``partner_retention_policies`` (days and action). The job:

* calls ``tj_retention_purge(class, cutoff)`` for the database classes. The function runs as the
  dedicated NOLOGIN role ``partner_retention``; no app role can delete these rows itself, and the
  function refuses any cutoff inside the policy's period;
* deletes the ciphertext of shares whose every grant ended more than the policy's period ago
  (object or inline bytes), marking the envelope DELETED;
* drops nothing from the audit trail unless the month is past its retention **and** every seal
  covering it is verified and has its WORM copy. In P1 no audit month is old enough, so this
  only reports what would be eligible;
* audits each purge with counts only, never with the data.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import and_, func, not_, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit.models import AuditSeal
from app.audit.writer import ActorType, AuditEntry, AuditWriter, RequestMeta, Result
from app.core.clock import utcnow
from app.core.consumer import Consumer
from app.core.db import use_org, use_system
from app.core.events import Event
from app.core.logging import get_logger
from app.core.storage import BucketClass, ObjectStore
from app.modules.grants.models import Grant
from app.modules.privacy.models import RetentionPolicy
from app.modules.shares.models import ShareEnvelope, ShareGrant

log = get_logger(__name__)
RETENTION_JOB = "privacy.retention"
DATABASE_CLASSES = (
    "REFERRAL_CLICKS",
    "NOTIFICATIONS",
    "SESSIONS",
    "IDEMPOTENCY_KEYS",
    "INVITATION_CONTACTS",
    "OFFBOARDED_USERS",
)
MAX_SHARES_PER_RUN = 1000


class RetentionService:
    def __init__(self, audit: AuditWriter, store: ObjectStore) -> None:
        self.audit = audit
        self.store = store

    async def run(self, s: AsyncSession, now: datetime | None = None) -> dict[str, int]:
        now = now or utcnow()
        await use_system(s)
        policies = {p.data_class: p for p in (await s.execute(select(RetentionPolicy))).scalars()}
        counts: dict[str, int] = {}
        for data_class in DATABASE_CLASSES:
            policy = policies.get(data_class)
            if policy is None:
                continue
            cutoff = now - timedelta(days=policy.retention_days)
            counts[data_class] = int(
                (
                    await s.execute(text("SELECT tj_retention_purge(:c, :t)"), {"c": data_class, "t": cutoff})
                ).scalar_one()
            )
        if "REVOKED_SHARES" in policies:
            counts["REVOKED_SHARES"] = await self._shares(
                s, now - timedelta(days=policies["REVOKED_SHARES"].retention_days)
            )
            await use_system(s)
        if "AUDIT_EVENTS" in policies:
            counts["AUDIT_EVENTS_ELIGIBLE_WINDOWS"] = await self._audit_eligible(
                s, now - timedelta(days=policies["AUDIT_EVENTS"].retention_days)
            )
        await self.audit.record(
            s,
            AuditEntry(
                "privacy.retention_run",
                "purge",
                Result.ALLOWED,
                ActorType.SYSTEM,
                object_type="retention",
                details={"counts": counts},  # counts only, never the data
            ),
            RequestMeta(),
        )
        log.info("retention_run", **{k.lower(): v for k, v in counts.items()})
        return counts

    async def _shares(self, s: AsyncSession, cutoff: datetime) -> int:
        """Envelopes none of whose grants is live, the last of them ended before ``cutoff``."""
        await use_system(s)
        ended = func.coalesce(Grant.revoked_at, Grant.expires_at)
        live = and_(Grant.revoked_at.is_(None), Grant.expires_at > utcnow())
        candidates = (
            await s.execute(
                select(ShareGrant.share_id, Grant.org_id)
                .join(Grant, Grant.id == ShareGrant.permission_id)
                .group_by(ShareGrant.share_id, Grant.org_id)
                .having(not_(func.bool_or(live)), func.max(ended) < cutoff)
                .limit(MAX_SHARES_PER_RUN)
            )
        ).all()
        by_org: dict[uuid.UUID, list[uuid.UUID]] = {}
        for share_id, org_id in candidates:
            by_org.setdefault(org_id, []).append(share_id)
        deleted = 0
        for org_id, share_ids in by_org.items():
            await use_org(s, org_id)
            envelopes = (
                await s.execute(
                    select(ShareEnvelope)
                    .where(
                        ShareEnvelope.id.in_(share_ids),
                        or_(ShareEnvelope.status == "ACTIVE", ShareEnvelope.status == "REVOKED"),
                    )
                    .with_for_update()
                )
            ).scalars()
            for env in envelopes:
                if env.storage == "S3" and env.storage_key:
                    await self.store.delete(BucketClass.SHARES, env.storage_key)
                env.inline_ciphertext = None
                env.status = "DELETED"
                deleted += 1
            await s.flush()
        return deleted

    async def _audit_eligible(self, s: AsyncSession, cutoff: datetime) -> int:
        """Sealed, verified and WORM-copied windows older than the audit retention."""
        return int(
            (
                await s.execute(
                    select(func.count())
                    .select_from(AuditSeal)
                    .where(
                        AuditSeal.window_end < cutoff,
                        AuditSeal.verified_at.is_not(None),
                        AuditSeal.worm_key.is_not(None),
                    )
                )
            ).scalar_one()
        )

    def consumer(self) -> Consumer:
        async def handle(event: Event, s: AsyncSession) -> None:
            if event.data.get("job") == RETENTION_JOB:
                await self.run(s)

        return Consumer("privacy.retention", "system.job.due", handle)


def describe(policies: list[RetentionPolicy]) -> list[dict[str, Any]]:
    return [
        {
            "data_class": p.data_class,
            "retention_days": p.retention_days,
            "action": p.action,
            "description": p.description,
        }
        for p in policies
    ]
