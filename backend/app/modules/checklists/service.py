"""Onboarding checklists (T-077, T-078; REQ-CHK-001–005).

* A link becoming ACTIVE instantiates the organisation's checklist template (its own newest
  version, else Tijori's default), pinned to that version.
* ``SYSTEM_SIGNAL`` items are completed only by customer-side core events. No partner request can
  complete them: verifying contacts, adding members, trusted contacts and sharing are the
  family's own actions (REQ-CHK-003, REQ-CHK-005).
* Partners assign items, complete their own ``PARTNER_REVIEW`` items, mark finished items
  reviewed, comment, and send at most one reminder per item per 24 hours. Reminder wording comes
  from Tijori's templates, never from partner-written text.
"""

from __future__ import annotations

import functools
import json
import pathlib
import uuid
from datetime import timedelta
from typing import Any

from jsonschema import Draft202012Validator
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit.writer import ActorType, AuditEntry, AuditWriter, RequestMeta, Result
from app.authz.pdp import Principal
from app.core.clock import utcnow
from app.core.consumer import Consumer
from app.core.db import use_org, use_system
from app.core.errors import DomainError, ErrorCode, FieldError
from app.core.events import Event
from app.modules.checklists.models import (
    ChecklistComment,
    ChecklistItem,
    FamilyChecklist,
    ItemSource,
    ItemStatus,
    OnboardingTemplate,
)
from app.modules.families.models import FamilyLink, FamilySnapshot, LinkStatus
from app.modules.organisations.models import Organisation
from app.modules.team.models import PartnerUser, UserStatus
from app.ports.core_platform import CorePlatformPort

SCHEMA_PATH = pathlib.Path(__file__).with_name("template.schema.json")
REMINDER_INTERVAL = timedelta(hours=24)
DEFAULT_CODE = "DEFAULT"
# Onboarding stage shown in the family list, from the furthest completed customer milestone.
STAGES = (
    ("account.created", "ACCOUNT_CREATED"),
    ("contact.email_verified", "CONTACT_VERIFIED"),
    ("members.added", "MEMBERS_ADDED"),
    ("trusted_contact.added", "TRUSTED_CONTACT_ADDED"),
    ("sharing.reviewed", "SHARING_REVIEWED"),
)


@functools.cache
def _validator() -> Draft202012Validator:
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema)


def validate_template_items(items: list[dict[str, Any]]) -> None:
    errors = sorted(_validator().iter_errors({"items": items}), key=lambda e: list(e.path))
    if errors:
        raise ValueError(f"invalid checklist template: {errors[0].message}")


def onboarding_stage(items: list[ChecklistItem]) -> str:
    done = {i.item_code for i in items if i.status != ItemStatus.PENDING}
    if items and len(done) == len(items):
        return "COMPLETE"
    stage = "INVITED"
    for code, name in STAGES:
        if code in done:
            stage = name
    return stage


