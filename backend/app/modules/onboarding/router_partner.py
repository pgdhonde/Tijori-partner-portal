"""Onboarding, evidence and agreements for the partner surface (T-051, T-053–T-055; design §13.3)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Request

from app.authz.capabilities import Capability
from app.authz.guards import authorize, request_meta, services_of
from app.authz.pdp import Principal
from app.core.errors import DomainError, ErrorCode
from app.core.ids import Prefix, decode_id, encode_id
from app.core.storage import DOWNLOAD_TTL_S
from app.modules.onboarding import agreements
from app.modules.onboarding import schemas as sc
from app.modules.onboarding.service import OnboardingService

router = APIRouter(prefix="/partner", tags=["onboarding"])


def _svc(request: Request) -> OnboardingService:
    svc: Any = services_of(request)
    onboarding: OnboardingService = svc.onboarding
    return onboarding


def _id(prefix: str, value: str) -> Any:
    decoded = decode_id(prefix, value)
    if decoded is None:
        raise DomainError(ErrorCode.RESOURCE_NOT_FOUND)
    return decoded


@router.get("/onboarding")
async def get_onboarding(
    request: Request, principal: Principal = authorize(Capability.ORG_READ)
) -> sc.OnboardingOut:
    return await _svc(request).overview(principal)


@router.patch("/onboarding/sections/{section}")
async def update_section(
    section: sc.Section,
    request: Request,
    payload: dict[str, Any] = Body(...),
    principal: Principal = authorize(Capability.ORG_UPDATE),
) -> sc.OnboardingOut:
    return await _svc(request).update_section(principal, section, payload, request_meta(request))


@router.post("/onboarding/submit")
async def submit(
    request: Request, principal: Principal = authorize(Capability.ORG_UPDATE)
) -> sc.OnboardingOut:
    return await _svc(request).submit(principal, request_meta(request))


# ---------------------------------------------------------------- evidence (T-053)


@router.post("/onboarding/evidence/uploads", status_code=201)
async def request_evidence_upload(
    body: sc.EvidenceUploadRequest, request: Request, principal: Principal = authorize(Capability.ORG_UPDATE)
) -> sc.EvidenceUploadOut:
    row, upload = await _svc(request).request_evidence_upload(principal, body, request_meta(request))
    return sc.EvidenceUploadOut(
        file_id=encode_id(Prefix.FILE, row.id),
        upload_url=upload.url,
        fields=upload.fields,
        expires_in=upload.expires_in,
    )


@router.post("/onboarding/evidence/{file_id}/complete")
async def complete_evidence_upload(
    file_id: str, request: Request, principal: Principal = authorize(Capability.ORG_UPDATE)
) -> sc.EvidenceOut:
    row = await _svc(request).confirm_evidence(principal, _id(Prefix.FILE, file_id))
    return sc.EvidenceOut(
        id=encode_id(Prefix.FILE, row.id),
        content_type=row.content_type,
        size_bytes=row.size_bytes,
        status=row.status,
        created_at=row.created_at,
    )


@router.get("/onboarding/evidence/{file_id}/download")
async def download_evidence(
    file_id: str, request: Request, principal: Principal = authorize(Capability.ORG_UPDATE)
) -> sc.DownloadOut:
    url = await _svc(request).evidence_download(principal, _id(Prefix.FILE, file_id), request_meta(request))
    return sc.DownloadOut(url=url, expires_in=DOWNLOAD_TTL_S)


# ---------------------------------------------------------------- agreements (T-054)


@router.get("/agreements")
async def list_agreements(
    request: Request, principal: Principal = authorize(Capability.ORG_READ)
) -> sc.AgreementList:
    svc: Any = services_of(request)
    async with svc.db.transaction(principal.ctx.rls) as s:
        views = await agreements.views(s, principal.ctx.org_id)
    out = []
    for v in views:
        agreements.verify_integrity(v.template)
        out.append(
            sc.AgreementOut(
                template_id=encode_id(Prefix.AGREEMENT_TEMPLATE, v.template.id),
                kind=v.template.kind,
                version=v.template.version,
                title=v.template.title,
                document=v.template.document_body,
                document_sha256=v.template.document_sha256.hex(),
                effective_at=v.template.effective_at,
                requires_reacceptance=v.template.requires_reacceptance,
                accepted=v.accepted,
                accepted_at=v.acceptance.accepted_at if v.acceptance else None,
            )
        )
    return sc.AgreementList(data=out)


@router.post("/agreements/{template_id}/accept", status_code=204)
async def accept_agreement(
    template_id: str,
    body: sc.AcceptAgreementRequest,
    request: Request,
    principal: Principal = authorize(Capability.ORG_AGREEMENT_ACCEPT),
) -> None:
    svc: Any = services_of(request)
    ctx = principal.ctx
    async with svc.db.transaction(ctx.rls) as s:
        await agreements.accept(
            s,
            svc.audit,
            org_id=ctx.org_id,
            user_id=ctx.user_id,
            session_id=ctx.session_id,
            template_id=_id(Prefix.AGREEMENT_TEMPLATE, template_id),
            shown_sha256_hex=body.document_sha256,
            meta=request_meta(request),
        )
