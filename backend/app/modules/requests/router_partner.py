"""Partner information and document requests (T-086–T-088; design §13.3).

Requests are scoped like their families: anything outside the caller's scope is a 404. Versioned
updates need ``If-Match`` (REQ-IREQ-006).
"""

from __future__ import annotations

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Header, Query, Request, Response
from fastapi.responses import JSONResponse
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.authz.capabilities import Capability
from app.authz.guards import authorize, request_meta, services_of
from app.authz.pdp import Principal
from app.authz.visibility import scoped_link_ids
from app.core.errors import DomainError, ErrorCode
from app.core.etag import etag, require_if_match
from app.core.idempotency import HEADER as IDEMPOTENCY_HEADER
from app.core.ids import Prefix, decode_id, encode_id
from app.modules.organisations.models import Organisation
from app.modules.privacy import purposes
from app.modules.requests import schemas as sc
from app.modules.requests.models import InformationRequest, ItemStatus, RequestItem
from app.modules.requests.service import partner_out, request_no

router = APIRouter(prefix="/partner", tags=["requests"])

StatusQ = Annotated[str | None, Query(pattern=r"^[A-Z_]{3,30}$")]
KindQ = Annotated[str | None, Query(pattern=r"^(INFORMATION|DOCUMENT|MIXED)$")]


async def _scoped(
    s: AsyncSession, principal: Principal, request_id: str, capability: Capability, *, lock: bool = False
) -> InformationRequest:
    rid = decode_id(Prefix.REQUEST, request_id)
    if rid is None:
        raise DomainError(ErrorCode.RESOURCE_NOT_FOUND)
    q = select(InformationRequest).where(
        InformationRequest.id == rid,
        InformationRequest.family_link_id.in_(scoped_link_ids(principal, capability)),
    )
    row = (await s.execute(q.with_for_update() if lock else q)).scalar_one_or_none()
    if row is None:
        raise DomainError(ErrorCode.RESOURCE_NOT_FOUND)
    return row


async def _create(
    request: Request,
    body: sc.RequestCreate,
    idempotency_key: str | None,
    principal: Principal,
    *,
    documents: bool,
) -> Any:
    svc: Any = services_of(request)
    ctx = principal.ctx
    route = "POST /partner/documents/requests" if documents else "POST /partner/requests"
    async with svc.db.transaction(ctx.rls) as s:
        replay = await svc.idempotency.begin(
            s,
            org_id=ctx.org_id,
            user_id=ctx.user_id,
            key=idempotency_key,
            route=route,
            body=await request.body(),
        )
        if replay is not None:
            return JSONResponse(replay.body, status_code=replay.status)
        req = await svc.requests.create(s, principal, body, request_meta(request), documents_only=documents)
        await s.refresh(req)
        out = (await partner_out(s, req)).model_dump(mode="json")
        await svc.idempotency.complete(
            s, user_id=ctx.user_id, key=idempotency_key or "", status=201, body=out
        )
    return JSONResponse(out, status_code=201, headers={"ETag": etag(out["version"])})


async def _list(
    request: Request,
    principal: Principal,
    *,
    kind: str | None,
    status: str | None,
    family_id: str | None,
    limit: int,
) -> sc.RequestList:
    svc: Any = services_of(request)
    async with svc.db.transaction(principal.ctx.rls) as s:
        q = (
            select(InformationRequest)
            .where(InformationRequest.family_link_id.in_(scoped_link_ids(principal, Capability.REQUEST_READ)))
            .order_by(InformationRequest.created_at.desc())
            .limit(limit)
        )
        if kind:
            q = q.where(InformationRequest.kind == kind)
        if status:
            q = q.where(InformationRequest.status == status)
        if family_id:
            lid = decode_id(Prefix.FAMILY_LINK, family_id)
            if lid is None:
                return sc.RequestList(data=[])
            q = q.where(InformationRequest.family_link_id == lid)
        rows = list((await s.execute(q)).scalars())
        counts: dict[uuid.UUID, tuple[int, int]] = {}
        if rows:
            done = func.count().filter(RequestItem.status.in_((ItemStatus.ACCEPTED, ItemStatus.WAIVED)))
            for rid, total, n_done in (
                await s.execute(
                    select(RequestItem.request_id, func.count(), done)
                    .where(RequestItem.request_id.in_([r.id for r in rows]))
                    .group_by(RequestItem.request_id)
                )
            ).tuples():
                counts[rid] = (total, n_done)
        return sc.RequestList(
            data=[
                sc.RequestSummary(
                    id=encode_id(Prefix.REQUEST, r.id),
                    request_no=request_no(r),
                    family_id=encode_id(Prefix.FAMILY_LINK, r.family_link_id),
                    kind=r.kind,
                    category_code=r.category_code,
                    status=r.status,
                    priority=r.priority,
                    due_at=r.due_at,
                    items_total=counts.get(r.id, (0, 0))[0],
                    items_done=counts.get(r.id, (0, 0))[1],
                    created_at=r.created_at,
                )
                for r in rows
            ]
        )


@router.post("/requests", status_code=201)
async def create_request(
    body: sc.RequestCreate,
    request: Request,
    idempotency_key: str | None = Header(default=None, alias=IDEMPOTENCY_HEADER),
    principal: Principal = authorize(Capability.REQUEST_CREATE),
) -> Any:
    return await _create(request, body, idempotency_key, principal, documents=False)


@router.post("/documents/requests", status_code=201)
async def create_document_request(
    body: sc.RequestCreate,
    request: Request,
    idempotency_key: str | None = Header(default=None, alias=IDEMPOTENCY_HEADER),
    principal: Principal = authorize(Capability.REQUEST_CREATE),
) -> Any:
    return await _create(request, body, idempotency_key, principal, documents=True)