class ChecklistService:
    def __init__(self, audit: AuditWriter, core: CorePlatformPort) -> None:
        self.audit = audit
        self.core = core

    # ---------------------------------------------------------------- instantiation (worker)

    async def template_for(self, s: AsyncSession, org_id: uuid.UUID) -> OnboardingTemplate:
        rows = (
            await s.execute(
                select(OnboardingTemplate)
                .where(OnboardingTemplate.code == DEFAULT_CODE, OnboardingTemplate.status == "ACTIVE")
                .order_by(OnboardingTemplate.org_id.is_(None), OnboardingTemplate.version.desc())
            )
        ).scalars()
        template = next(iter(rows), None)
        if template is None:  # seeded by migration 0012; absence is a broken deployment
            raise DomainError(ErrorCode.SERVICE_UNAVAILABLE)
        validate_template_items(template.items)
        return template

    async def instantiate(self, s: AsyncSession, link: FamilyLink) -> FamilyChecklist | None:
        """Idempotent: a link has at most one checklist (uq on family_link_id)."""
        existing = (
            await s.execute(select(FamilyChecklist).where(FamilyChecklist.family_link_id == link.id))
        ).scalar_one_or_none()
        if existing is not None or link.status != LinkStatus.ACTIVE:
            return existing
        template = await self.template_for(s, link.org_id)
        now = utcnow()
        start = link.accepted_at or now
        checklist = FamilyChecklist(
            org_id=link.org_id,
            family_link_id=link.id,
            template_id=template.id,
            template_version=template.version,
            created_at=now,
        )
        s.add(checklist)
        await s.flush()
        for position, item in enumerate(template.items):
            offset = item.get("due_offset_days")
            # The family account necessarily exists once a link is accepted.
            already = item.get("signal") == "core.family.created"
            s.add(
                ChecklistItem(
                    org_id=link.org_id,
                    checklist_id=checklist.id,
                    item_code=item["code"],
                    position=position,
                    label=item["label"],
                    source=item["source"],
                    signal=item.get("signal"),
                    status=ItemStatus.DONE if already else ItemStatus.PENDING,
                    completed_at=now if already else None,
                    due_at=start + timedelta(days=offset) if offset else None,
                )
            )
        await s.flush()
        await self._sync_stage(s, link.id, checklist.id)
        return checklist

    async def items_of(self, s: AsyncSession, checklist_id: uuid.UUID) -> list[ChecklistItem]:
        return list(
            (
                await s.execute(
                    select(ChecklistItem)
                    .where(ChecklistItem.checklist_id == checklist_id)
                    .order_by(ChecklistItem.position)
                )
            ).scalars()
        )

    async def _sync_stage(self, s: AsyncSession, link_id: uuid.UUID, checklist_id: uuid.UUID) -> None:
        stage = onboarding_stage(await self.items_of(s, checklist_id))
        await s.execute(
            update(FamilySnapshot)
            .where(FamilySnapshot.family_link_id == link_id)
            .values(onboarding_stage=stage)
        )

    async def apply_signal(self, s: AsyncSession, family_id: uuid.UUID, signal: str) -> int:
        """Worker: a customer-side core event completes matching SYSTEM_SIGNAL items, in every
        organisation linked to the family."""
        await use_system(s)
        linked = (
            await s.execute(
                select(FamilyLink.id, FamilyLink.org_id).where(
                    FamilyLink.family_id == family_id,
                    FamilyLink.status.in_((LinkStatus.ACTIVE, LinkStatus.PAUSED)),
                )
            )
        ).all()
        completed = 0
        now = utcnow()
        for link_id, org_id in linked:
            await use_org(s, org_id)
            checklist = (
                await s.execute(select(FamilyChecklist).where(FamilyChecklist.family_link_id == link_id))
            ).scalar_one_or_none()
            if checklist is None:
                continue
            items = (
                (
                    await s.execute(
                        select(ChecklistItem)
                        .where(
                            ChecklistItem.checklist_id == checklist.id,
                            ChecklistItem.source == ItemSource.SYSTEM_SIGNAL,
                            ChecklistItem.signal == signal,
                            ChecklistItem.status == ItemStatus.PENDING,
                        )
                        .with_for_update()
                    )
                )
                .scalars()
                .all()
            )
            for item in items:
                item.status, item.completed_at = ItemStatus.DONE, now
                completed += 1
                await self.audit.record(
                    s,
                    AuditEntry(
                        "checklist.item_completed",
                        "system_signal",
                        Result.ALLOWED,
                        ActorType.SYSTEM,
                        org_id=org_id,
                        family_id=family_id,
                        object_type="checklist_item",
                        object_id=item.id,
                        reason_code=signal.upper().replace(".", "_"),
                    ),
                    RequestMeta(),
                )
            if items:
                await s.flush()
                await self._sync_stage(s, link_id, checklist.id)
        return completed

    def activation_consumer(self) -> Consumer:
        async def handle(event: Event, s: AsyncSession) -> None:
            link = (
                await s.execute(select(FamilyLink).where(FamilyLink.id == uuid.UUID(event.data["link_id"])))
            ).scalar_one_or_none()
            if link is not None:
                await self.instantiate(s, link)

        return Consumer("checklists.instantiate", "partner.link.activated", handle)

    def signal_consumer(self) -> Consumer:
        async def handle(event: Event, s: AsyncSession) -> None:
            family_id = event.family_id or uuid.UUID(event.data["family_id"])
            await self.apply_signal(s, family_id, event.type)

        return Consumer("checklists.signals", "core.#", handle)

    # ---------------------------------------------------------------- partner actions (T-078)

    async def _item(self, s: AsyncSession, checklist: FamilyChecklist, item_id: uuid.UUID) -> ChecklistItem:
        item = (
            await s.execute(
                select(ChecklistItem)
                .where(ChecklistItem.id == item_id, ChecklistItem.checklist_id == checklist.id)
                .with_for_update()
            )
        ).scalar_one_or_none()
        if item is None:
            raise DomainError(ErrorCode.RESOURCE_NOT_FOUND)
        return item

    def _entry(
        self, principal: Principal, link: FamilyLink, action: str, item: ChecklistItem, **details: Any
    ) -> AuditEntry:
        ctx = principal.ctx
        return AuditEntry(
            "checklist.item_updated",
            action,
            Result.ALLOWED,
            ActorType.PARTNER_USER,
            actor_id=ctx.user_id,
            org_id=ctx.org_id,
            actor_roles=principal.role_codes,
            family_id=link.family_id,
            object_type="checklist_item",
            object_id=item.id,
            session_id=ctx.session_id,
            details={"item_code": item.item_code, **details},
        )

    async def update_item(
        self,
        s: AsyncSession,
        principal: Principal,
        link: FamilyLink,
        checklist: FamilyChecklist,
        item_id: uuid.UUID,
        *,
        sent: set[str],
        assigned_to: uuid.UUID | None,
        status: str | None,
        meta: RequestMeta,
    ) -> ChecklistItem:
        item = await self._item(s, checklist, item_id)
        now = utcnow()
        if "assigned_to" in sent:
            if assigned_to is not None:
                active = (
                    await s.execute(
                        select(PartnerUser.id).where(
                            PartnerUser.id == assigned_to, PartnerUser.status == UserStatus.ACTIVE
                        )
                    )
                ).first()
                if not active:
                    raise DomainError(
                        ErrorCode.VALIDATION_FAILED,
                        [FieldError("assigned_to", "unknown", "Choose an active member of your team.")],
                    )
            item.assigned_to = assigned_to
            await self.audit.record(s, self._entry(principal, link, "assign", item), meta)
        if status is not None and status != item.status:
            if status == ItemStatus.REVIEWED:
                if item.status != ItemStatus.DONE:
                    raise DomainError(ErrorCode.CONFLICT_STATE)  # only finished items can be reviewed
                item.status, item.reviewed_by, item.reviewed_at = (
                    ItemStatus.REVIEWED,
                    principal.ctx.user_id,
                    now,
                )
            elif item.source == ItemSource.SYSTEM_SIGNAL:
                # REQ-CHK-005: the family completes these in the Tijori app; partners cannot.
                raise DomainError(
                    ErrorCode.VALIDATION_FAILED,
                    [
                        FieldError(
                            "status", "customer_action", "The family completes this step in the Tijori app."
                        )
                    ],
                )
            elif status == ItemStatus.DONE and item.status == ItemStatus.PENDING:
                item.status, item.completed_at = ItemStatus.DONE, now
            elif status == ItemStatus.PENDING and item.status == ItemStatus.DONE:
                item.status, item.completed_at = ItemStatus.PENDING, None
            else:
                raise DomainError(ErrorCode.CONFLICT_STATE)
            await self.audit.record(s, self._entry(principal, link, "set_status", item, status=status), meta)
            await s.flush()
            await self._sync_stage(s, link.id, checklist.id)
        return item

    async def remind(
        self,
        s: AsyncSession,
        principal: Principal,
        *,
        link: FamilyLink,
        checklist: FamilyChecklist,
        item_id: uuid.UUID,
        meta: RequestMeta,
    ) -> ChecklistItem:
        item = await self._item(s, checklist, item_id)
        if (
            item.source != ItemSource.SYSTEM_SIGNAL
            or item.status != ItemStatus.PENDING
            or link.family_id is None
        ):
            raise DomainError(ErrorCode.CONFLICT_STATE)  # only pending customer steps can be reminded
        now = utcnow()
        if item.last_reminder_at and now - item.last_reminder_at < REMINDER_INTERVAL:
            retry = int((REMINDER_INTERVAL - (now - item.last_reminder_at)).total_seconds())
            raise DomainError(ErrorCode.RATE_LIMITED, headers={"Retry-After": str(retry)})
        org_name = (
            await s.execute(select(Organisation.display_name).where(Organisation.id == link.org_id))
        ).scalar_one()
        item.last_reminder_at = now
        await self.audit.record(s, self._entry(principal, link, "remind", item), meta)
        await s.flush()
        # Template-driven: the family sees Tijori's wording for this step, not partner text.
        await self.core.notify_customer(
            link.family_id, "checklist_reminder", {"item_code": item.item_code, "organisation": org_name}
        )
        return item

    async def comment(
        self,
        s: AsyncSession,
        principal: Principal,
        *,
        link: FamilyLink,
        checklist: FamilyChecklist,
        item_id: uuid.UUID,
        body: str,
        meta: RequestMeta,
    ) -> ChecklistComment:
        item = await self._item(s, checklist, item_id)
        row = ChecklistComment(
            org_id=principal.ctx.org_id,
            item_id=item.id,
            author_id=principal.ctx.user_id,
            body=body,
            created_at=utcnow(),
        )
        s.add(row)
        await s.flush()
        await self.audit.record(s, self._entry(principal, link, "comment", item), meta)
        return row
