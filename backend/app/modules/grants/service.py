"""Grant lifecycle: register, revocation, relinquishment, expiry sweep (T-093, T-095, T-098;
REQ-GRANT-003/004/008–012, design §9.3–§9.5).

* Revocation is immediate: the key-release check reads ``revoked_at`` live, and wrapped keys of
  the revoked grants are marked REVOKED in the same transaction, so the very next key request is
  refused (REQ-GRANT-008). Plaintext a partner already decrypted cannot be recalled; the UI
  states that (REQ-GRANT-009).
* Revoking a grant revokes its siblings: the other permission types granted to the same
  recipient for the same scope of the same consent item (DOWNLOAD without VIEW is meaningless).
* The sweep only updates *display* status and sends warnings; access never depends on it having
  run (REQ-GRANT-004).
* History (``partner_permission_events``) is append-only at the database level.
"""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit.writer import ActorType, AuditEntry, AuditWriter, RequestMeta, Result
from app.core import events
from app.core.clock import utcnow
from app.core.consumer import Consumer
from app.core.db import use_org, use_system
from app.core.errors import DomainError, ErrorCode
from app.core.events import Event
from app.core.ids import uuid7
from app.core.logging import get_logger
from app.modules.consents.models import ConsentRequest, ConsentStatus
from app.modules.families.models import FamilyLink
from app.modules.grants.models import Grant, GrantEvent, GrantStatus
from app.modules.shares.models import RewrapRequest, WrappedKey

log = get_logger(__name__)

SWEEP_JOB = "grants.sweep"
WARNINGS = ((72, "WARNED_72H"), (24, "WARNED_24H"))
SCOPE_COLS = ("scope_level", "category_code", "asset_ref", "section_code", "attribute_code", "document_ref")
ENDING_USER_STATUSES = frozenset({"DISABLED", "OFFBOARDED"})


def _same_scope(g: Grant) -> Any:
    return and_(*(getattr(Grant, c).is_not_distinct_from(getattr(g, c)) for c in SCOPE_COLS))


