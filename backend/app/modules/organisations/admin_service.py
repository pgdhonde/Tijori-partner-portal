"""Tijori staff actions on partner organisations (T-056, REQ-ONB-005/008/010, design §10.1, §13.6).

Reads use the admin cross-organisation read policy; every change runs with the target
organisation's RLS context, so the tenant policy still guards each write. Every action is
audited with ``actor_type=ADMIN`` and the admin's identity from the admin IdP token.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit.writer import ActorType, AuditEntry, AuditWriter, Result
from app.authz.admin_context import AdminContext
from app.authz.roles import BuiltinRole, builtin_role_id
from app.core.clock import utcnow
from app.core.db import Database
from app.core.errors import DomainError, ErrorCode, FieldError
from app.modules.onboarding import agreements, requirements, verifications
from app.modules.onboarding.service import application_of
from app.modules.organisations import state_machine as sm
from app.modules.organisations.models import Organisation, OrgStatus
from app.modules.team.models import PartnerUser, UserRole, UserStatus
from app.modules.tiers.models import Tier
from app.ports.email import EmailMessage, EmailSender

A = sm.Action

# Email sent to the organisation's Owners after each decision.
NOTIFY = {
    A.REQUEST_INFO: "onboarding_info_requested",
    A.APPROVE: "onboarding_approved",
    A.REJECT: "onboarding_rejected",
    A.ACTIVATE: "organisation_activated",
    A.SUSPEND: "organisation_suspended",
    A.REINSTATE: "organisation_reinstated",
    A.TERMINATE: "organisation_terminated",
}


def admin_entry(
    ctx: AdminContext, event: str, action: str, org_id: uuid.UUID | None, **kwargs: Any
) -> AuditEntry:
    return AuditEntry(
        event,
        action,
        Result.ALLOWED,
        ActorType.ADMIN,
        actor_id=ctx.admin_id,
        org_id=org_id,
        actor_roles=ctx.roles,
        **kwargs,
    )


async def owner_emails(s: AsyncSession, org_id: uuid.UUID) -> list[str]:
    return list(
        (
            await s.execute(
                select(PartnerUser.email)
                .join(UserRole, UserRole.user_id == PartnerUser.id)
                .where(
                    PartnerUser.org_id == org_id,
                    UserRole.role_id == builtin_role_id(BuiltinRole.PARTNER_OWNER),
                    UserRole.revoked_at.is_(None),
                    PartnerUser.status == UserStatus.ACTIVE,
                )
            )
        ).scalars()
    )


class AdminOrgService:
    def __init__(self, db: Database, audit: AuditWriter, email: EmailSender) -> None:
        self.db = db
        self.audit = audit
        self.email = email

    async def list_orgs(
        self, ctx: AdminContext, *, status: str | None, limit: int, before: datetime | None
    ) -> list[tuple[Organisation, datetime | None]]:
        async with self.db.transaction(ctx.rls()) as s:
            from app.modules.onboarding.models import OnboardingApplication  # noqa: PLC0415

            query = (
                select(Organisation, OnboardingApplication.submitted_at)
                .join(OnboardingApplication, OnboardingApplication.org_id == Organisation.id, isouter=True)
                .order_by(Organisation.created_at.desc(), Organisation.id.desc())
                .limit(limit)
            )
            if status:
                query = query.where(Organisation.status == status)
            if before:
                query = query.where(Organisation.created_at < before)
            return [(org, submitted) for org, submitted in (await s.execute(query)).all()]

    async def transition(
        self,
        ctx: AdminContext,
        org_id: uuid.UUID,
        action: sm.Action,
        *,
        reason_code: str | None = None,
        reason: str | None = None,
        questions: list[dict[str, Any]] | None = None,
    ) -> Organisation:
        async with self.db.transaction(ctx.rls(org_id)) as s:
            org = await sm.lock_org(s, org_id)
            sm.rule_for(org.status, action, sm.Actor.ADMIN)  # 409 before checking preconditions
            app = await application_of(s, org_id, lock=True)
            now = utcnow()
            if action is A.APPROVE:
                await self._check_approvable(s, org)
                app.decision, app.decided_by_admin, app.decided_at, app.decision_reason = (
                    "APPROVED",
                    ctx.admin_id,
                    now,
                    reason,
                )
            elif action is A.REJECT:
                app.decision, app.decided_by_admin, app.decided_at, app.decision_reason = (
                    "REJECTED",
                    ctx.admin_id,
                    now,
                    reason,
                )
            elif action is A.REQUEST_INFO:
                app.review_questions = questions or []
            elif action is A.ACTIVATE and app.training_attested_at is None:
                raise DomainError(ErrorCode.CERTIFICATION_REQUIRED)
            elif action is A.REOPEN:
                app.decision = app.decided_by_admin = app.decided_at = app.decision_reason = None
                app.submitted_at = None
            await sm.transition(
                s,
                self.audit,
                org,
                action,
                actor=sm.Actor.ADMIN,
                actor_id=ctx.admin_id,
                meta=ctx.meta,
                reason_code=reason_code,
                reason=reason,
            )
            recipients = await owner_emails(s, org_id) if action in NOTIFY else []
        for address in recipients:
            await self.email.send(EmailMessage(address, NOTIFY[action], {"organisation": org.display_name}))
        return org

    async def _check_approvable(self, s: AsyncSession, org: Organisation) -> None:
        """Approval needs every mandatory verification VERIFIED, agreements accepted and a tier."""
        req = requirements.for_type(org.partner_type)
        errors = [
            FieldError(f"verifications.{kind}", "not_verified", "This verification is not complete.")
            for kind in await verifications.missing_for_approval(s, org.id, req.verifications)
        ]
        errors += [
            FieldError(
                f"agreements.{kind}", "not_accepted", "The organisation has not accepted this agreement."
            )
            for kind in await agreements.missing_kinds(s, org.id)
        ]
        if org.tier_id is None:
            errors.append(FieldError("tier", "required", "Assign a tier before approving."))
        if errors:
            raise DomainError(ErrorCode.VALIDATION_FAILED, errors)

    async def attest_training(self, ctx: AdminContext, org_id: uuid.UUID) -> None:
        """P1 training gate: a reviewer records that the organisation completed onboarding training."""
        async with self.db.transaction(ctx.rls(org_id)) as s:
            org = await sm.lock_org(s, org_id)
            if org.status not in (OrgStatus.UNDER_REVIEW, OrgStatus.APPROVED):
                raise DomainError(ErrorCode.CONFLICT_STATE)
            app = await application_of(s, org_id, lock=True)
            if app.training_attested_at is None:
                app.training_attested_at, app.training_attested_by_admin = utcnow(), ctx.admin_id
                await self.audit.record(
                    s,
                    admin_entry(
                        ctx,
                        "org.training_attested",
                        "attest_training",
                        org_id,
                        object_type="organisation",
                        object_id=org_id,
                    ),
                    ctx.meta,
                )

    async def set_tier(self, ctx: AdminContext, org_id: uuid.UUID, tier_id: uuid.UUID) -> Tier:
        async with self.db.transaction(ctx.rls(org_id)) as s:
            org = await sm.lock_org(s, org_id)
            tier = (
                await s.execute(select(Tier).where(Tier.id == tier_id, Tier.status == "ACTIVE"))
            ).scalar_one_or_none()
            if tier is None:
                raise DomainError(
                    ErrorCode.VALIDATION_FAILED, [FieldError("tier_id", "unknown", "Choose an active tier.")]
                )
            previous = org.tier_id
            org.tier_id = tier.id
            org.authz_version += 1
            await self.audit.record(
                s,
                admin_entry(
                    ctx,
                    "org.tier_changed",
                    "set_tier",
                    org_id,
                    object_type="organisation",
                    object_id=org_id,
                    details={
                        "from": str(previous) if previous else None,
                        "to": f"{tier.code}:{tier.version}",
                    },
                ),
                ctx.meta,
            )
            return tier

    async def user_count(self, ctx: AdminContext, org_id: uuid.UUID) -> int:
        async with self.db.transaction(ctx.rls()) as s:
            return int(
                (
                    await s.execute(
                        select(func.count()).select_from(PartnerUser).where(PartnerUser.org_id == org_id)
                    )
                ).scalar_one()
            )
