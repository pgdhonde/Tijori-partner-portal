"""Organisation termination (T-126; REQ-OFF-005, REQ-AUTHZ-009).

When Tijori terminates an organisation (admin API), ``partner.org.terminated`` is consumed here,
as ``partner_worker`` in that organisation's tenant:

* every live family link is ended (the grants consumer has already revoked every grant);
* every user except Owners is DISABLED and signed out; all device keys are revoked. Owners keep
  their accounts only so they can export the audit trail: the PDP allows nothing else for a
  TERMINATED organisation;
* referral links stop working; commission accrual has already stopped (the engine skips
  organisations that are not ACTIVE). Entries already earned stay in the ledger for the final
  settlement, which the report states;
* one ``partner_org_terminations`` row records the report and the data-return / deletion
  attestation checklist, which Tijori completes through the admin API.

Re-delivery is harmless: every step only touches rows still in their live state, and the report
row is unique per organisation.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit.writer import ActorType, AuditEntry, AuditWriter, RequestMeta, Result
from app.core import events
from app.core.clock import utcnow
from app.core.consumer import Consumer
from app.core.events import Event
from app.core.ids import uuid7
from app.modules.commissions.models import Commission
from app.modules.families.models import FamilyLink, LinkStatus
from app.modules.identity.models import PartnerSession, RefreshToken, SessionStatus
from app.modules.keys.models import KeyStatus, UserKey
from app.modules.organisations.models import OrgTermination
from app.modules.referrals.models import ReferralCode
from app.modules.team.models import PartnerUser, Role, UserRole, UserStatus

CHECKLIST: tuple[tuple[str, str], ...] = (
    ("DATA_RETURNED", "Partner confirmed that any family data held outside Tijori was returned or deleted"),
    ("NO_COPIES", "Partner attested that no copies of shared documents remain on its devices"),
    ("STAFF_INFORMED", "Partner confirmed former staff were told of their confidentiality duties"),
    ("FAMILIES_NOTIFIED", "Families with ended links were told by Tijori"),
    ("FINAL_SETTLEMENT", "Final commission settlement completed or waived"),
)
OWNER = "PARTNER_OWNER"


async def _owner_ids(s: AsyncSession, org_id: uuid.UUID) -> set[uuid.UUID]:
    return set(
        (
            await s.execute(
                select(UserRole.user_id)
                .join(Role, Role.id == UserRole.role_id)
                .where(UserRole.org_id == org_id, UserRole.revoked_at.is_(None), Role.code == OWNER)
            )
        ).scalars()
    )


class TerminationService:
    def __init__(self, audit: AuditWriter) -> None:
        self.audit = audit

    async def apply(self, s: AsyncSession, org_id: uuid.UUID) -> dict[str, Any]:
        now = utcnow()
        links = list(
            (
                await s.execute(
                    select(FamilyLink).where(FamilyLink.status != LinkStatus.ENDED).with_for_update()
                )
            ).scalars()
        )
        for link in links:
            previous = link.status
            link.status, link.ended_at, link.ended_reason = LinkStatus.ENDED, now, "ORG_TERMINATED"
            await events.emit(
                s,
                "partner.link.ended",
                aggregate_type="family_link",
                aggregate_id=link.id,
                org_id=org_id,
                family_id=link.family_id,
                data={
                    "link_id": str(link.id),
                    "from_status": previous,
                    "to_status": "ENDED",
                    "actor_type": "SYSTEM",
                },
            )
        owners = await _owner_ids(s, org_id)
        users = list(
            (
                await s.execute(
                    select(PartnerUser)
                    .where(PartnerUser.status.in_((UserStatus.ACTIVE, UserStatus.LOCKED, UserStatus.INVITED)))
                    .with_for_update()
                )
            ).scalars()
        )
        disabled = 0
        for user in users:
            user.authz_version += 1
            if user.id in owners:
                continue  # kept for the audit export only (the PDP allows nothing else)
            user.status = UserStatus.DISABLED
            disabled += 1
        sessions = list(
            (
                await s.execute(
                    select(PartnerSession)
                    .where(
                        PartnerSession.status == SessionStatus.ACTIVE, PartnerSession.user_id.not_in(owners)
                    )
                    .with_for_update()
                )
            ).scalars()
        )
        for session in sessions:
            session.status, session.revoked_at, session.revoked_reason = (
                SessionStatus.REVOKED,
                now,
                "ORG_TERMINATED",
            )
            await s.execute(
                update(RefreshToken)
                .where(RefreshToken.session_id == session.id, RefreshToken.revoked_at.is_(None))
                .values(revoked_at=now)
            )
            await events.emit(
                s,
                "partner.session.revoked",
                aggregate_type="session",
                aggregate_id=session.id,
                org_id=org_id,
                data={
                    "session_id": str(session.id),
                    "user_id": str(session.user_id),
                    "reason": "USER_NOT_ACTIVE",
                },
            )
        keys = (
            await s.execute(
                update(UserKey)
                .where(UserKey.status != KeyStatus.REVOKED)
                .values(status=KeyStatus.REVOKED, revoked_at=now, revoked_reason="ORG_TERMINATED")
                .returning(UserKey.id, UserKey.user_id)
            )
        ).all()
        for key_id, user_id in keys:
            await events.emit(
                s,
                "partner.key.revoked",
                aggregate_type="device_key",
                aggregate_id=key_id,
                org_id=org_id,
                data={"key_id": str(key_id), "user_id": str(user_id), "reason": "ORG_TERMINATED"},
            )
        codes = (
            await s.execute(
                update(ReferralCode)
                .where(ReferralCode.status == "ACTIVE")
                .values(status="DISABLED", updated_at=now)
                .returning(ReferralCode.id)
            )
        ).all()
        ledger = {
            status: int(total or 0)
            for status, total in (
                await s.execute(
                    select(Commission.status, func.sum(Commission.amount_minor)).group_by(Commission.status)
                )
            ).tuples()
        }
        report = {
            "links_ended": len(links),
            "users_disabled": disabled,
            "owners_kept_for_audit_export": len(owners),
            "sessions_ended": len(sessions),
            "keys_revoked": len(keys),
            "referral_links_disabled": len(codes),
            "commission_minor_by_status": ledger,
            "final_settlement_minor": ledger.get("APPROVED", 0)
            + ledger.get("PENDING", 0)
            + ledger.get("ON_HOLD", 0),
        }
        await s.execute(
            insert(OrgTermination)
            .values(
                id=uuid7(),
                org_id=org_id,
                terminated_at=now,
                report=report,
                checklist=[{"code": c, "label": label, "done": False} for c, label in CHECKLIST],
            )
            .on_conflict_do_nothing(index_elements=["org_id"])
        )
        await self.audit.record(
            s,
            AuditEntry(
                "organisation.termination_applied",
                "terminate",
                Result.ALLOWED,
                ActorType.SYSTEM,
                org_id=org_id,
                object_type="organisation",
                object_id=org_id,
                details={k: v for k, v in report.items() if isinstance(v, int)},
            ),
            RequestMeta(),
        )
        return report

    def consumer(self) -> Consumer:
        async def handle(event: Event, s: AsyncSession) -> None:
            if event.org_id is not None:
                await self.apply(s, event.org_id)

        return Consumer("organisations.termination", "partner.org.terminated", handle)