class GrantService:
    def __init__(self, audit: AuditWriter) -> None:
        self.audit = audit

    # ------------------------------------------------------------ revocation

    async def revoke(
        self,
        s: AsyncSession,
        grants: list[Grant],
        *,
        by_type: str,
        by_id: uuid.UUID | None,
        reason: str,
        meta: RequestMeta,
    ) -> list[Grant]:
        """Revoke these grants now; returns the ones that were still unrevoked."""
        now = utcnow()
        done = [g for g in grants if g.revoked_at is None]
        if not done:
            return []
        ids = [g.id for g in done]
        for g in done:
            g.revoked_at, g.status = now, GrantStatus.REVOKED
            g.revoked_by_type = "PARTNER" if by_type == ActorType.PARTNER_USER else by_type
            g.revoked_by_id, g.revoked_reason = by_id, reason
        await s.flush()
        shares = (
            await s.execute(
                update(WrappedKey)
                .where(WrappedKey.grant_id.in_(ids), WrappedKey.status == "ACTIVE")
                .values(status="REVOKED", revoked_at=now)
                .returning(WrappedKey.grant_id, WrappedKey.share_id)
            )
        ).all()
        await s.execute(
            update(RewrapRequest)
            .where(
                RewrapRequest.permission_id.in_(ids),
                RewrapRequest.status.in_(("PENDING", "REQUIRES_REAPPROVAL")),
            )
            .values(status="REJECTED", completed_at=now)
        )
        by_grant: dict[uuid.UUID, set[uuid.UUID]] = {}
        for grant_id, share_id in shares:
            by_grant.setdefault(grant_id, set()).add(share_id)
        for g in done:
            s.add(
                GrantEvent(
                    org_id=g.org_id,
                    family_id=g.family_id,
                    permission_id=g.id,
                    event="REVOKED",
                    actor_type=by_type,
                    actor_id=by_id,
                    at=now,
                    details={"reason": reason},
                )
            )
            await events.emit(
                s,
                "partner.grant.revoked",
                aggregate_type="grant",
                aggregate_id=g.id,
                org_id=g.org_id,
                family_id=g.family_id,
                data={
                    "grant_id": str(g.id),
                    "recipient_user_id": str(g.recipient_user_id),
                    "reason": reason,
                    "share_ids": sorted(str(x) for x in by_grant.get(g.id, ()))[:500],
                },
            )
        first = done[0]
        await self.audit.record(
            s,
            AuditEntry(
                "grant.revoked",
                "revoke",
                Result.ALLOWED,
                by_type,
                actor_id=by_id,
                org_id=first.org_id,
                family_id=first.family_id,
                object_type="grant",
                object_id=first.id,
                purpose_code=first.purpose_code,
                reason_code=reason,
                details={"grants": len(done), "shares": len({x for v in by_grant.values() for x in v})},
            ),
            meta,
        )
        return done

    async def with_siblings(self, s: AsyncSession, grant: Grant) -> list[Grant]:
        return list(
            (
                await s.execute(
                    select(Grant)
                    .where(
                        Grant.consent_item_id == grant.consent_item_id,
                        Grant.recipient_user_id == grant.recipient_user_id,
                        Grant.revoked_at.is_(None),
                        _same_scope(grant),
                    )
                    .with_for_update()
                )
            ).scalars()
        )

    async def relinquish(
        self, s: AsyncSession, user_id: uuid.UUID, grant_id: uuid.UUID, meta: RequestMeta
    ) -> list[Grant]:
        """A recipient gives up their own grant (REQ-GRANT-011)."""
        grant = (await s.execute(select(Grant).where(Grant.id == grant_id))).scalar_one_or_none()
        if grant is None or grant.recipient_user_id != user_id:
            raise DomainError(ErrorCode.RESOURCE_NOT_FOUND)
        if grant.revoked_at is not None:
            raise DomainError(ErrorCode.CONFLICT_STATE)
        return await self.revoke(
            s,
            await self.with_siblings(s, grant),
            by_type=ActorType.PARTNER_USER,
            by_id=user_id,
            reason="RELINQUISHED",
            meta=meta,
        )

    async def revoke_where(
        self, s: AsyncSession, *conditions: Any, by_type: str, by_id: uuid.UUID | None, reason: str
    ) -> int:
        rows = list(
            (
                await s.execute(
                    select(Grant).where(Grant.revoked_at.is_(None), *conditions).with_for_update()
                )
            ).scalars()
        )
        done = await self.revoke(s, rows, by_type=by_type, by_id=by_id, reason=reason, meta=RequestMeta())
        return len(done)

    # ------------------------------------------------------------ sweep (T-093)

    async def sweep(self, s: AsyncSession) -> dict[str, int]:
        await use_system(s)
        now = func.now()
        expiring = (
            await s.execute(
                select(Grant.id, Grant.org_id).where(
                    Grant.revoked_at.is_(None),
                    or_(
                        and_(Grant.status != GrantStatus.EXPIRED, Grant.expires_at <= now),
                        and_(Grant.status == GrantStatus.SCHEDULED, Grant.start_at <= now),
                        and_(Grant.expires_at > now, Grant.expires_at <= now + timedelta(hours=72)),
                    ),
                )
            )
        ).all()
        consents = (
            await s.execute(
                select(ConsentRequest.id, ConsentRequest.org_id).where(
                    ConsentRequest.status == ConsentStatus.PENDING, ConsentRequest.expires_at <= now
                )
            )
        ).all()
        counts = {"expired": 0, "warned": 0, "activated": 0, "consents_expired": 0}
        by_org: dict[uuid.UUID, list[uuid.UUID]] = {}
        for gid, org_id in expiring:
            by_org.setdefault(org_id, []).append(gid)
        for org_id, ids in by_org.items():
            await use_org(s, org_id)
            for g in (await s.execute(select(Grant).where(Grant.id.in_(ids)).with_for_update())).scalars():
                await self._sweep_one(s, g, counts)
        for cid, org_id in consents:
            await use_org(s, org_id)
            req = (
                await s.execute(select(ConsentRequest).where(ConsentRequest.id == cid).with_for_update())
            ).scalar_one()
            if req.status == ConsentStatus.PENDING:
                req.status = ConsentStatus.EXPIRED
                counts["consents_expired"] += 1
                await events.emit(
                    s,
                    "partner.consent.expired",
                    aggregate_type="consent_request",
                    aggregate_id=req.id,
                    org_id=req.org_id,
                    family_id=req.family_id,
                    data={"consent_request_id": str(req.id), "status": req.status},
                )
        if any(counts.values()):
            log.info("grant_sweep", **counts)
        return counts

    async def _mark(self, s: AsyncSession, g: Grant, event: str) -> bool:
        """Insert a once-only history event; False when it was already recorded."""
        row = (
            await s.execute(
                insert(GrantEvent)
                .values(
                    id=uuid7(),
                    org_id=g.org_id,
                    family_id=g.family_id,
                    permission_id=g.id,
                    event=event,
                    actor_type=ActorType.SYSTEM,
                    at=utcnow(),
                )
                .on_conflict_do_nothing()
                .returning(GrantEvent.id)
            )
        ).first()
        return row is not None

    async def _sweep_one(self, s: AsyncSession, g: Grant, counts: dict[str, int]) -> None:
        if g.revoked_at is not None:
            return
        now = utcnow()
        if g.expires_at <= now:
            g.status = GrantStatus.EXPIRED
            await s.execute(
                update(WrappedKey)
                .where(WrappedKey.grant_id == g.id, WrappedKey.status == "ACTIVE")
                .values(status="EXPIRED")
            )
            if await self._mark(s, g, "EXPIRED"):
                counts["expired"] += 1
                await events.emit(
                    s,
                    "partner.grant.expired",
                    aggregate_type="grant",
                    aggregate_id=g.id,
                    org_id=g.org_id,
                    family_id=g.family_id,
                    data={"grant_id": str(g.id), "recipient_user_id": str(g.recipient_user_id)},
                )
            return
        if g.status == GrantStatus.SCHEDULED and g.start_at <= now:
            g.status = GrantStatus.ACTIVE
            counts["activated"] += 1
        for hours, event in WARNINGS:
            if g.expires_at - now <= timedelta(hours=hours) and await self._mark(s, g, event):
                counts["warned"] += 1
                await events.emit(
                    s,
                    "partner.grant.expiring",
                    aggregate_type="grant",
                    aggregate_id=g.id,
                    org_id=g.org_id,
                    family_id=g.family_id,
                    data={
                        "grant_id": str(g.id),
                        "recipient_user_id": str(g.recipient_user_id),
                        "window_hours": hours,
                    },
                )

    # ------------------------------------------------------------ orchestration (T-095)

    def consumers(self) -> list[Consumer]:
        async def on_job(event: Event, s: AsyncSession) -> None:
            if event.data.get("job") == SWEEP_JOB:
                await self.sweep(s)

        async def on_link_ended(event: Event, s: AsyncSession) -> None:
            link_id = uuid.UUID(str(event.data["link_id"]))
            link = (await s.execute(select(FamilyLink).where(FamilyLink.id == link_id))).scalar_one_or_none()
            if link is None or link.family_id is None:
                return
            await self.revoke_where(
                s,
                Grant.org_id == link.org_id,
                Grant.family_id == link.family_id,
                by_type=ActorType.SYSTEM,
                by_id=None,
                reason="LINK_ENDED",
            )
            await _cancel_pending(s, link.org_id, link.family_id)

        async def on_org_terminated(event: Event, s: AsyncSession) -> None:
            if event.org_id is None:
                return
            await self.revoke_where(
                s, Grant.org_id == event.org_id, by_type=ActorType.SYSTEM, by_id=None, reason="ORG_TERMINATED"
            )
            await _cancel_pending(s, event.org_id, None)

        async def on_user_status(event: Event, s: AsyncSession) -> None:
            if event.data.get("to_status") not in ENDING_USER_STATUSES:
                return
            await self.revoke_where(
                s,
                Grant.recipient_user_id == uuid.UUID(str(event.data["user_id"])),
                by_type=ActorType.SYSTEM,
                by_id=None,
                reason="RECIPIENT_DEACTIVATED",
            )

        async def on_key_revoked(event: Event, s: AsyncSession) -> None:
            key_id = uuid.UUID(str(event.data["key_id"]))
            now = utcnow()
            await s.execute(
                update(WrappedKey)
                .where(WrappedKey.recipient_key_id == key_id, WrappedKey.status == "ACTIVE")
                .values(status="REVOKED", revoked_at=now)
            )
            await s.execute(
                update(RewrapRequest)
                .where(
                    RewrapRequest.new_key_id == key_id,
                    RewrapRequest.status.in_(("PENDING", "REQUIRES_REAPPROVAL")),
                )
                .values(status="REJECTED", completed_at=now)
            )

        return [
            Consumer("grants.sweep", "system.job.due", on_job),
            Consumer("grants.link_ended", "partner.link.ended", on_link_ended),
            Consumer("grants.org_terminated", "partner.org.terminated", on_org_terminated),
            Consumer("grants.user_status", "partner.user.status_changed", on_user_status),
            Consumer("grants.key_revoked", "partner.key.revoked", on_key_revoked),
        ]


async def _cancel_pending(s: AsyncSession, org_id: uuid.UUID, family_id: uuid.UUID | None) -> None:
    """Unanswered consent requests die with the link or organisation (REQ-CONS-010)."""
    q = select(ConsentRequest).where(
        ConsentRequest.org_id == org_id, ConsentRequest.status == ConsentStatus.PENDING
    )
    if family_id is not None:
        q = q.where(ConsentRequest.family_id == family_id)
    for req in (await s.execute(q.with_for_update())).scalars():
        req.status = ConsentStatus.CANCELLED
        await events.emit(
            s,
            "partner.consent.cancelled",
            aggregate_type="consent_request",
            aggregate_id=req.id,
            org_id=req.org_id,
            family_id=req.family_id,
            data={"consent_request_id": str(req.id), "status": req.status},
        )
