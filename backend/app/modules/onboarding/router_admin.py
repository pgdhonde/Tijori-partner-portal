"""Admin onboarding API: verifications, evidence, agreement templates (T-052–T-054, T-056).

Mounted at /api/v1/admin/partners.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel, StringConstraints
from sqlalchemy import func, select

from app.authz.admin_context import AdminCapability, AdminContext, admin_authorize
from app.authz.guards import services_of
from app.core.clock import utcnow
from app.core.errors import DomainError, ErrorCode
from app.core.ids import Prefix, decode_id, encode_id, uuid7
from app.core.storage import DOWNLOAD_TTL_S
from app.modules.files.models import PartnerFile
from app.modules.onboarding import agreements, verifications
from app.modules.onboarding.models import AgreementTemplate, Verification
from app.modules.onboarding.schemas import DownloadOut, Strict
from app.modules.organisations.admin_service import admin_entry

router = APIRouter(prefix="/admin/partners", tags=["admin"])


class VerificationDecision(Strict):
    status: Literal["IN_REVIEW", "VERIFIED", "REJECTED", "EXPIRED", "PENDING"]
    notes: Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)] | None = None


class VerificationAdminOut(BaseModel):
    id: str
    organisation_id: str
    type: str
    status: str
    method: str
    provider: str | None
    notes: str | None
    verified_at: datetime | None


class TemplateCreate(Strict):
    kind: Literal["PARTNER_AGREEMENT", "DPA", "CODE_OF_CONDUCT"]
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
    document: Annotated[str, StringConstraints(min_length=1, max_length=200_000)]
    effective_at: datetime | None = None
    requires_reacceptance: bool = False


class TemplateOut(BaseModel):
    id: str
    kind: str
    version: int
    title: str
    document_sha256: str
    effective_at: datetime
    requires_reacceptance: bool
    status: str


def _template_out(t: AgreementTemplate) -> TemplateOut:
    return TemplateOut(
        id=encode_id(Prefix.AGREEMENT_TEMPLATE, t.id),
        kind=t.kind,
        version=t.version,
        title=t.title,
        document_sha256=t.document_sha256.hex(),
        effective_at=t.effective_at,
        requires_reacceptance=t.requires_reacceptance,
        status=t.status,
    )


def _decode(prefix: str, value: str) -> uuid.UUID:
    decoded = decode_id(prefix, value)
    if decoded is None:
        raise DomainError(ErrorCode.RESOURCE_NOT_FOUND)
    return decoded


# ================================================================ verifications


@router.patch("/verifications/{verification_id}")
async def decide_verification(
    verification_id: str,
    body: VerificationDecision,
    request: Request,
    ctx: AdminContext = admin_authorize(AdminCapability.VERIFICATION_DECIDE),
) -> VerificationAdminOut:
    svc: Any = services_of(request)
    vid = _decode(Prefix.VERIFICATION, verification_id)
    async with svc.db.transaction(ctx.rls()) as s:  # cross-org read to find the owning org
        org_id = (
            await s.execute(select(Verification.org_id).where(Verification.id == vid))
        ).scalar_one_or_none()
    if org_id is None:
        raise DomainError(ErrorCode.RESOURCE_NOT_FOUND)
    async with svc.db.transaction(ctx.rls(org_id)) as s:
        row = await verifications.admin_decide(
            s,
            svc.audit,
            verification_id=vid,
            status=body.status,
            notes=body.notes,
            admin_id=ctx.admin_id,
            meta=ctx.meta,
        )
        return VerificationAdminOut(
            id=encode_id(Prefix.VERIFICATION, row.id),
            organisation_id=encode_id(Prefix.ORGANISATION, row.org_id),
            type=row.type,
            status=row.status,
            method=row.method,
            provider=row.provider,
            notes=row.notes,
            verified_at=row.verified_at,
        )


@router.get("/organisations/{org_id}/evidence/{file_id}/download")
async def download_evidence(
    org_id: str,
    file_id: str,
    request: Request,
    ctx: AdminContext = admin_authorize(AdminCapability.EVIDENCE_READ),
) -> DownloadOut:
    svc: Any = services_of(request)
    oid, fid = _decode(Prefix.ORGANISATION, org_id), _decode(Prefix.FILE, file_id)
    async with svc.db.transaction(ctx.rls(oid)) as s:
        row = (
            await s.execute(select(PartnerFile).where(PartnerFile.id == fid, PartnerFile.org_id == oid))
        ).scalar_one_or_none()
        if row is None or row.purpose != "ONBOARDING_EVIDENCE":
            raise DomainError(ErrorCode.RESOURCE_NOT_FOUND)
        url = await svc.files.download_url(s, fid)
        await svc.audit.record(
            s,
            admin_entry(
                ctx, "onboarding.evidence_downloaded", "download", oid, object_type="file", object_id=fid
            ),
            ctx.meta,
        )
    return DownloadOut(url=url, expires_in=DOWNLOAD_TTL_S)


# ================================================================ agreement templates


@router.get("/agreement-templates")
async def list_templates(
    request: Request, ctx: AdminContext = admin_authorize(AdminCapability.ORG_READ)
) -> list[TemplateOut]:
    svc: Any = services_of(request)
    async with svc.db.transaction(ctx.rls()) as s:
        rows = (
            (
                await s.execute(
                    select(AgreementTemplate).order_by(AgreementTemplate.kind, AgreementTemplate.version)
                )
            )
            .scalars()
            .all()
        )
    return [_template_out(t) for t in rows]


@router.post("/agreement-templates", status_code=201)
async def create_template(
    body: TemplateCreate,
    request: Request,
    ctx: AdminContext = admin_authorize(AdminCapability.AGREEMENT_MANAGE),
) -> TemplateOut:
    """Creates the next version as a DRAFT. Publishing is a separate, audited step."""
    svc: Any = services_of(request)
    async with svc.db.transaction(ctx.rls()) as s:
        latest = (
            await s.execute(
                select(func.max(AgreementTemplate.version)).where(AgreementTemplate.kind == body.kind)
            )
        ).scalar_one()
        row = AgreementTemplate(
            id=uuid7(),
            kind=body.kind,
            version=(latest or 0) + 1,
            title=body.title,
            document_body=body.document,
            document_sha256=agreements.document_hash(body.document),
            effective_at=body.effective_at or utcnow(),
            requires_reacceptance=body.requires_reacceptance,
            status="DRAFT",
            created_at=utcnow(),
            created_by_admin=ctx.admin_id,
        )
        s.add(row)
        await s.flush()
        await svc.audit.record(
            s,
            admin_entry(
                ctx,
                "agreement.template_created",
                "create",
                None,
                object_type="agreement_template",
                object_id=row.id,
                details={"kind": row.kind, "version": row.version},
            ),
            ctx.meta,
        )
        return _template_out(row)


@router.post("/agreement-templates/{template_id}/publish")
async def publish_template(
    template_id: str, request: Request, ctx: AdminContext = admin_authorize(AdminCapability.AGREEMENT_MANAGE)
) -> TemplateOut:
    """Publishing a version with ``requires_reacceptance`` gates active organisations until they
    accept it (the PDP reads this on every request, design §7.6)."""
    svc: Any = services_of(request)
    tid = _decode(Prefix.AGREEMENT_TEMPLATE, template_id)
    async with svc.db.transaction(ctx.rls()) as s:
        row = (
            await s.execute(select(AgreementTemplate).where(AgreementTemplate.id == tid).with_for_update())
        ).scalar_one_or_none()
        if row is None:
            raise DomainError(ErrorCode.RESOURCE_NOT_FOUND)
        if row.status != "DRAFT":
            raise DomainError(ErrorCode.CONFLICT_STATE)
        agreements.verify_integrity(row)
        row.status = "PUBLISHED"
        await svc.audit.record(
            s,
            admin_entry(
                ctx,
                "agreement.template_published",
                "publish",
                None,
                object_type="agreement_template",
                object_id=row.id,
                details={
                    "kind": row.kind,
                    "version": row.version,
                    "requires_reacceptance": row.requires_reacceptance,
                },
            ),
            ctx.meta,
        )
        return _template_out(row)
