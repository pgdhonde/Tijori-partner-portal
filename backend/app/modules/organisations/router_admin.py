"""Admin partner-management API (T-056, T-057; design §13.6). Mounted at /api/v1/admin/partners.

Only Tijori staff tokens from the admin IdP are accepted (``admin_authorize``). Nothing here can
read or change shares, wrapped keys or device keys (PRIN-07); a route-inventory test enforces it.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import select

from app.authz.admin_context import AdminCapability, AdminContext, admin_authorize
from app.authz.guards import services_of
from app.core.clock import utcnow
from app.core.errors import DomainError, ErrorCode
from app.core.ids import Prefix, decode_id, encode_id, uuid7
from app.modules.onboarding.schemas import OnboardingOut, ReviewQuestion, Strict
from app.modules.organisations import state_machine as sm
from app.modules.organisations.admin_service import AdminOrgService, admin_entry
from app.modules.organisations.models import Organisation, OrgStatus
from app.modules.tiers import service as tiers
from app.modules.tiers.models import Tier

router = APIRouter(prefix="/admin/partners", tags=["admin"])
Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]
ReasonCode = Annotated[str, StringConstraints(pattern=r"^[A-Z][A-Z0-9_]{1,60}$")]


class OrgSummary(BaseModel):
    id: str
    display_name: str
    legal_name: str
    partner_type: str
    status: str
    created_at: datetime
    submitted_at: datetime | None


class OrgList(BaseModel):
    data: list[OrgSummary]
    next_before: datetime | None


class OrgDetail(BaseModel):
    onboarding: OnboardingOut
    tier_id: str | None
    training_attested: bool
    user_count: int


class RequestInfoBody(Strict):
    questions: Annotated[list[ReviewQuestion], Field(min_length=1, max_length=20)]


class DecisionBody(Strict):
    reason_code: ReasonCode | None = None
    reason: Reason | None = None


class RequiredReasonBody(Strict):
    reason_code: ReasonCode
    reason: Reason


class TierAssign(Strict):
    tier_id: str


class TierCreate(Strict):
    code: Annotated[str, StringConstraints(pattern=r"^[A-Z][A-Z0-9_]{1,30}$")]
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
    entitlements: dict[str, Any]


class TierPatch(Strict):
    status: Literal["RETIRED"]


class TierOut(BaseModel):
    id: str
    code: str
    name: str
    version: int
    status: str
    entitlements: dict[str, Any]


def _svc(request: Request) -> tuple[Any, AdminOrgService]:
    svc: Any = services_of(request)
    return svc, svc.admin_orgs


def _org_id(value: str) -> uuid.UUID:
    decoded = decode_id(Prefix.ORGANISATION, value)
    if decoded is None:
        raise DomainError(ErrorCode.RESOURCE_NOT_FOUND)
    return decoded


def _tier_out(t: Tier) -> TierOut:
    return TierOut(
        id=encode_id(Prefix.TIER, t.id),
        code=t.code,
        name=t.name,
        version=t.version,
        status=t.status,
        entitlements=t.entitlements,
    )


# ================================================================ organisations


@router.get("/organisations")
async def list_organisations(
    request: Request,
    status: Annotated[str | None, Query(pattern=r"^[A-Z_]{4,30}$")] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    before: datetime | None = None,
    ctx: AdminContext = admin_authorize(AdminCapability.ORG_READ),
) -> OrgList:
    if status is not None and status not in OrgStatus.ALL:
        raise DomainError(ErrorCode.VALIDATION_FAILED)
    _, admin = _svc(request)
    rows = await admin.list_orgs(ctx, status=status, limit=limit, before=before)
    return OrgList(
        data=[
            OrgSummary(
                id=encode_id(Prefix.ORGANISATION, org.id),
                display_name=org.display_name,
                legal_name=org.legal_name,
                partner_type=org.partner_type,
                status=org.status,
                created_at=org.created_at,
                submitted_at=submitted,
            )
            for org, submitted in rows
        ],
        next_before=rows[-1][0].created_at if len(rows) == limit else None,
    )


@router.get("/organisations/{org_id}")
async def get_organisation(
    org_id: str, request: Request, ctx: AdminContext = admin_authorize(AdminCapability.ORG_READ)
) -> OrgDetail:
    svc, admin = _svc(request)
    oid = _org_id(org_id)
    async with svc.db.transaction(ctx.rls(oid)) as s:
        org = (await s.execute(select(Organisation).where(Organisation.id == oid))).scalar_one_or_none()
        if org is None:
            raise DomainError(ErrorCode.RESOURCE_NOT_FOUND)
        onboarding = await svc.onboarding.snapshot(s, oid)
        from app.modules.onboarding.service import application_of  # noqa: PLC0415

        app = await application_of(s, oid)
        trained = app.training_attested_at is not None
        tier_id = org.tier_id
    return OrgDetail(
        onboarding=onboarding,
        tier_id=encode_id(Prefix.TIER, tier_id) if tier_id else None,
        training_attested=trained,
        user_count=await admin.user_count(ctx, oid),
    )


async def _act(
    request: Request, ctx: AdminContext, org_id: str, action: sm.Action, **kwargs: Any
) -> OrgSummary:
    _, admin = _svc(request)
    org = await admin.transition(ctx, _org_id(org_id), action, **kwargs)
    return OrgSummary(
        id=encode_id(Prefix.ORGANISATION, org.id),
        display_name=org.display_name,
        legal_name=org.legal_name,
        partner_type=org.partner_type,
        status=org.status,
        created_at=org.created_at,
        submitted_at=None,
    )


@router.post("/organisations/{org_id}/review/start")
async def start_review(
    org_id: str, request: Request, ctx: AdminContext = admin_authorize(AdminCapability.ORG_REVIEW)
) -> OrgSummary:
    return await _act(request, ctx, org_id, sm.Action.START_REVIEW)


@router.post("/organisations/{org_id}/review/request-info")
async def request_info(
    org_id: str,
    body: RequestInfoBody,
    request: Request,
    ctx: AdminContext = admin_authorize(AdminCapability.ORG_REVIEW),
) -> OrgSummary:
    return await _act(
        request, ctx, org_id, sm.Action.REQUEST_INFO, questions=[q.model_dump() for q in body.questions]
    )


@router.post("/organisations/{org_id}/approve")
async def approve(
    org_id: str,
    body: DecisionBody,
    request: Request,
    ctx: AdminContext = admin_authorize(AdminCapability.ORG_REVIEW),
) -> OrgSummary:
    return await _act(
        request, ctx, org_id, sm.Action.APPROVE, reason_code=body.reason_code, reason=body.reason
    )


@router.post("/organisations/{org_id}/reject")
async def reject(
    org_id: str,
    body: RequiredReasonBody,
    request: Request,
    ctx: AdminContext = admin_authorize(AdminCapability.ORG_REVIEW),
) -> OrgSummary:
    return await _act(
        request, ctx, org_id, sm.Action.REJECT, reason_code=body.reason_code, reason=body.reason
    )


@router.post("/organisations/{org_id}/reopen")
async def reopen(
    org_id: str, request: Request, ctx: AdminContext = admin_authorize(AdminCapability.ORG_REVIEW)
) -> OrgSummary:
    return await _act(request, ctx, org_id, sm.Action.REOPEN)


@router.post("/organisations/{org_id}/activate")
async def activate(
    org_id: str, request: Request, ctx: AdminContext = admin_authorize(AdminCapability.ORG_REVIEW)
) -> OrgSummary:
    return await _act(request, ctx, org_id, sm.Action.ACTIVATE)


@router.post("/organisations/{org_id}/suspend")
async def suspend(
    org_id: str,
    body: RequiredReasonBody,
    request: Request,
    ctx: AdminContext = admin_authorize(AdminCapability.ORG_ENFORCE),
) -> OrgSummary:
    return await _act(
        request, ctx, org_id, sm.Action.SUSPEND, reason_code=body.reason_code, reason=body.reason
    )


@router.post("/organisations/{org_id}/reinstate")
async def reinstate(
    org_id: str,
    body: DecisionBody,
    request: Request,
    ctx: AdminContext = admin_authorize(AdminCapability.ORG_ENFORCE),
) -> OrgSummary:
    return await _act(
        request, ctx, org_id, sm.Action.REINSTATE, reason_code=body.reason_code, reason=body.reason
    )


@router.post("/organisations/{org_id}/terminate")
async def terminate(
    org_id: str,
    body: RequiredReasonBody,
    request: Request,
    ctx: AdminContext = admin_authorize(AdminCapability.ORG_ENFORCE),
) -> OrgSummary:
    return await _act(
        request, ctx, org_id, sm.Action.TERMINATE, reason_code=body.reason_code, reason=body.reason
    )


@router.post("/organisations/{org_id}/training-attestation", status_code=204)
async def training_attestation(
    org_id: str, request: Request, ctx: AdminContext = admin_authorize(AdminCapability.TRAINING_ATTEST)
) -> None:
    _, admin = _svc(request)
    await admin.attest_training(ctx, _org_id(org_id))


@router.put("/organisations/{org_id}/tier")
async def assign_tier(
    org_id: str,
    body: TierAssign,
    request: Request,
    ctx: AdminContext = admin_authorize(AdminCapability.TIER_MANAGE),
) -> TierOut:
    _, admin = _svc(request)
    tier_id = decode_id(Prefix.TIER, body.tier_id)
    if tier_id is None:
        raise DomainError(ErrorCode.RESOURCE_NOT_FOUND)
    return _tier_out(await admin.set_tier(ctx, _org_id(org_id), tier_id))


# ================================================================ tiers (versioned records)


@router.get("/tiers")
async def list_tiers(
    request: Request, ctx: AdminContext = admin_authorize(AdminCapability.ORG_READ)
) -> list[TierOut]:
    svc, _ = _svc(request)
    async with svc.db.transaction(ctx.rls()) as s:
        rows = (await s.execute(select(Tier).order_by(Tier.code, Tier.version))).scalars().all()
    return [_tier_out(t) for t in rows]


@router.post("/tiers", status_code=201)
async def create_tier_version(
    body: TierCreate, request: Request, ctx: AdminContext = admin_authorize(AdminCapability.TIER_MANAGE)
) -> TierOut:
    """A new tier, or the next version of an existing code. Published versions are never edited."""
    svc, _ = _svc(request)
    tiers.validate_entitlements(body.entitlements)
    async with svc.db.transaction(ctx.rls()) as s:
        latest = (
            await s.execute(
                select(Tier.version).where(Tier.code == body.code).order_by(Tier.version.desc()).limit(1)
            )
        ).scalar_one_or_none()
        row = Tier(
            id=uuid7(),
            code=body.code,
            name=body.name,
            version=(latest or 0) + 1,
            entitlements=body.entitlements,
            status="ACTIVE",
            created_at=utcnow(),
            created_by_admin=ctx.admin_id,
        )
        s.add(row)
        await s.flush()
        await svc.audit.record(
            s,
            admin_entry(
                ctx,
                "tier.version_created",
                "create",
                None,
                object_type="tier",
                object_id=row.id,
                details={"code": row.code, "version": row.version},
            ),
            ctx.meta,
        )
        return _tier_out(row)


@router.patch("/tiers/{tier_id}")
async def retire_tier(
    tier_id: str,
    body: TierPatch,
    request: Request,
    ctx: AdminContext = admin_authorize(AdminCapability.TIER_MANAGE),
) -> TierOut:
    svc, _ = _svc(request)
    tid = decode_id(Prefix.TIER, tier_id)
    async with svc.db.transaction(ctx.rls()) as s:
        row = (
            (await s.execute(select(Tier).where(Tier.id == tid).with_for_update())).scalar_one_or_none()
            if tid
            else None
        )
        if row is None:
            raise DomainError(ErrorCode.RESOURCE_NOT_FOUND)
        row.status = body.status
        await svc.audit.record(
            s,
            admin_entry(ctx, "tier.retired", "retire", None, object_type="tier", object_id=row.id),
            ctx.meta,
        )
        return _tier_out(row)
