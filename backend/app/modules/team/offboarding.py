"""Partner employee offboarding (T-125; REQ-OFF-001–004, REQ-REV-005, REQ-AUTH-016).

``POST /partner/team/{user_id}/offboard`` (``user.offboard``, step-up) takes a reassignment plan.
Nothing changes unless the plan covers every family, open request and active task the user is
responsible for: otherwise the answer is ``BLOCKED`` with the unresolved items.

When it is complete, one transaction:

* moves each family assignment, request and task to its new owner (each to an active member of
  the organisation; families only to someone whose role can work with families);
* cancels pending consent requests the user asked for or would receive;
* sets the user OFFBOARDED (kept, shown as a former member: their audit history and authored
  records stay, REQ-OFF-002), bumps their authz version and ends every session and refresh
  token, so their tokens fail at once;
* revokes their device keys and every grant they hold (wrapped keys with them);
* audits, and emits ``partner.user.offboarded`` naming the families whose access was withdrawn.

Families are told by a consumer of that event (through the core platform, with the broker's
retries), so a core outage can never stop a security offboarding. The response lists those
families with the replacement user, so the partner can offer a new consent request, which the
family must approve (REQ-OFF-004).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit.writer import ActorType, AuditEntry, AuditWriter, RequestMeta, Result
from app.authz.pdp import Principal
from app.authz.roles import BuiltinRole
from app.core import events
from app.core.clock import utcnow
from app.core.consumer import Consumer
from app.core.errors import DomainError, ErrorCode
from app.core.events import Event
from app.core.ids import Prefix, decode_id, encode_id
from app.core.logging import get_logger
from app.modules.consents.models import ConsentRecipient, ConsentRequest, ConsentStatus
from app.modules.families.assignments import _can_see_families
from app.modules.families.models import FamilyAssignment, FamilyLink
from app.modules.grants.models import Grant
from app.modules.grants.service import GrantService
from app.modules.identity.service import IdentityService
from app.modules.keys.models import KeyStatus, UserKey
from app.modules.requests.models import InformationRequest, RequestStatus
from app.modules.tasks.models import Task, TaskHistory, TaskStatus
from app.modules.team.models import PartnerUser, Role, UserRole, UserStatus
from app.modules.team.service import _require_owner_left
from app.ports.core_platform import CorePlatformPort

log = get_logger(__name__)
OFFBOARDABLE = (UserStatus.INVITED, UserStatus.ACTIVE, UserStatus.LOCKED, UserStatus.DISABLED)
KINDS = ("families", "requests", "tasks")


@dataclass
class Plan:
    """``{kind: {item_id: to_user_id}}`` with internal UUIDs."""

    families: dict[uuid.UUID, uuid.UUID] = field(default_factory=dict)
    requests: dict[uuid.UUID, uuid.UUID] = field(default_factory=dict)
    tasks: dict[uuid.UUID, uuid.UUID] = field(default_factory=dict)


@dataclass(frozen=True)
class Outcome:
    status: str  # COMPLETED | BLOCKED
    unresolved: list[dict[str, str]]
    offboarding_id: uuid.UUID | None = None
    families_withdrawn: list[dict[str, str]] = field(default_factory=list)


class OffboardingService:
    def __init__(
        self, *, audit: AuditWriter, identity: IdentityService, grants: GrantService, core: CorePlatformPort
    ) -> None:
        self.audit = audit
        self.identity = identity
        self.grants = grants
        self.core = core

    async def _responsibilities(self, s: AsyncSession, user_id: uuid.UUID) -> dict[str, list[uuid.UUID]]:
        families = (
            await s.execute(
                select(FamilyAssignment.family_link_id)
                .join(FamilyLink, FamilyLink.id == FamilyAssignment.family_link_id)
                .where(
                    FamilyAssignment.user_id == user_id,
                    FamilyAssignment.ended_at.is_(None),
                    FamilyLink.status != "ENDED",
                )
                .distinct()
            )
        ).scalars()
        requests = (
            await s.execute(
                select(InformationRequest.id).where(
                    InformationRequest.assigned_to == user_id,
                    InformationRequest.status.not_in(RequestStatus.TERMINAL),
                )
            )
        ).scalars()
        tasks = (
            await s.execute(
                select(Task.id).where(
                    Task.owner_type == "PARTNER_USER",
                    Task.owner_ref == user_id,
                    Task.status.in_(TaskStatus.ACTIVE),
                )
            )
        ).scalars()
        return {"families": sorted(families), "requests": sorted(requests), "tasks": sorted(tasks)}

    async def _valid_receivers(
        self, s: AsyncSession, leaving: uuid.UUID, plan: Plan
    ) -> tuple[set[uuid.UUID], set[uuid.UUID]]:
        """(active receivers, active receivers who may work with families)."""
        wanted = {*plan.families.values(), *plan.requests.values(), *plan.tasks.values()} - {leaving}
        active = set(
            (
                await s.execute(
                    select(PartnerUser.id).where(
                        PartnerUser.id.in_(wanted), PartnerUser.status == UserStatus.ACTIVE
                    )
                )
            ).scalars()
        )
        family_ok = {u for u in active if await _can_see_families(s, u)}
        return active, family_ok

    async def offboard(  # noqa: PLR0912, PLR0915, PLR0917 - one transaction, one step per obligation
        self,
        s: AsyncSession,
        principal: Principal,
        user: PartnerUser,
        plan: Plan,
        reason: str | None,
        meta: RequestMeta,
    ) -> Outcome:
        me = principal.ctx.user_id
        if user.id == me:
            raise DomainError(ErrorCode.CONFLICT_STATE)  # nobody offboards themselves
        if user.status not in OFFBOARDABLE:
            raise DomainError(ErrorCode.CONFLICT_STATE)
        if await _is_owner(s, user.id) and BuiltinRole.PARTNER_OWNER not in principal.role_codes:
            raise DomainError(ErrorCode.AUTHZ_FORBIDDEN)  # only an Owner offboards an Owner
        owed = await self._responsibilities(s, user.id)
        active, family_ok = await self._valid_receivers(s, user.id, plan)
        unresolved: list[dict[str, str]] = []
        prefixes = {"families": Prefix.FAMILY_LINK, "requests": Prefix.REQUEST, "tasks": Prefix.TASK}
        for kind in KINDS:
            mapping: dict[uuid.UUID, uuid.UUID] = getattr(plan, kind)
            allowed = family_ok if kind == "families" else active
            for item in owed[kind]:
                to = mapping.get(item)
                if to is None or to not in allowed:
                    unresolved.append(
                        {
                            "type": {"families": "FAMILY", "requests": "REQUEST", "tasks": "TASK"}[kind],
                            "id": encode_id(prefixes[kind], item),
                            "reason": "NOT_REASSIGNED" if to is None else "INVALID_RECEIVER",
                        }
                    )
        if unresolved:
            return Outcome("BLOCKED", unresolved)

        now = utcnow()
        # Families: end this user's assignment, start the receiver's (same role), unless present.
        rows = (
            await s.execute(
                select(FamilyAssignment)
                .where(FamilyAssignment.user_id == user.id, FamilyAssignment.ended_at.is_(None))
                .with_for_update()
            )
        ).scalars()
        receivers: set[uuid.UUID] = set()
        for row in rows:
            row.ended_at = now
            to = plan.families.get(row.family_link_id)
            if to is None:
                continue  # an assignment on an ended link: nothing to hand over
            exists = (
                await s.execute(
                    select(FamilyAssignment.id).where(
                        FamilyAssignment.family_link_id == row.family_link_id,
                        FamilyAssignment.user_id == to,
                        FamilyAssignment.ended_at.is_(None),
                    )
                )
            ).first()
            if exists is None:
                s.add(
                    FamilyAssignment(
                        org_id=user.org_id,
                        family_link_id=row.family_link_id,
                        user_id=to,
                        role=row.role,
                        started_at=now,
                        assigned_by=me,
                    )
                )
            receivers.add(to)
        for req_id, to in plan.requests.items():
            if req_id in owed["requests"]:
                await s.execute(
                    update(InformationRequest).where(InformationRequest.id == req_id).values(assigned_to=to)
                )
                receivers.add(to)
        for task_id, to in plan.tasks.items():
            if task_id not in owed["tasks"]:
                continue
            task = (await s.execute(select(Task).where(Task.id == task_id).with_for_update())).scalar_one()
            task.owner_ref = to
            task.updated_at = now
            s.add(
                TaskHistory(
                    org_id=user.org_id,
                    task_id=task.id,
                    actor_id=me,
                    at=now,
                    changes={"owner_ref": [str(user.id), str(to)], "reason": "OFFBOARDING"},
                )
            )
            receivers.add(to)
        if receivers:  # their visible families changed
            await s.execute(
                update(PartnerUser)
                .where(PartnerUser.id.in_(receivers))
                .values(authz_version=PartnerUser.authz_version + 1)
            )

        # Pending consent requests asked by, or addressed to, the leaving user can no longer complete.
        pending = (
            await s.execute(
                select(ConsentRequest)
                .where(
                    ConsentRequest.status == ConsentStatus.PENDING,
                    (ConsentRequest.requested_by == user.id)
                    | ConsentRequest.id.in_(
                        select(ConsentRecipient.consent_request_id).where(ConsentRecipient.user_id == user.id)
                    ),
                )
                .with_for_update()
            )
        ).scalars()
        cancelled = 0
        for req in pending:
            req.status = ConsentStatus.CANCELLED
            cancelled += 1
            await events.emit(
                s,
                "partner.consent.cancelled",
                aggregate_type="consent_request",
                aggregate_id=req.id,
                org_id=req.org_id,
                family_id=req.family_id,
                data={
                    "consent_request_id": str(req.id),
                    "status": ConsentStatus.CANCELLED,
                    "requested_by": str(req.requested_by),
                },
            )

        # The account: kept for history, unable to act.
        previous = user.status
        user.status = UserStatus.OFFBOARDED
        user.offboarded_at = now
        user.authz_version += 1
        await self.identity.revoke_user_sessions(s, user.id, "OFFBOARDED")
        keys = (
            await s.execute(
                select(UserKey)
                .where(UserKey.user_id == user.id, UserKey.status != KeyStatus.REVOKED)
                .with_for_update()
            )
        ).scalars()
        for key in keys:
            key.status, key.revoked_at, key.revoked_reason, key.revoked_by = (
                KeyStatus.REVOKED,
                now,
                "OFFBOARDED",
                me,
            )
            await events.emit(
                s,
                "partner.key.revoked",
                aggregate_type="device_key",
                aggregate_id=key.id,
                org_id=user.org_id,
                data={"key_id": str(key.id), "user_id": str(user.id), "reason": "OFFBOARDED"},
            )
        held = list(
            (
                await s.execute(
                    select(Grant)
                    .where(Grant.recipient_user_id == user.id, Grant.revoked_at.is_(None))
                    .with_for_update()
                )
            ).scalars()
        )
        revoked = await self.grants.revoke(
            s, held, by_type=ActorType.PARTNER_USER, by_id=me, reason="OFFBOARDED", meta=meta
        )
        await _require_owner_left(s)

        withdrawn = sorted({g.family_id for g in revoked})
        links = dict(
            (
                await s.execute(
                    select(FamilyLink.family_id, FamilyLink.id).where(
                        FamilyLink.family_id.in_(withdrawn), FamilyLink.status != "ENDED"
                    )
                )
            )
            .tuples()
            .all()
        )
        follow_up = [
            {
                "family_id": encode_id(Prefix.FAMILY_LINK, links[f]),
                "replacement_user_id": encode_id(Prefix.USER, plan.families[links[f]]),
            }
            for f in withdrawn
            if f in links and links[f] in plan.families
        ]
        offboarding_id = await self.audit.record(
            s,
            AuditEntry(
                "user.offboarded",
                "offboard",
                Result.ALLOWED,
                ActorType.PARTNER_USER,
                actor_id=me,
                org_id=user.org_id,
                actor_roles=principal.role_codes,
                object_type="user",
                object_id=user.id,
                session_id=principal.ctx.session_id,
                reason_code=reason,
                details={
                    "previous_status": previous,
                    "families": len(owed["families"]),
                    "requests": len(owed["requests"]),
                    "tasks": len(owed["tasks"]),
                    "grants_revoked": len(revoked),
                    "consents_cancelled": cancelled,
                },
            ),
            meta,
        )
        await events.emit(
            s,
            "partner.user.offboarded",
            aggregate_type="user",
            aggregate_id=user.id,
            org_id=user.org_id,
            data={
                "user_id": str(user.id),
                "offboarded_by": str(me),
                "withdrawn_family_ids": [str(f) for f in withdrawn],
            },
        )
        return Outcome("COMPLETED", [], offboarding_id, follow_up)


def family_notice_consumer(core: CorePlatformPort) -> Consumer:
    """Tells each family whose access was withdrawn (REQ-OFF-004), through the core platform."""

    async def handle(event: Event, s: AsyncSession) -> None:
        for family in event.data.get("withdrawn_family_ids", []):
            # Raises when the core is unavailable: the broker retries, so no notice is lost.
            await core.notify_customer(uuid.UUID(family), "PARTNER_ACCESS_WITHDRAWN", {})

    return Consumer("team.offboarding_notices", "partner.user.offboarded", handle)


async def _is_owner(s: AsyncSession, user_id: uuid.UUID) -> bool:
    return (
        await s.execute(
            select(UserRole.id)
            .join(Role, Role.id == UserRole.role_id)
            .where(
                UserRole.user_id == user_id,
                UserRole.revoked_at.is_(None),
                Role.code == BuiltinRole.PARTNER_OWNER,
            )
            .limit(1)
        )
    ).first() is not None


def parse_plan(body: dict[str, Any]) -> Plan:
    """Turn the request's external IDs into a Plan; malformed IDs simply match nothing."""
    plan = Plan()
    prefixes = {
        "families": (Prefix.FAMILY_LINK, "family_link_id"),
        "requests": (Prefix.REQUEST, "request_id"),
        "tasks": (Prefix.TASK, "task_id"),
    }
    for kind, (prefix, key) in prefixes.items():
        for item in body.get(kind, []):
            item_id = decode_id(prefix, item[key])
            to = decode_id(Prefix.USER, item["to_user_id"])
            if item_id is not None and to is not None:
                getattr(plan, kind)[item_id] = to
    return plan
