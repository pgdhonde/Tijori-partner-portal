"""Family invitations (partner side) and link decisions (customer side) (T-071, REQ-LINK-001–004).

* A partner invites by email or phone. The partner never learns whether that person is already a
  Tijori customer: the response and the stored record are the same either way (no enumeration).
  Existing customers see the invitation in the Tijori app; others get a sign-up link carrying a
  one-time claim token that binds the link to their family once they sign up.
* Until a family owner accepts, the partner sees only what it typed itself (REQ-LINK-002).
* Accepting records the summary scope the family agreed to share; that is the consent record
  for the safe summary (REQ-LINK-003). Pausing or ending hides the family at once (REQ-LINK-004).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit.writer import ActorType, AuditEntry, AuditWriter, RequestMeta, Result
from app.authz.customer_context import CustomerContext
from app.authz.pdp import Principal
from app.core import events
from app.core.clock import utcnow
from app.core.consumer import Consumer
from app.core.db import Database, set_org, use_org, use_system
from app.core.errors import DomainError, ErrorCode, FieldError
from app.core.events import Event
from app.core.ids import uuid7
from app.core.kms import BlindIndex, FieldCipher
from app.core.rate_limit import RateLimiter
from app.modules.families import links
from app.modules.families.links import LinkAction, LinkActor
from app.modules.families.models import FamilyLink, LinkOrigin, LinkStatus
from app.modules.identity.tokens import hash_secret, new_compound, parse_compound
from app.modules.organisations.models import Organisation, OrgStatus
from app.modules.tiers import service as tiers
from app.ports.core_platform import CorePlatformPort, InviteContact

INVITATION_TTL = timedelta(days=30)
KIND_LINK_CLAIM = "lk"
EXPIRY_JOB = "families.expire_invitations"


ORG_PUBLIC = (
    Organisation.id,
    Organisation.display_name,
    Organisation.partner_type,
    Organisation.status,
    Organisation.verification_status,
)


@dataclass(frozen=True)
class OrgPublic:
    id: uuid.UUID
    display_name: str
    partner_type: str
    status: str
    verification_status: str


@dataclass(frozen=True)
class InvitationInput:
    display_name: str
    email: str | None
    phone: str | None
    message: str | None
    purpose_code: str


def mask_contact(contact: str) -> str:
    if "@" in contact:
        local, _, domain = contact.partition("@")
        return f"{local[:1]}***@{domain}"
    return f"{contact[:3]}******{contact[-2:]}"


class FamilyService:
    def __init__(
        self,
        *,
        db: Database,
        audit: AuditWriter,
        cipher: FieldCipher,
        blind_index: BlindIndex,
        limiter: RateLimiter,
        core: CorePlatformPort,
    ) -> None:
        self.db = db
        self.audit = audit
        self.cipher = cipher
        self.blind_index = blind_index
        self.limiter = limiter
        self.core = core

    # ================================================================ partner: invitations

    def contact_of(self, link: FamilyLink) -> str | None:
        if link.invitation_contact_enc is None:
            return None
        return self.cipher.decrypt(
            link.invitation_contact_enc, context=f"link-contact:{link.id}".encode()
        ).decode()

    async def invite(
        self, s: AsyncSession, principal: Principal, body: InvitationInput, meta: RequestMeta
    ) -> FamilyLink:
        """Runs inside the caller's (idempotency-guarded) transaction."""
        ctx = principal.ctx
        await self.limiter.enforce("family_invite_user", str(ctx.user_id))
        contact = (body.email or body.phone or "").strip().lower()
        bidx = self.blind_index.compute(contact, domain="family-invite-contact")
        existing = (
            await s.execute(
                select(FamilyLink).where(
                    FamilyLink.invitation_contact_bidx == bidx,
                    FamilyLink.status == LinkStatus.PENDING_CUSTOMER_ACCEPTANCE,
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            return existing  # inviting the same person twice is harmless
        org = (
            await s.execute(select(Organisation).where(Organisation.id == ctx.org_id).with_for_update())
        ).scalar_one()
        live = (
            await s.execute(
                select(func.count()).select_from(FamilyLink).where(FamilyLink.status != LinkStatus.ENDED)
            )
        ).scalar_one()
        await tiers.require(s, ctx.org_id, "max_active_families", live + 1)

        link_id, now = uuid7(), utcnow()
        claim = new_compound(KIND_LINK_CLAIM, ctx.org_id, link_id)
        # Core decides how to reach the person; it tells us the family only if they are a customer.
        family_id = await self.core.invite_to_link(
            InviteContact(email=body.email, phone=body.phone),
            organisation_name=org.display_name,
            claim_token=claim.encode(),
            message=body.message,
        )
        if family_id is not None:
            taken = (
                await s.execute(
                    select(FamilyLink.id).where(
                        FamilyLink.family_id == family_id, FamilyLink.status != LinkStatus.ENDED
                    )
                )
            ).first()
            if taken:
                family_id = None  # already linked: keep the record unbound rather than reveal it
        link = FamilyLink(
            id=link_id,
            org_id=ctx.org_id,
            family_id=family_id,
            origin=LinkOrigin.REFERRAL,
            status=LinkStatus.PENDING_CUSTOMER_ACCEPTANCE,
            invited_by=ctx.user_id,
            invitation_display_name=body.display_name,
            invitation_contact_enc=self.cipher.encrypt(
                contact.encode(), context=f"link-contact:{link_id}".encode()
            ),
            invitation_contact_bidx=bidx,
            invitation_message=body.message,
            purpose_code=body.purpose_code,
            claim_token_hash=claim.secret_hash,
            invitation_expires_at=now + INVITATION_TTL,
        )
        s.add(link)
        try:
            await s.flush()
        except IntegrityError:
            raise DomainError(ErrorCode.CONFLICT_STATE) from None
        await self.audit.record(
            s,
            AuditEntry(
                "family.invited",
                "invite",
                Result.ALLOWED,
                ActorType.PARTNER_USER,
                actor_id=ctx.user_id,
                org_id=ctx.org_id,
                actor_roles=principal.role_codes,
                object_type="family_link",
                object_id=link.id,
                session_id=ctx.session_id,
                purpose_code=body.purpose_code,
            ),
            meta,
        )
        await events.emit(
            s,
            "partner.link.created",
            aggregate_type="family_link",
            aggregate_id=link.id,
            aggregate_version=1,
            org_id=ctx.org_id,
            data={
                "link_id": str(link.id),
                "from_status": None,
                "to_status": link.status,
                "actor_type": "PARTNER",
            },
        )
        return link

    async def cancel(self, principal: Principal, link_id: uuid.UUID, meta: RequestMeta) -> FamilyLink:
        ctx = principal.ctx
        async with self.db.transaction(ctx.rls) as s:
            link = (
                await s.execute(select(FamilyLink).where(FamilyLink.id == link_id).with_for_update())
            ).scalar_one_or_none()
            if link is None or link.status != LinkStatus.PENDING_CUSTOMER_ACCEPTANCE:
                raise DomainError(ErrorCode.RESOURCE_NOT_FOUND)
            await links.transition(
                s,
                self.audit,
                link,
                LinkAction.CANCEL,
                actor=LinkActor.PARTNER,
                actor_id=ctx.user_id,
                meta=meta,
                reason="CANCELLED_BY_PARTNER",
            )
            return link

    # ================================================================ customer: links of my family

    async def customer_links(self, ctx: CustomerContext) -> list[tuple[FamilyLink, OrgPublic]]:
        """Links of the customer's own family, with each organisation's *public* identity only
        (the customer database role cannot read any other organisation column)."""
        async with self.db.transaction(ctx.rls()) as s:
            rows = (
                await s.execute(
                    select(FamilyLink, *ORG_PUBLIC)
                    .join(Organisation, Organisation.id == FamilyLink.org_id)
                    .where(FamilyLink.family_id == ctx.family_id)
                    .order_by(FamilyLink.created_at.desc())
                )
            ).all()
        return [(row[0], OrgPublic(*row[1:])) for row in rows]

    async def claim(self, ctx: CustomerContext, token_value: str) -> uuid.UUID:
        """Bind an invitation sent to a not-yet-customer to the family that signed up with it."""
        await self.limiter.enforce("customer_link_claim", str(ctx.customer_id))
        token = parse_compound(KIND_LINK_CLAIM, token_value)
        if token is None:
            raise DomainError(ErrorCode.RESOURCE_NOT_FOUND)
        async with self.db.transaction(ctx.rls()) as s:
            org_id = (
                await s.execute(
                    text("SELECT tj_claim_family_link(:l, :h, :f)"),
                    {"l": token.row_id, "h": hash_secret(token.secret), "f": ctx.family_id},
                )
            ).scalar_one_or_none()
            if org_id is None or org_id != token.org_id:
                raise DomainError(ErrorCode.RESOURCE_NOT_FOUND)
            await set_org(s, org_id)
            await self.audit.record(
                s,
                AuditEntry(
                    "family.link_claimed",
                    "claim",
                    Result.ALLOWED,
                    ActorType.CUSTOMER,
                    actor_id=ctx.customer_id,
                    org_id=org_id,
                    family_id=ctx.family_id,
                    object_type="family_link",
                    object_id=token.row_id,
                ),
                ctx.meta,
            )
        return token.row_id

    async def decide(
        self,
        ctx: CustomerContext,
        link_id: uuid.UUID,
        action: LinkAction,
        *,
        scope: dict[str, Any] | None = None,
    ) -> FamilyLink:
        async with self.db.transaction(ctx.rls()) as s:
            link = (
                await s.execute(select(FamilyLink).where(FamilyLink.id == link_id).with_for_update())
            ).scalar_one_or_none()
            if link is None or link.family_id != ctx.family_id:
                raise DomainError(ErrorCode.RESOURCE_NOT_FOUND)
            await set_org(s, link.org_id)  # the audit and outbox rows belong to that organisation
            if action in (LinkAction.ACCEPT, LinkAction.RESUME):
                org_status = (
                    await s.execute(select(Organisation.status).where(Organisation.id == link.org_id))
                ).scalar_one()
                if org_status != OrgStatus.ACTIVE:
                    raise DomainError(ErrorCode.CONFLICT_STATE)  # cannot link to an inactive partner
            if (
                action is LinkAction.ACCEPT
                and link.invitation_expires_at
                and link.invitation_expires_at <= utcnow()
            ):
                raise DomainError(ErrorCode.CONFLICT_STATE)
            await links.transition(
                s,
                self.audit,
                link,
                action,
                actor=LinkActor.CUSTOMER,
                actor_id=ctx.customer_id,
                meta=ctx.meta,
                reason={LinkAction.DECLINE: "DECLINED_BY_FAMILY", LinkAction.END: "ENDED_BY_FAMILY"}.get(
                    action
                ),
                scope=links.normalise_scope(scope) if action is LinkAction.ACCEPT else None,
            )
            await s.flush()
            return link

    # ================================================================ system: invitation expiry

    async def expire_invitations(self, s: AsyncSession) -> int:
        """Worker job: end invitations not answered within 30 days (design §15.3)."""
        await use_system(s)
        due = (
            await s.execute(
                select(FamilyLink.id, FamilyLink.org_id).where(
                    FamilyLink.status == LinkStatus.PENDING_CUSTOMER_ACCEPTANCE,
                    FamilyLink.invitation_expires_at <= utcnow(),
                )
            )
        ).all()
        for link_id, org_id in due:
            await use_org(s, org_id)
            link = (
                await s.execute(select(FamilyLink).where(FamilyLink.id == link_id).with_for_update())
            ).scalar_one()
            if link.status == LinkStatus.PENDING_CUSTOMER_ACCEPTANCE:
                await links.transition(
                    s,
                    self.audit,
                    link,
                    LinkAction.EXPIRE,
                    actor=LinkActor.SYSTEM,
                    actor_id=None,
                    meta=RequestMeta(),
                    reason="INVITATION_EXPIRED",
                )
        return len(due)

    def expiry_consumer(self) -> Consumer:
        async def handle(event: Event, s: AsyncSession) -> None:
            if event.data.get("job") == EXPIRY_JOB:
                await self.expire_invitations(s)

        return Consumer("families.invitation_expiry", "system.job.due", handle)


def contact_field_error() -> DomainError:
    return DomainError(
        ErrorCode.VALIDATION_FAILED,
        [FieldError("email", "required", "Enter an email address or a mobile number.")],
    )
