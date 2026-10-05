"""Partner onboarding (T-050, T-051, T-053, T-055; REQ-ONB-001–004, REQ-ONB-011).

Flow: public application -> DRAFT organisation + INVITED owner -> invitation accepted, MFA
enrolled -> sections completed (values verified asynchronously) -> evidence uploaded ->
agreements accepted -> submitted for review (``submit``). Review and activation happen on the
admin surface (``app.modules.organisations.admin``).
"""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

from pydantic import ValidationError
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit.writer import ActorType, AuditEntry, AuditWriter, RequestMeta, Result
from app.authz.capabilities import Capability
from app.authz.pdp import PolicyDecisionPoint, Principal
from app.authz.roles import BuiltinRole, builtin_role_id
from app.core import events
from app.core.app_factory import field_errors
from app.core.clock import utcnow
from app.core.config import Settings, Surface
from app.core.db import Database, RlsContext
from app.core.errors import DomainError, ErrorCode, FieldError
from app.core.ids import Prefix, encode_id, uuid7
from app.core.rate_limit import RateLimiter
from app.core.storage import PresignedUpload
from app.modules.files.models import PartnerFile
from app.modules.files.service import FileService
from app.modules.identity.models import EmailTokenPurpose
from app.modules.identity.service import IdentityService
from app.modules.onboarding import agreements, profile, requirements, verifications
from app.modules.onboarding import schemas as sc
from app.modules.onboarding.models import AgreementKind, OnboardingApplication, Verification
from app.modules.organisations import state_machine as sm
from app.modules.organisations.models import Organisation, OrgStatus, PartnerType
from app.modules.team.models import PartnerUser, ScopeType, UserRole, UserStatus
from app.modules.tiers import service as tiers
from app.ports.bot import BotVerifier
from app.ports.email import EmailMessage, EmailSender

INVITATION_TTL = timedelta(days=7)
EDITABLE = frozenset({OrgStatus.DRAFT, OrgStatus.ADDITIONAL_INFO_REQUIRED})
EVIDENCE_CLOSED = frozenset({OrgStatus.REJECTED, OrgStatus.SUSPENDED, OrgStatus.TERMINATED})
MAX_EVIDENCE_PER_VERIFICATION = 10


async def application_of(s: AsyncSession, org_id: uuid.UUID, *, lock: bool = False) -> OnboardingApplication:
    """The organisation's application row, created on first use (orgs created before M2 have none)."""
    query = select(OnboardingApplication).where(OnboardingApplication.org_id == org_id)
    if lock:
        query = query.with_for_update()
    row = (await s.execute(query)).scalar_one_or_none()
    if row is None:
        row = OnboardingApplication(org_id=org_id, sections={}, section_status={})
        s.add(row)
        await s.flush()
    return row


