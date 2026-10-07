"""Customer-surface requests addressed to the family (T-097; design §13.5).

Responding links items to shares the family already approved under this request's consent; the
partner then reads each response only through its grant (REQ-IREQ-004, REQ-DREQ-002).
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.authz.customer_context import CustomerContext, customer_session
from app.authz.guards import services_of
from app.core.ids import Prefix, decode_id, encode_id
from app.modules.organisations.models import Organisation
from app.modules.requests import schemas as sc
from app.modules.requests.models import InformationRequest, RequestStatus
from app.modules.requests.service import request_no, request_out

router = APIRouter(prefix="/app", tags=["customer-requests"])


async def _out(s: AsyncSession, req: InformationRequest) -> sc.CustomerRequestOut:
    name = (
        await s.execute(select(Organisation.display_name).where(Organisation.id == req.org_id))
    ).scalar_one()
    return sc.CustomerRequestOut(
        id=encode_id(Prefix.REQUEST, req.id),
        request_no=request_no(req),
        organisation_name=name,
        kind=req.kind,
        category_code=req.category_code,
        purpose_code=req.purpose_code,
        purpose_detail=req.purpose_detail,
        due_at=req.due_at,
        priority=req.priority,
        message=req.message,
        status=req.status,
        consent_request_id=encode_id(Prefix.CONSENT, req.consent_request_id)
        if req.consent_request_id
        else None,
        **(await request_out(s, req, customer=True)),
    )


@router.get("/partner-requests")
async def list_requests(
    request: Request, ctx: CustomerContext = customer_session()
) -> sc.CustomerRequestList:
    svc: Any = services_of(request)
    async with svc.db.transaction(ctx.rls()) as s:
        rows = list(
            (
                await s.execute(
                    select(InformationRequest)
                    .where(InformationRequest.status != RequestStatus.DRAFT)
                    .order_by(InformationRequest.created_at.desc())
                    .limit(100)
                )
            ).scalars()
        )
        return sc.CustomerRequestList(data=[await _out(s, r) for r in rows])


@router.get("/partner-requests/{request_id}")
async def get_request(
    request_id: str, request: Request, ctx: CustomerContext = customer_session()
) -> sc.CustomerRequestOut:
    svc: Any = services_of(request)
    async with svc.db.transaction(ctx.rls()) as s:
        req = await svc.requests.customer_request(s, ctx, decode_id(Prefix.REQUEST, request_id))
        return await _out(s, req)


@router.post("/partner-requests/{request_id}/viewed")
async def mark_viewed(
    request_id: str, request: Request, ctx: CustomerContext = customer_session()
) -> sc.CustomerRequestOut:
    svc: Any = services_of(request)
    async with svc.db.transaction(ctx.rls()) as s:
        req = await svc.requests.customer_request(s, ctx, decode_id(Prefix.REQUEST, request_id), lock=True)
        await svc.requests.viewed(s, ctx, req)
        return await _out(s, req)


@router.post("/partner-requests/{request_id}/respond")
async def respond(
    request_id: str,
    body: sc.RespondIn,
    request: Request,
    ctx: CustomerContext = customer_session(approver=True),
) -> sc.CustomerRequestOut:
    svc: Any = services_of(request)
    async with svc.db.transaction(ctx.rls()) as s:
        req = await svc.requests.customer_request(s, ctx, decode_id(Prefix.REQUEST, request_id), lock=True)
        await svc.requests.respond(s, ctx, req, body)
        return await _out(s, req)


@router.post("/partner-requests/{request_id}/comments")
async def comment(
    request_id: str, body: sc.CommentIn, request: Request, ctx: CustomerContext = customer_session()
) -> sc.CustomerRequestOut:
    svc: Any = services_of(request)
    async with svc.db.transaction(ctx.rls()) as s:
        req = await svc.requests.customer_request(s, ctx, decode_id(Prefix.REQUEST, request_id), lock=True)
        await svc.requests.comment(s, req, body, "CUSTOMER", ctx.customer_id)
        return await _out(s, req)
