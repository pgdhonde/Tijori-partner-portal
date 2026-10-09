"""Admin view of an organisation's termination report and its attestation checklist (T-126)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter, Request
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.authz.admin_context import AdminCapability, AdminContext, admin_authorize
from app.authz.guards import services_of
from app.core.clock import utcnow
from app.core.errors import DomainError, ErrorCode
from app.core.ids import Prefix, decode_id
from app.modules.onboarding.schemas import Strict
from app.modules.organisations.admin_service import admin_entry
from app.modules.organisations.models import OrgTermination

router = APIRouter(prefix="/admin/partners", tags=["admin"])


class ChecklistItem(BaseModel):
    code: str
    label: str
    done: bool
    done_at: datetime | None = None


class TerminationOut(BaseModel):
    terminated_at: datetime
    report: dict[str, Any]
    checklist: list[ChecklistItem]
    completed_at: datetime | None


class ChecklistPatch(Strict):
    done: bool


def _out(t: OrgTermination) -> TerminationOut:
    return TerminationOut(
        terminated_at=t.terminated_at,
        report=t.report,
        checklist=[ChecklistItem(**i) for i in t.checklist],
        completed_at=t.completed_at,
    )


async def _load(s: AsyncSession, org_id: str, *, lock: bool = False) -> OrgTermination:
    oid = decode_id(Prefix.ORGANISATION, org_id)
    q = select(OrgTermination).where(OrgTermination.org_id == oid)
    row = (await s.execute(q.with_for_update() if lock else q)).scalar_one_or_none() if oid else None
    if row is None:
        raise DomainError(ErrorCode.RESOURCE_NOT_FOUND)
    return row


@router.get("/organisations/{org_id}/termination")
async def termination_report(
    org_id: str, request: Request, ctx: AdminContext = admin_authorize(AdminCapability.ORG_READ)
) -> TerminationOut:
    svc: Any = services_of(request)
    async with svc.db.transaction(ctx.rls()) as s:
        return _out(await _load(s, org_id))


@router.patch("/organisations/{org_id}/termination/checklist/{code}")
async def tick_checklist(
    org_id: str,
    code: str,
    body: ChecklistPatch,
    request: Request,
    ctx: AdminContext = admin_authorize(AdminCapability.ORG_ENFORCE),
) -> TerminationOut:
    svc: Any = services_of(request)
    oid = decode_id(Prefix.ORGANISATION, org_id)
    async with svc.db.transaction(ctx.rls(oid)) as s:
        row = await _load(s, org_id, lock=True)
        items = [dict(i) for i in row.checklist]
        target = next((i for i in items if i["code"] == code), None)
        if target is None:
            raise DomainError(ErrorCode.RESOURCE_NOT_FOUND)
        now = utcnow()
        target["done"], target["done_at"] = body.done, now.isoformat() if body.done else None
        row.checklist = items
        row.updated_at = now
        row.completed_at = now if all(i["done"] for i in items) else None
        await s.flush()
        await svc.audit.record(
            s,
            admin_entry(
                ctx,
                "organisation.termination_checklist",
                "update",
                row.org_id,
                object_type="organisation",
                object_id=row.org_id,
                details={"item": code, "done": body.done},
            ),
            ctx.meta,
        )
        return _out(row)