class OnboardingService:
    def __init__(
        self,
        *,
        settings: Settings,
        db: Database,
        audit: AuditWriter,
        limiter: RateLimiter,
        email: EmailSender,
        identity: IdentityService,
        pdp: PolicyDecisionPoint,
        bot: BotVerifier | None,
        crypto: profile.ProfileCrypto,
        files: FileService,
    ) -> None:
        self.settings = settings
        self.db = db
        self.audit = audit
        self.limiter = limiter
        self.email = email
        self.identity = identity
        self.pdp = pdp
        self.bot = bot
        self.crypto = crypto
        self.files = files

    # ================================================================ public application (T-050)

    async def apply(self, body: sc.PartnerApplicationRequest, meta: RequestMeta) -> None:
        """Always ends in the same 202 for the caller, whether or not the email is already known."""
        email = str(body.email)
        await self.limiter.enforce("public_application_ip", meta.ip or "unknown")
        await self.limiter.enforce("public_application_email", email.lower())
        if self.bot is None:  # Turnstile not configured: refuse rather than accept unchecked
            raise DomainError(ErrorCode.SERVICE_UNAVAILABLE)
        if not await self.bot.verify(body.turnstile_token, meta.ip):
            await self.audit.record_denial(
                AuditEntry(
                    "onboarding.application_rejected",
                    "apply",
                    Result.DENIED,
                    ActorType.ANONYMOUS,
                    reason_code="BOT_CHECK_FAILED",
                ),
                meta,
            )
            raise DomainError(
                ErrorCode.VALIDATION_FAILED,
                [
                    FieldError(
                        "turnstile_token", "bot_check_failed", "Please complete the check and try again."
                    )
                ],
            )
        async with self.db.transaction(RlsContext(Surface.PARTNER, None)) as s:
            known_type = (
                await s.execute(
                    select(PartnerType.code).where(PartnerType.code == body.partner_type, PartnerType.active)
                )
            ).scalar_one_or_none()
            existing = (
                await s.execute(text("SELECT user_id FROM auth_find_login(:e)"), {"e": email})
            ).first()
        if known_type is None:
            raise DomainError(
                ErrorCode.VALIDATION_FAILED,
                [FieldError("partner_type", "unknown", "Choose a partner type from the list.")],
            )
        if existing is not None:
            await self._already_registered(email, meta)
            return
        try:
            token = await self._create_application(body, email, meta)
        except IntegrityError:  # the same email applied concurrently
            await self._already_registered(email, meta)
            return
        await self.email.send(
            EmailMessage(
                email,
                "partner_application_invitation",
                {
                    "link": f"{self.settings.public_base_url}/accept-invitation#token={token}",
                    "organisation": body.organisation_name,
                },
            )
        )

    async def _create_application(
        self, body: sc.PartnerApplicationRequest, email: str, meta: RequestMeta
    ) -> str:
        org_id, now = uuid7(), utcnow()
        async with self.db.transaction(RlsContext(Surface.PARTNER, org_id)) as s:
            tier = await tiers.default_tier(s)
            s.add(
                Organisation(
                    id=org_id,
                    legal_name=body.organisation_name,
                    display_name=body.organisation_name[:120],
                    partner_type=body.partner_type,
                    status=OrgStatus.DRAFT,
                    tier_id=tier.id,
                    website=body.website,  # stored, never fetched (REQ-SEC-008)
                    phone=body.phone,
                    email=email,
                    primary_contact={"name": body.owner_name, "email": email, "phone": body.phone},
                )
            )
            await s.flush()
            s.add(OnboardingApplication(org_id=org_id, sections={}, section_status={}))
            user = PartnerUser(
                org_id=org_id,
                email=email,
                full_name=body.owner_name,
                phone=body.phone,
                status=UserStatus.INVITED,
            )
            s.add(user)
            await s.flush()
            s.add(
                UserRole(
                    org_id=org_id,
                    user_id=user.id,
                    role_id=builtin_role_id(BuiltinRole.PARTNER_OWNER),
                    scope_type=ScopeType.ORG,
                    granted_at=now,
                )
            )
            token = await self.identity.issue_email_token(
                s, user, EmailTokenPurpose.INVITATION, INVITATION_TTL
            )
            await self.audit.record(
                s,
                AuditEntry(
                    "onboarding.application_received",
                    "apply",
                    Result.ALLOWED,
                    ActorType.ANONYMOUS,
                    org_id=org_id,
                    object_type="organisation",
                    object_id=org_id,
                    details={"partner_type": body.partner_type},
                ),
                meta,
            )
            await events.emit(
                s,
                "partner.user.invited",
                aggregate_type="user",
                aggregate_id=user.id,
                org_id=org_id,
                data={"user_id": str(user.id), "invited_by": None},
            )
        return token

    async def _already_registered(self, email: str, meta: RequestMeta) -> None:
        await self.audit.record_denial(
            AuditEntry(
                "onboarding.application_duplicate",
                "apply",
                Result.DENIED,
                ActorType.ANONYMOUS,
                reason_code="EMAIL_ALREADY_REGISTERED",
            ),
            meta,
        )
        base = self.settings.public_base_url
        await self.email.send(
            EmailMessage(
                email,
                "partner_application_account_exists",
                {"login": f"{base}/login", "reset": f"{base}/forgot-password"},
            )
        )

    # ================================================================ overview (T-051)

    async def overview(self, principal: Principal) -> sc.OnboardingOut:
        ctx = principal.ctx
        async with self.db.transaction(ctx.rls) as s:
            return await self.snapshot(s, ctx.org_id)

    async def snapshot(self, s: AsyncSession, org_id: uuid.UUID) -> sc.OnboardingOut:
        org = (await s.execute(select(Organisation).where(Organisation.id == org_id))).scalar_one()
        app = await application_of(s, org_id)
        req = requirements.for_type(org.partner_type)
        status = profile.section_status(org, app, req)
        rows = await verifications.list_for_org(s, org_id)
        file_ids = [f for row in rows for f in row.evidence_file_ids]
        files = (
            {
                f.id: f
                for f in (await s.execute(select(PartnerFile).where(PartnerFile.id.in_(file_ids)))).scalars()
            }
            if file_ids
            else {}
        )
        views = await agreements.views(s, org_id)
        missing_agreements = [
            v for v in views if v.template.kind in AgreementKind.REQUIRED_FOR_APPROVAL and not v.accepted
        ]
        can_submit = (
            org.status in EDITABLE and not profile.incomplete_required(status) and not missing_agreements
        )
        return sc.OnboardingOut(
            organisation_id=encode_id(Prefix.ORGANISATION, org.id),
            status=org.status,
            partner_type=org.partner_type,
            sections=profile.section_values(org, app, self.crypto),
            section_status={k: sc.SectionStatusOut(**v) for k, v in status.items()},
            verifications=[_verification_out(row, files) for row in rows],
            agreements=[
                sc.AgreementStatusOut(
                    template_id=encode_id(Prefix.AGREEMENT_TEMPLATE, v.template.id),
                    kind=v.template.kind,
                    version=v.template.version,
                    title=v.template.title,
                    accepted=v.accepted,
                    accepted_at=v.acceptance.accepted_at if v.acceptance else None,
                )
                for v in views
            ],
            review_questions=[sc.ReviewQuestion(**q) for q in (app.review_questions or [])]
            if org.status == OrgStatus.ADDITIONAL_INFO_REQUIRED
            else [],
            can_submit=can_submit,
            submitted_at=app.submitted_at,
        )

    # ================================================================ sections (T-051)

    async def update_section(
        self, principal: Principal, section: str, payload: dict[str, Any], meta: RequestMeta
    ) -> sc.OnboardingOut:
        model_cls = sc.SECTION_MODELS.get(section)
        if model_cls is None:
            raise DomainError(ErrorCode.RESOURCE_NOT_FOUND)
        try:
            data = model_cls.model_validate(payload)
        except ValidationError as exc:
            raise DomainError(ErrorCode.VALIDATION_FAILED, field_errors(exc.errors())) from None
        ctx = principal.ctx
        async with self.db.transaction(ctx.rls) as s:
            org = await sm.lock_org(s, ctx.org_id)
            if org.status not in EDITABLE:
                raise DomainError(ErrorCode.CONFLICT_STATE)
            await self.write_profile(s, principal, org, section=section, data=data, meta=meta)
            return await self.snapshot(s, ctx.org_id)

    async def write_profile(
        self,
        s: AsyncSession,
        principal: Principal,
        org: Organisation,
        *,
        section: str,
        data: Any,
        meta: RequestMeta,
    ) -> set[str]:
        """Shared with ``PATCH /partner/organisation``. ``org`` must be locked by the caller."""
        ctx = principal.ctx
        legal = data.model_fields_set & profile.LEGAL_IDENTITY_FIELDS
        # While the organisation is a DRAFT nothing has been reviewed, so ordinary org.update is
        # enough. Afterwards, legal identity changes need their own capability and a fresh step-up.
        if legal and org.status != OrgStatus.DRAFT:
            error = self.pdp.check(principal, Capability.ORG_LEGAL_IDENTITY_UPDATE)
            if error is not None:
                raise DomainError(error)
        app = await application_of(s, org.id, lock=True)
        changed = profile.apply_section(org, app, section, data, self.crypto)
        if not changed:
            return changed
        try:
            await s.flush()
        except IntegrityError:
            raise DomainError(
                ErrorCode.VALIDATION_FAILED,
                [
                    FieldError(
                        "pan", "already_registered", "This PAN is already registered. Contact Tijori support."
                    )
                ],
            ) from None
        if section in ("organisation", "professional"):
            await verifications.sync_profile(
                s, org, crypto=self.crypto, audit=self.audit, actor_id=ctx.user_id, meta=meta
            )
        app.section_status = profile.section_status(org, app, requirements.for_type(org.partner_type))
        await self.audit.record(
            s,
            AuditEntry(
                "org.profile_updated",
                "update_section",
                Result.ALLOWED,
                ActorType.PARTNER_USER,
                actor_id=ctx.user_id,
                org_id=org.id,
                actor_roles=principal.role_codes,
                object_type="organisation",
                object_id=org.id,
                session_id=ctx.session_id,
                details={"section": section, "fields": sorted(changed)},
            ),
            meta,
        )
        return changed

    # ================================================================ submit (T-055)

    async def submit(self, principal: Principal, meta: RequestMeta) -> sc.OnboardingOut:
        ctx = principal.ctx
        async with self.db.transaction(ctx.rls) as s:
            org = await sm.lock_org(s, ctx.org_id)
            sm.rule_for(org.status, sm.Action.SUBMIT, sm.Actor.PARTNER)  # 409 before validating
            app = await application_of(s, org.id, lock=True)
            status = profile.section_status(org, app, requirements.for_type(org.partner_type))
            errors = profile.incomplete_required(status)
            errors += [
                FieldError(f"agreements.{kind}", "required", "Accept this agreement before you submit.")
                for kind in await agreements.missing_kinds(s, org.id)
            ]
            if errors:
                raise DomainError(ErrorCode.VALIDATION_FAILED, errors)
            await sm.transition(
                s, self.audit, org, sm.Action.SUBMIT, actor=sm.Actor.PARTNER, actor_id=ctx.user_id, meta=meta
            )
            app.submitted_at, app.section_status = utcnow(), status
            return await self.snapshot(s, org.id)

    # ================================================================ evidence (T-053)

    async def request_evidence_upload(
        self, principal: Principal, body: sc.EvidenceUploadRequest, meta: RequestMeta
    ) -> tuple[PartnerFile, PresignedUpload]:
        ctx = principal.ctx
        async with self.db.transaction(ctx.rls) as s:
            org = await sm.lock_org(s, ctx.org_id)
            if org.status in EVIDENCE_CLOSED:
                raise DomainError(ErrorCode.CONFLICT_STATE)
            row = (
                await s.execute(
                    select(Verification)
                    .where(Verification.org_id == org.id, Verification.type == body.verification_type)
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if row is None:
                raise DomainError(
                    ErrorCode.VALIDATION_FAILED,
                    [
                        FieldError(
                            "verification_type", "no_details", "Enter these details before uploading proof."
                        )
                    ],
                )
            if len(row.evidence_file_ids) >= MAX_EVIDENCE_PER_VERIFICATION:
                raise DomainError(
                    ErrorCode.VALIDATION_FAILED,
                    [
                        FieldError(
                            "verification_type", "too_many_files", "You can upload up to 10 files here."
                        )
                    ],
                )
            file_row, upload = await self.files.request_upload(
                s,
                org_id=org.id,
                user_id=ctx.user_id,
                purpose="ONBOARDING_EVIDENCE",
                content_type=body.content_type,
                size_bytes=body.size_bytes,
            )
            await s.flush()
            row.evidence_file_ids = [*row.evidence_file_ids, file_row.id]
            await self.audit.record(
                s,
                AuditEntry(
                    "onboarding.evidence_requested",
                    "upload",
                    Result.ALLOWED,
                    ActorType.PARTNER_USER,
                    actor_id=ctx.user_id,
                    org_id=org.id,
                    object_type="file",
                    object_id=file_row.id,
                    session_id=ctx.session_id,
                    details={"verification_type": body.verification_type},
                ),
                meta,
            )
        return file_row, upload

    async def confirm_evidence(self, principal: Principal, file_id: uuid.UUID) -> PartnerFile:
        async with self.db.transaction(principal.ctx.rls) as s:
            await self._evidence(s, file_id)
            return await self.files.mark_uploaded(s, file_id)

    async def evidence_download(self, principal: Principal, file_id: uuid.UUID, meta: RequestMeta) -> str:
        ctx = principal.ctx
        async with self.db.transaction(ctx.rls) as s:
            await self._evidence(s, file_id)
            url = await self.files.download_url(s, file_id)
            await self.audit.record(
                s,
                AuditEntry(
                    "onboarding.evidence_downloaded",
                    "download",
                    Result.ALLOWED,
                    ActorType.PARTNER_USER,
                    actor_id=ctx.user_id,
                    org_id=ctx.org_id,
                    object_type="file",
                    object_id=file_id,
                    session_id=ctx.session_id,
                ),
                meta,
            )
        return url

    @staticmethod
    async def _evidence(s: AsyncSession, file_id: uuid.UUID) -> PartnerFile:
        row = (await s.execute(select(PartnerFile).where(PartnerFile.id == file_id))).scalar_one_or_none()
        if row is None or row.purpose != "ONBOARDING_EVIDENCE":
            raise DomainError(ErrorCode.RESOURCE_NOT_FOUND)
        return row


def _verification_out(row: Verification, files: dict[uuid.UUID, PartnerFile]) -> sc.VerificationOut:
    return sc.VerificationOut(
        id=encode_id(Prefix.VERIFICATION, row.id),
        type=row.type,
        status=row.status,
        verified_at=row.verified_at,
        evidence=[
            sc.EvidenceOut(
                id=encode_id(Prefix.FILE, f.id),
                content_type=f.content_type,
                size_bytes=f.size_bytes,
                status=f.status,
                created_at=f.created_at,
            )
            for fid in row.evidence_file_ids
            if (f := files.get(fid)) is not None
        ],
    )
