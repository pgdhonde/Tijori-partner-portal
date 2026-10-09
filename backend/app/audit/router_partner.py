"""Partner audit search and exports (T-127; REQ-AUD-006, design §13.3, §13.4)."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.audit.models import AuditEvent, AuditExport
from app.audit.query import SORT, Filters, present
from app.audit.writer import ActorType, AuditEntry, Result
from app.authz.capabilities import Capability
from app.authz.guards import authorize, request_meta, services_of
from app.authz.pdp import Principal
from app.core import events
from app.core.clock import utcnow
from app.core.errors import DomainError, ErrorCode
from app.core.ids import Prefix, decode_id, encode_id, uuid7
from app.core.pagination import apply_keyset, build_page, clamp_limit
from app.modules.families.schemas import PageInfo
from app.modules.onboarding.schemas import Strict

router = APIRouter(prefix="/partner", tags=["audit"])
ResultFilter = Annotated[str | None, Query(pattern=r"^(ALLOWED|DENIED|FAILED)$")]
ActionFilter = Annotated[str | None, Query(pattern=r"^[a-z][a-z_.]{1,60}$")]


class Actor(BaseModel):
    type: str
    id: str | None
    name: str | None
    roles: list[str]


class FamilyRef(BaseModel):
    id: str
    display_name: str | None


class ObjectRef(BaseModel):
    type: str | None
    id: str | None


class AuditRow(BaseModel):
    event_id: str
    occurred_at: datetime
    event_type: str
    actor: Actor
    family: FamilyRef | None
    object: ObjectRef
    action: str
    purpose_code: str | None
    permission_id: str | None
    result: str
    request_id: str | None
    ip_prefix: str | None


class AuditList(BaseModel):
    data: list[AuditRow]
    page: PageInfo


class ExportIn(Strict):
    from_: datetime | None = Field(default=None, alias="from")
    to: datetime | None = None
    actor_id: str | None = None
    family_id: str | None = None
    action: Annotated[str | None, Field(pattern=r"^[a-z][a-z_.]{1,60}$")] = None
    result: Annotated[str | None, Field(pattern=r"^(ALLOWED|DENIED|FAILED)$")] = None


class ExportOut(BaseModel):
    id: str
    status: str  # PENDING | READY | FAILED
    row_count: int | None
    sha256: str | None
    download_url: str | None = Field(description="Presigned, valid for 15 minutes; only for the requester.")
    created_at: datetime
    completed_at: datetime | None


@router.get("/audit")
async def search_audit(  # noqa: PLR0917 - FastAPI query parameters
    request: Request,
    from_: Annotated[datetime | None, Query(alias="from")] = None,
    to: datetime | None = None,
    actor_id: str | None = None,
    family_id: str | None = None,
    action: ActionFilter = None,
    result: ResultFilter = None,
    cursor: str | None = None,
    limit: Annotated[int | None, Query(ge=1, le=100)] = None,
    principal: Principal = authorize(Capability.AUDIT_READ),
) -> AuditList:
    svc: Any = services_of(request)
    filters = Filters(
        from_=from_, to=to, actor_id=actor_id, family_id=family_id, action=action, result=result
    )
    if filters.empty:
        return AuditList(data=[], page=PageInfo(next_cursor=None, has_more=False))
    size = clamp_limit(limit)
    async with svc.db.transaction(principal.ctx.rls) as s:
        after = svc.cursors.decode(cursor, sort=SORT.name, filters=filters.as_json()) if cursor else None
        q = await filters.apply(s, select(AuditEvent).where(AuditEvent.org_id == principal.ctx.org_id))
        rows = list(
            (
                await s.execute(apply_keyset(q, sort=SORT, id_column=AuditEvent.id, after=after, limit=size))
            ).scalars()
        )
        page = build_page(
            rows,
            limit=size,
            codec=svc.cursors,
            sort=SORT,
            sort_value=lambda r: r.occurred_at,
            row_id=lambda r: r.id,
            filters=filters.as_json(),
        )
        data = [AuditRow(**r) for r in await present(s, page.items)]
    return AuditList(data=data, page=PageInfo(next_cursor=page.next_cursor, has_more=page.has_more))


def _export_out(svc: Any, e: AuditExport) -> ExportOut:
    return ExportOut(
        id=encode_id(Prefix.AUDIT_EXPORT, e.id),
        status=e.status,
        row_count=e.row_count,
        sha256=e.sha256,
        download_url=svc.audit_exports.download_url(e) if e.status == "READY" else None,
        created_at=e.created_at,
        completed_at=e.completed_at,
    )


@router.post("/audit/exports", status_code=202)
async def request_export(
    body: ExportIn, request: Request, principal: Principal = authorize(Capability.AUDIT_EXPORT)
) -> ExportOut:
    svc: Any = services_of(request)
    filters = Filters(
        from_=body.from_, to=body.to, actor_id=body.actor_id, family_id=body.family_id,
        action=body.action, result=body.result,
    )  # fmt: skip
    ctx = principal.ctx
    async with svc.db.transaction(ctx.rls) as s:
        export = AuditExport(
            id=uuid7(),
            org_id=ctx.org_id,
            requested_by=ctx.user_id,
            filters=filters.as_json(),
            status="PENDING",
            created_at=utcnow(),
        )
        s.add(export)
        await s.flush()
        await svc.audit.record(
            s,
            AuditEntry(
                "audit.export_requested",
                "export",
                Result.ALLOWED,
                ActorType.PARTNER_USER,
                actor_id=ctx.user_id,
                org_id=ctx.org_id,
                actor_roles=principal.role_codes,
                object_type="audit_export",
                object_id=export.id,
                session_id=ctx.session_id,
                details={"filters": sorted(filters.as_json())},
            ),
            request_meta(request),
        )
        await events.emit(
            s,
            "partner.audit.export_requested",
            aggregate_type="audit_export",
            aggregate_id=export.id,
            org_id=ctx.org_id,
            data={"export_id": str(export.id), "requested_by": str(ctx.user_id)},
        )
        return _export_out(svc, export)


@router.get("/audit/exports/{export_id}")
async def get_export(
    export_id: str, request: Request, principal: Principal = authorize(Capability.AUDIT_EXPORT)
) -> ExportOut:
    """Only the person who asked for an export may download it: the file names them."""
    svc: Any = services_of(request)
    eid = decode_id(Prefix.AUDIT_EXPORT, export_id)
    async with svc.db.transaction(principal.ctx.rls) as s:
        export = (
            (await s.execute(select(AuditExport).where(AuditExport.id == eid))).scalar_one_or_none()
            if eid
            else None
        )
        if export is None or export.requested_by != principal.ctx.user_id:
            raise DomainError(ErrorCode.RESOURCE_NOT_FOUND)
        return _export_out(svc, export)
