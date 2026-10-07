"""Partner consent requests and the grant register (T-089, T-095, T-098; design §13.3).

Consent requests are created against a visible family link; the register is scoped like the
families themselves but keeps history after a link ends. Recipients see their own grants under
``/partner/permissions/mine``; relinquishing one revokes it immediately.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Header, Query, Request
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.authz.capabilities import Capability
from app.authz.guards import authorize, request_meta, services_of
from app.authz.pdp import Principal
from app.authz.visibility import scoped_link_ids
from app.core.clock import utcnow
from app.core.errors import DomainError, ErrorCode
from app.core.idempotency import HEADER as IDEMPOTENCY_HEADER
from app.core.ids import Prefix, decode_id, encode_id
from app.modules.consents import schemas as sc
from app.modules.consents.models import ConsentRequest
from app.modules.consents.service import consent_out, items_of, recipients_of
from app.modules.families.models import FamilyLink
from app.modules.grants.evaluate import status_now
from app.modules.grants.models import Grant
from app.modules.team.models import PartnerUser

router = APIRouter(prefix="/partner", tags=["consents"])

StatusQ = Annotated[str | None, Query(pattern=r"^[A-Z_]{3,30}$")]
LimitQ = Annotated[int, Query(ge=1, le=200)]


def _id(prefix: str, value: str) -> uuid.UUID:
    decoded = decode_id(prefix, value)
    if decoded is None:
        raise DomainError(ErrorCode.RESOURCE_NOT_FOUND)
    return decoded


# ================================================================ consent requests (T-089)


@router.post("/permissions/request", status_code=201)
async def request_consent(
    body: sc.ConsentCreate,
    request: Request,
    idempotency_key: str | None = Header(default=None, alias=IDEMPOTENCY_HEADER),
    principal: Principal = authorize(Capability.CONSENT_REQUEST_CREATE),
) -> Any:
    svc: Any = services_of(request)
    ctx = principal.ctx
    raw = await request.body()
    async with svc.db.transaction(ctx.rls) as s:
        replay = await svc.idempotency.begin(
            s,
            org_id=ctx.org_id,
            user_id=ctx.user_id,
            key=idempotency_key,
            route="POST /partner/permissions/request",
            body=raw,
        )
        if replay is not None:
            return JSONResponse(replay.body, status_code=replay.status)
        created = await svc.consents.create(s, principal, body, request_meta(request))
        await s.flush()
        await s.refresh(created.request)
        out = consent_out(created.request, created.items, created.recipients, created.warnings).model_dump(
            mode="json"
        )
        await svc.idempotency.complete(
            s, user_id=ctx.user_id, key=idempotency_key or "", status=201, body=out
        )
    return JSONResponse(out, status_code=201)


async def _scoped_consent(
    s: AsyncSession, principal: Principal, consent_id: str, *, lock: bool = False
) -> ConsentRequest:
    q = select(ConsentRequest).where(
        ConsentRequest.id == _id(Prefix.CONSENT, consent_id),
        ConsentRequest.family_link_id.in_(scoped_link_ids(principal, Capability.CONSENT_REQUEST_CREATE)),
    )
    row = (await s.execute(q.with_for_update() if lock else q)).scalar_one_or_none()
    if row is None:
        raise DomainError(ErrorCode.RESOURCE_NOT_FOUND)
    return row


@router.get("/permissions/requests")
async def list_consents(
    request: Request,
    *,
    family_id: str | None = None,
    status: StatusQ = None,
    limit: LimitQ = 50,
    principal: Principal = authorize(Capability.CONSENT_REQUEST_CREATE),
) -> sc.ConsentList:
    svc: Any = services_of(request)
    async with svc.db.transaction(principal.ctx.rls) as s:
        q = (
            select(ConsentRequest)
            .where(
                ConsentRequest.family_link_id.in_(
                    scoped_link_ids(principal, Capability.CONSENT_REQUEST_CREATE)
                )
            )
            .order_by(ConsentRequest.created_at.desc())
            .limit(limit)
        )
        if family_id:
            q = q.where(ConsentRequest.family_link_id == _id(Prefix.FAMILY_LINK, family_id))
        if status:
            q = q.where(ConsentRequest.status == status)
        rows = list((await s.execute(q)).scalars())
        return sc.ConsentList(
            data=[consent_out(r, await items_of(s, r.id), await recipients_of(s, r.id)) for r in rows]
        )


@router.get("/permissions/requests/{consent_id}")
async def get_consent(
    consent_id: str, request: Request, principal: Principal = authorize(Capability.CONSENT_REQUEST_CREATE)
) -> sc.ConsentOut:
    svc: Any = services_of(request)
    async with svc.db.transaction(principal.ctx.rls) as s:
        row = await _scoped_consent(s, principal, consent_id)
        return consent_out(row, await items_of(s, row.id), await recipients_of(s, row.id))


@router.post("/permissions/requests/{consent_id}/cancel")
async def cancel_consent(
    consent_id: str, request: Request, principal: Principal = authorize(Capability.CONSENT_REQUEST_CREATE)
) -> sc.ConsentOut:
    svc: Any = services_of(request)
    async with svc.db.transaction(principal.ctx.rls) as s:
        row = await _scoped_consent(s, principal, consent_id, lock=True)
        await svc.consents.cancel(s, principal, row, request_meta(request))
        await s.flush()
        return consent_out(row, await items_of(s, row.id), await recipients_of(s, row.id))


# ================================================================ grant register (T-098)


async def grant_list(s: AsyncSession, q: Any) -> sc.GrantList:
    rows = (
        await s.execute(
            q.add_columns(FamilyLink.id, PartnerUser.full_name)
            .join(FamilyLink, (FamilyLink.org_id == Grant.org_id) & (FamilyLink.family_id == Grant.family_id))
            .join(PartnerUser, PartnerUser.id == Grant.recipient_user_id)
        )
    ).all()
    now = utcnow()
    return sc.GrantList(data=[grant_out(g, link_id, name, now) for g, link_id, name in rows])


def grant_out(g: Grant, link_id: uuid.UUID, name: str | None, now: Any) -> sc.GrantOut:
    status = status_now(g, now)
    return sc.GrantOut(
        id=encode_id(Prefix.GRANT, g.id),
        family_id=encode_id(Prefix.FAMILY_LINK, link_id),
        recipient_user_id=encode_id(Prefix.USER, g.recipient_user_id),
        recipient_name=name,
        scope=sc.ScopeOut(
            scope_level=g.scope_level,
            category_code=g.category_code,
            asset_ref=g.asset_ref,
            section_code=g.section_code,
            attribute_code=g.attribute_code,
            document_ref=g.document_ref,
        ),
        permission_type=g.permission_type,
        purpose_code=g.purpose_code,
        status=status,
        start_at=g.start_at,
        expires_at=g.expires_at,
        seconds_remaining=max(0, int((g.expires_at - now).total_seconds())) if status == "ACTIVE" else 0,
        revoked_at=g.revoked_at,
        revoked_reason=g.revoked_reason,
    )


def _filtered(q: Any, family_id: str | None, status: str | None) -> Any:
    if family_id:
        q = q.where(FamilyLink.id == _id(Prefix.FAMILY_LINK, family_id))
    if status == "ACTIVE":
        q = q.where(Grant.revoked_at.is_(None), Grant.start_at <= utcnow(), Grant.expires_at > utcnow())
    elif status == "REVOKED":
        q = q.where(Grant.revoked_at.is_not(None))
    elif status == "EXPIRED":
        q = q.where(Grant.revoked_at.is_(None), Grant.expires_at <= utcnow())
    elif status == "SCHEDULED":
        q = q.where(Grant.revoked_at.is_(None), Grant.start_at > utcnow())
    return q


@router.get("/permissions")
async def list_grants(
    request: Request,
    *,
    family_id: str | None = None,
    status: StatusQ = None,
    recipient_id: str | None = None,
    limit: LimitQ = 100,
    principal: Principal = authorize(Capability.GRANT_READ),
) -> sc.GrantList:
    svc: Any = services_of(request)
    async with svc.db.transaction(principal.ctx.rls) as s:
        q = (
            select(Grant)
            .where(FamilyLink.id.in_(scoped_link_ids(principal, Capability.GRANT_READ)))
            .order_by(Grant.created_at.desc())
            .limit(limit)
        )
        if recipient_id:
            q = q.where(Grant.recipient_user_id == _id(Prefix.USER, recipient_id))
        return await grant_list(s, _filtered(q, family_id, status))


@router.get("/permissions/mine")
async def my_grants(
    request: Request,
    *,
    family_id: str | None = None,
    status: StatusQ = None,
    limit: LimitQ = 100,
    principal: Principal = authorize(Capability.GRANT_USE),
) -> sc.GrantList:
    svc: Any = services_of(request)
    async with svc.db.transaction(principal.ctx.rls) as s:
        q = (
            select(Grant)
            .where(Grant.recipient_user_id == principal.ctx.user_id)
            .order_by(Grant.expires_at)
            .limit(limit)
        )
        return await grant_list(s, _filtered(q, family_id, status))


@router.get("/permissions/{grant_id}")
async def get_grant(
    grant_id: str, request: Request, principal: Principal = authorize(Capability.GRANT_READ)
) -> sc.GrantOut:
    svc: Any = services_of(request)
    async with svc.db.transaction(principal.ctx.rls) as s:
        out = await grant_list(
            s,
            select(Grant).where(
                Grant.id == _id(Prefix.GRANT, grant_id),
                FamilyLink.id.in_(scoped_link_ids(principal, Capability.GRANT_READ)),
            ),
        )
        if not out.data:
            raise DomainError(ErrorCode.RESOURCE_NOT_FOUND)
        return out.data[0]


@router.post("/permissions/{grant_id}/relinquish", status_code=204)
async def relinquish_grant(
    grant_id: str, request: Request, principal: Principal = authorize(Capability.GRANT_USE)
) -> None:
    svc: Any = services_of(request)
    async with svc.db.transaction(principal.ctx.rls) as s:
        await svc.grants.relinquish(
            s, principal.ctx.user_id, _id(Prefix.GRANT, grant_id), request_meta(request)
        )