@router.get("/requests")
async def list_requests(
    request: Request,
    *,
    kind: KindQ = None,
    status: StatusQ = None,
    family_id: str | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    principal: Principal = authorize(Capability.REQUEST_READ),
) -> sc.RequestList:
    return await _list(request, principal, kind=kind, status=status, family_id=family_id, limit=limit)


@router.get("/documents/requests")
async def list_document_requests(
    request: Request,
    *,
    status: StatusQ = None,
    family_id: str | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    principal: Principal = authorize(Capability.REQUEST_READ),
) -> sc.RequestList:
    return await _list(request, principal, kind="DOCUMENT", status=status, family_id=family_id, limit=limit)


@router.get("/requests/{request_id}")
async def get_request(
    request_id: str,
    request: Request,
    response: Response,
    principal: Principal = authorize(Capability.REQUEST_READ),
) -> sc.RequestOut:
    svc: Any = services_of(request)
    async with svc.db.transaction(principal.ctx.rls) as s:
        row = await _scoped(s, principal, request_id, Capability.REQUEST_READ)
        response.headers["ETag"] = etag(row.version)
        return await partner_out(s, row)


async def _mutate(  # noqa: PLR0917 - one dispatcher for the mutating routes
    request: Request,
    response: Response,
    principal: Principal,
    request_id: str,
    capability: Capability,
    action: str,
    *,
    if_match: str | None = None,
    body: Any = None,
) -> sc.RequestOut:
    svc: Any = services_of(request)
    meta = request_meta(request)
    async with svc.db.transaction(principal.ctx.rls) as s:
        row = await _scoped(s, principal, request_id, capability, lock=True)
        if action == "patch":
            require_if_match(if_match, row.version)
            await svc.requests.patch(s, principal, row, body, meta)
        elif action == "send":
            await svc.requests.send(s, principal, row, meta)
        elif action == "cancel":
            await svc.requests.cancel(s, principal, row, meta)
        elif action == "review":
            await svc.requests.review(s, principal, row, body, meta)
        else:  # comment
            await svc.requests.comment(s, row, body, "PARTNER_USER", principal.ctx.user_id)
        await s.flush()
        await s.refresh(row)
        response.headers["ETag"] = etag(row.version)
        return await partner_out(s, row)


@router.patch("/requests/{request_id}")
async def patch_request(  # noqa: PLR0917 - FastAPI parameters
    request_id: str,
    body: sc.RequestPatch,
    request: Request,
    response: Response,
    if_match: str | None = Header(default=None, alias="If-Match"),
    principal: Principal = authorize(Capability.REQUEST_UPDATE),
) -> sc.RequestOut:
    return await _mutate(
        request,
        response,
        principal,
        request_id,
        Capability.REQUEST_UPDATE,
        "patch",
        if_match=if_match,
        body=body,
    )


@router.post("/requests/{request_id}/send")
async def send_request(
    request_id: str,
    request: Request,
    response: Response,
    principal: Principal = authorize(Capability.REQUEST_UPDATE),
) -> sc.RequestOut:
    return await _mutate(request, response, principal, request_id, Capability.REQUEST_UPDATE, "send")


@router.post("/requests/{request_id}/cancel")
async def cancel_request(
    request_id: str,
    request: Request,
    response: Response,
    principal: Principal = authorize(Capability.REQUEST_UPDATE),
) -> sc.RequestOut:
    return await _mutate(request, response, principal, request_id, Capability.REQUEST_UPDATE, "cancel")


@router.post("/requests/{request_id}/review")
async def review_request(
    request_id: str,
    body: sc.ReviewIn,
    request: Request,
    response: Response,
    principal: Principal = authorize(Capability.REQUEST_REVIEW),
) -> sc.RequestOut:
    return await _mutate(
        request, response, principal, request_id, Capability.REQUEST_REVIEW, "review", body=body
    )


@router.post("/requests/{request_id}/comments")
async def comment_request(
    request_id: str,
    body: sc.CommentIn,
    request: Request,
    response: Response,
    principal: Principal = authorize(Capability.REQUEST_UPDATE),
) -> sc.RequestOut:
    return await _mutate(
        request, response, principal, request_id, Capability.REQUEST_UPDATE, "comment", body=body
    )


@router.get("/catalog")
async def catalog(request: Request, principal: Principal = authorize(Capability.REQUEST_READ)) -> sc.Catalog:
    """Codes a composer may offer: Tijori's category schema and this organisation's purposes."""
    svc: Any = services_of(request)
    schema = await svc.consents.schema()
    async with svc.db.transaction(principal.ctx.rls) as s:
        partner_type = (
            await s.execute(select(Organisation.partner_type).where(Organisation.id == principal.ctx.org_id))
        ).scalar_one()
        allowed = await purposes.list_for(s, partner_type)
    return sc.Catalog(
        schema_version=schema.version,
        categories=[sc.CategoryOut(code=c, label=label) for c, label in schema.category_labels.items()],
        fields=[
            sc.CatalogEntry(code=code, label=schema.item_labels.get(code, code), category_code=cat)
            for code, cat in schema.fields.items()
        ],
        document_types=[
            sc.CatalogEntry(code=code, label=label, category_code=cat)
            for code, (cat, label) in schema.document_types.items()
        ],
        purposes=[
            sc.PurposeOut(
                code=p.code, label=p.label, description=p.description, max_duration_days=p.max_duration_days
            )
            for p in allowed
        ],
        durations=[*purposes.DURATIONS, "CUSTOM"],
    )
