"""Consent requests: the partner asks, the family decides (T-089, T-090; REQ-CONS-001–009).

Creating a request checks, server-side and before anything is stored:

* the family is visible to the caller (``consent.request.create`` visibility);
* the purpose is allowed for the organisation's partner type and the duration within its cap;
* every scope names codes that exist in Tijori's category schema;
* every recipient is an active member holding ``grant.use`` with at least one ACTIVE device key,
  because the family's client must encrypt to a key (REQ-ZK-003);
* the per-user, per-family rate limit (5 per day, REQ-CONS-008).

Broad scopes (a whole category or the whole family) are allowed but come back with a
minimisation warning (REQ-PRIV-009).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit.writer import ActorType, AuditEntry, AuditWriter, RequestMeta, Result
from app.authz.capabilities import Capability
from app.authz.pdp import Principal
from app.authz.visibility import get_visible_link
from app.core import events
from app.core.clock import utcnow
from app.core.errors import DomainError, ErrorCode, FieldError
from app.core.ids import Prefix, decode_id, encode_id
from app.core.rate_limit import RateLimiter
from app.modules.consents import schemas as sc
from app.modules.consents.models import ConsentItem, ConsentRecipient, ConsentRequest, ConsentStatus
from app.modules.families.models import FamilyLink
from app.modules.keys.models import KeyStatus, UserKey
from app.modules.organisations.models import Organisation
from app.modules.privacy import purposes
from app.modules.team.models import PartnerUser, Role, RoleCapability, UserRole, UserStatus
from app.ports.core_platform import CategorySchema, CorePlatformPort, CoreUnavailable

UNANSWERED_TTL = timedelta(days=14)  # REQ-CONS-003
P1_TYPES = frozenset({"VIEW", "DOWNLOAD", "COMMENT", "REQUEST"})  # UPLOAD/EDIT ride on P2 pipelines
BROAD = frozenset({"FAMILY", "CATEGORY"})


def _bad(field: str, code: str, message: str) -> DomainError:
    return DomainError(ErrorCode.VALIDATION_FAILED, [FieldError(field, code, message)])


def validate_scope(i: int, item: sc.ScopeIn, schema: CategorySchema, field: str = "items") -> None:
    """Shape rules per level (design §9.1) and codes that exist in the category schema."""
    level = item.scope_level
    at = f"{field}.{i}"
    if level != "FAMILY" and not item.category_code:
        raise _bad(f"{at}.category_code", "required", "Choose a category.")
    if item.category_code and item.category_code not in schema.category_labels:
        raise _bad(f"{at}.category_code", "unknown", "Unknown category.")
    if level == "ASSET" and not item.asset_ref:
        raise _bad(f"{at}.asset_ref", "required", "Choose the asset.")
    if level in ("SECTION", "ATTRIBUTE") and not item.section_code:
        raise _bad(f"{at}.section_code", "required", "Choose the section.")
    if level == "ATTRIBUTE":
        if not item.attribute_code or not schema.field_exists(item.category_code or "", item.attribute_code):
            raise _bad(f"{at}.attribute_code", "unknown", "Choose a detail from this category.")
    elif item.attribute_code:
        raise _bad(f"{at}.attribute_code", "not_allowed", "Only attribute-level items name an attribute.")
    if level == "DOCUMENT" and not item.document_ref:
        raise _bad(f"{at}.document_ref", "required", "Choose the document.")
    if level != "DOCUMENT" and item.document_ref:
        raise _bad(f"{at}.document_ref", "not_allowed", "Only document-level items name a document.")


async def holds_grant_use(s: AsyncSession, user_id: uuid.UUID) -> bool:
    row = (
        await s.execute(
            select(UserRole.id)
            .join(Role, Role.id == UserRole.role_id)
            .join(RoleCapability, RoleCapability.role_id == Role.id)
            .where(
                UserRole.user_id == user_id,
                UserRole.revoked_at.is_(None),
                RoleCapability.capability_code == Capability.GRANT_USE.value,
            )
            .limit(1)
        )
    ).first()
    return row is not None


@dataclass(frozen=True)
class CreatedConsent:
    request: ConsentRequest
    items: list[ConsentItem]
    recipients: list[uuid.UUID]
    warnings: list[str]


class ConsentService:
    def __init__(self, *, audit: AuditWriter, limiter: RateLimiter, core: CorePlatformPort) -> None:
        self.audit = audit
        self.limiter = limiter
        self.core = core

    async def schema(self) -> CategorySchema:
        try:
            return await self.core.get_category_schema()
        except CoreUnavailable:
            raise DomainError(ErrorCode.SERVICE_UNAVAILABLE) from None

    async def create(  # noqa: PLR0912 - one branch per validation rule
        self,
        s: AsyncSession,
        principal: Principal,
        body: sc.ConsentCreate,
        meta: RequestMeta,
        *,
        link: FamilyLink | None = None,
        linked_request_id: uuid.UUID | None = None,
        notify: bool = True,
    ) -> CreatedConsent:
        ctx = principal.ctx
        if link is None:
            link = await get_visible_link(
                s, principal, decode_id(Prefix.FAMILY_LINK, body.family_id), Capability.CONSENT_REQUEST_CREATE
            )
        family_id = link.family_id
        if family_id is None:  # visible links are always bound; defensive
            raise DomainError(ErrorCode.RESOURCE_NOT_FOUND)
        await self.limiter.enforce("consent_request_user_family", f"{ctx.user_id}:{family_id}")
        org = (await s.execute(select(Organisation).where(Organisation.id == ctx.org_id))).scalar_one()
        purpose = await purposes.require(s, body.purpose_code, org.partner_type)
        now = utcnow()
        start = body.start_at if body.start_at and body.start_at > now else now
        expires = purposes.expiry_for(purpose, body.duration_type, start, body.expires_at)
        schema = await self.schema()

        warnings: list[str] = []
        for i, item in enumerate(body.items):
            validate_scope(i, item, schema)
            unsupported = set(item.permission_types) - P1_TYPES
            if unsupported:
                raise _bad(
                    f"items.{i}.permission_types", "unavailable", "Uploads and edits arrive in a later phase."
                )
            if item.scope_level in BROAD and "BROAD_SCOPE" not in warnings:
                warnings.append("BROAD_SCOPE")

        recipients: list[uuid.UUID] = []
        for i, external in enumerate(dict.fromkeys(body.recipients)):
            uid = decode_id(Prefix.USER, external)
            user = (
                (await s.execute(select(PartnerUser).where(PartnerUser.id == uid))).scalar_one_or_none()
                if uid
                else None
            )
            if user is None or user.status != UserStatus.ACTIVE or not await holds_grant_use(s, user.id):
                raise _bad(
                    f"recipients.{i}", "not_eligible", "This person cannot receive shared information."
                )
            has_key = (
                await s.execute(
                    select(UserKey.id).where(UserKey.user_id == user.id, UserKey.status == KeyStatus.ACTIVE)
                )
            ).first()
            if not has_key:
                raise _bad(
                    f"recipients.{i}",
                    "no_device_key",
                    "This person must set up a device key before receiving shares.",
                )
            recipients.append(user.id)

        request = ConsentRequest(
            org_id=ctx.org_id,
            family_id=family_id,
            family_link_id=link.id,
            requested_by=ctx.user_id,
            purpose_code=purpose.code,
            purpose_detail=body.purpose_detail,
            duration_type=body.duration_type,
            requested_start_at=start if start > now else None,
            requested_expires_at=expires,
            linked_request_id=linked_request_id,
            status=ConsentStatus.PENDING,
            expires_at=now + UNANSWERED_TTL,
        )
        s.add(request)
        await s.flush()
        items = []
        for position, item in enumerate(body.items):
            types = set(item.permission_types)
            if "DOWNLOAD" in types:
                types.add("VIEW")  # downloading implies viewing
            row = ConsentItem(
                org_id=ctx.org_id,
                family_id=family_id,
                consent_request_id=request.id,
                position=position,
                scope_level=item.scope_level,
                category_code=item.category_code,
                asset_ref=item.asset_ref,
                section_code=item.section_code,
                attribute_code=item.attribute_code,
                document_ref=item.document_ref,
                permission_types=sorted(types),
                decision="PENDING",
            )
            s.add(row)
            items.append(row)
        for uid in recipients:
            s.add(
                ConsentRecipient(
                    consent_request_id=request.id, user_id=uid, org_id=ctx.org_id, family_id=family_id
                )
            )
        await s.flush()
        await self.audit.record(
            s,
            AuditEntry(
                "consent.requested",
                "request",
                Result.ALLOWED,
                ActorType.PARTNER_USER,
                actor_id=ctx.user_id,
                org_id=ctx.org_id,
                actor_roles=principal.role_codes,
                family_id=family_id,
                object_type="consent_request",
                object_id=request.id,
                purpose_code=purpose.code,
                session_id=ctx.session_id,
                details={"items": len(items), "recipients": len(recipients), "warnings": warnings},
            ),
            meta,
        )
        await events.emit(
            s,
            "partner.consent.requested",
            aggregate_type="consent_request",
            aggregate_id=request.id,
            org_id=ctx.org_id,
            family_id=family_id,
            data={
                "consent_request_id": str(request.id),
                "status": request.status,
                "requested_by": str(ctx.user_id),
            },
        )
        if notify:
            try:
                await self.core.notify_customer(
                    family_id,
                    "partner_consent_request",
                    {"organisation": org.display_name, "purpose": purpose.label},
                )
            except CoreUnavailable:
                raise DomainError(ErrorCode.SERVICE_UNAVAILABLE) from None
        return CreatedConsent(request, items, recipients, warnings)

    async def cancel(
        self,
        s: AsyncSession,
        principal: Principal,
        request: ConsentRequest,
        meta: RequestMeta,
        *,
        force: bool = False,  # cancelled with its information request, by whoever may cancel that
    ) -> None:
        if request.status != ConsentStatus.PENDING:
            raise DomainError(ErrorCode.CONFLICT_STATE)
        if (
            not force
            and request.requested_by != principal.ctx.user_id
            and Capability.GRANT_READ not in principal.capabilities
        ):
            raise DomainError(ErrorCode.AUTHZ_FORBIDDEN)
        request.status = ConsentStatus.CANCELLED
        await self._changed(
            s,
            request,
            meta,
            audit_event="consent.cancelled",
            action="cancel",
            actor_type=ActorType.PARTNER_USER,
            actor_id=principal.ctx.user_id,
        )

    async def _changed(
        self,
        s: AsyncSession,
        request: ConsentRequest,
        meta: RequestMeta,
        *,
        audit_event: str,
        action: str,
        actor_type: str,
        actor_id: uuid.UUID | None,
    ) -> None:
        await self.audit.record(
            s,
            AuditEntry(
                audit_event,
                action,
                Result.ALLOWED,
                actor_type,
                actor_id=actor_id,
                org_id=request.org_id,
                family_id=request.family_id,
                object_type="consent_request",
                object_id=request.id,
                purpose_code=request.purpose_code,
            ),
            meta,
        )
        await events.emit(
            s,
            f"partner.consent.{request.status.lower()}",
            aggregate_type="consent_request",
            aggregate_id=request.id,
            org_id=request.org_id,
            family_id=request.family_id,
            data={"consent_request_id": str(request.id), "status": request.status},
        )


async def items_of(s: AsyncSession, request_id: uuid.UUID) -> list[ConsentItem]:
    return list(
        (
            await s.execute(
                select(ConsentItem)
                .where(ConsentItem.consent_request_id == request_id)
                .order_by(ConsentItem.position)
            )
        ).scalars()
    )


async def recipients_of(s: AsyncSession, request_id: uuid.UUID) -> list[uuid.UUID]:
    return list(
        (
            await s.execute(
                select(ConsentRecipient.user_id).where(ConsentRecipient.consent_request_id == request_id)
            )
        ).scalars()
    )


def item_out(item: ConsentItem) -> sc.ConsentItemOut:
    return sc.ConsentItemOut(
        id=encode_id(Prefix.CONSENT_ITEM, item.id),
        scope_level=item.scope_level,
        category_code=item.category_code,
        asset_ref=item.asset_ref,
        section_code=item.section_code,
        attribute_code=item.attribute_code,
        document_ref=item.document_ref,
        permission_types=list(item.permission_types),
        decision=item.decision,
    )


def consent_out(
    request: ConsentRequest,
    items: list[ConsentItem],
    recipients: list[uuid.UUID],
    warnings: list[str] | None = None,
) -> sc.ConsentOut:
    return sc.ConsentOut(
        id=encode_id(Prefix.CONSENT, request.id),
        family_id=encode_id(Prefix.FAMILY_LINK, request.family_link_id),
        status=request.status,
        purpose_code=request.purpose_code,
        purpose_detail=request.purpose_detail,
        duration_type=request.duration_type,
        requested_expires_at=request.requested_expires_at,
        expires_at=request.expires_at,
        items=[item_out(i) for i in items],
        recipients=[encode_id(Prefix.USER, u) for u in recipients],
        warnings=warnings or [],
        created_at=request.created_at,
        decided_at=request.decided_at,
    )
