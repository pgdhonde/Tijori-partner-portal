"""Admin privacy workflows: retention policies and data-subject requests (T-129;
REQ-PRIV-005, REQ-PRIV-008, design §18.3, §18.4).

* Retention: list the policies and lengthen or shorten one class (never below the floor the
  purge function enforces).
* DSR: a family (through Tijori support) asks for partner-held metadata about it to be corrected
  or deleted: today that is the invitation name and contact a partner typed in. Tijori logs the
  request (30-day SLA), then completes it, which applies the change to the link in the same
  transaction, or rejects it with a reason. Every step is audited.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.authz.admin_context import AdminCapability, AdminContext, admin_authorize
from app.authz.guards import services_of
from app.core.clock import utcnow
from app.core.errors import DomainError, ErrorCode, FieldError
from app.core.ids import Prefix, decode_id, encode_id, uuid7
from app.modules.families.models import FamilyLink
from app.modules.onboarding.schemas import Strict
from app.modules.organisations.admin_service import admin_entry
from app.modules.privacy.models import DsrRequest, RetentionPolicy
from app.modules.privacy.retention import describe

router = APIRouter(prefix="/admin/partners", tags=["admin"])
DSR_SLA = timedelta(days=30)


def _bad(field: str, message: str) -> DomainError:
    return DomainError(ErrorCode.VALIDATION_FAILED, [FieldError(field, "invalid", message)])


# ---------------------------------------------------------------- retention policies


class PolicyOut(BaseModel):
    data_class: str
    retention_days: int
    action: str
    description: str


class PolicyPatch(Strict):
    retention_days: Annotated[int, Field(ge=1, le=36_500)]


@router.get("/retention-policies")
async def list_policies(
    request: Request, ctx: AdminContext = admin_authorize(AdminCapability.ORG_READ)
) -> list[PolicyOut]:
    svc: Any = services_of(request)
    async with svc.db.transaction(ctx.rls()) as s:
        rows = list((await s.execute(select(RetentionPolicy).order_by(RetentionPolicy.data_class))).scalars())
    return [PolicyOut(**p) for p in describe(rows)]


@router.patch("/retention-policies/{data_class}")
async def set_policy(
    data_class: str,
    body: PolicyPatch,
    request: Request,
    ctx: AdminContext = admin_authorize(AdminCapability.PRIVACY_MANAGE),
) -> PolicyOut:
    svc: Any = services_of(request)
    async with svc.db.transaction(ctx.rls()) as s:
        row = (
            await s.execute(
                select(RetentionPolicy).where(RetentionPolicy.data_class == data_class).with_for_update()
            )
        ).scalar_one_or_none()
        if row is None:
            raise DomainError(ErrorCode.RESOURCE_NOT_FOUND)
        before = row.retention_days
        row.retention_days, row.updated_at, row.updated_by_admin = body.retention_days, utcnow(), ctx.admin_id
        await s.flush()
        await svc.audit.record(
            s,
            admin_entry(
                ctx, "privacy.retention_changed", "update", None, object_type="retention_policy",
                details={"data_class": data_class, "before": before, "after": body.retention_days},
            ),
            ctx.meta,
        )  # fmt: skip
        [out] = describe([row])
        return PolicyOut(**out)


# ---------------------------------------------------------------- data-subject requests


class DsrIn(Strict):
    org_id: str
    family_link_id: str
    kind: Literal["CORRECTION", "DELETION"]
    subject: Literal["INVITATION_CONTACT", "INVITATION_NAME"]


class DsrComplete(Strict):
    outcome: Literal["COMPLETED", "REJECTED"]
    resolution: Annotated[str, Field(min_length=3, max_length=500)]
    corrected_name: Annotated[str | None, Field(min_length=1, max_length=120)] = None
    corrected_contact: Annotated[str | None, Field(min_length=3, max_length=254)] = None


class DsrOut(BaseModel):
    id: str
    org_id: str
    family_link_id: str | None
    kind: str
    subject: str
    status: str
    received_at: datetime
    due_at: datetime
    overdue: bool
    completed_at: datetime | None
    resolution: str | None


def _out(r: DsrRequest) -> DsrOut:
    return DsrOut(
        id=encode_id(Prefix.DSR, r.id),
        org_id=encode_id(Prefix.ORGANISATION, r.org_id),
        family_link_id=encode_id(Prefix.FAMILY_LINK, r.family_link_id) if r.family_link_id else None,
        kind=r.kind,
        subject=r.subject,
        status=r.status,
        received_at=r.received_at,
        due_at=r.due_at,
        overdue=r.status == "RECEIVED" and r.due_at < utcnow(),
        completed_at=r.completed_at,
        resolution=r.resolution,
    )


@router.get("/dsr-requests")
async def list_dsr(
    request: Request,
    status: Literal["RECEIVED", "COMPLETED", "REJECTED"] | None = None,
    ctx: AdminContext = admin_authorize(AdminCapability.PRIVACY_MANAGE),
) -> list[DsrOut]:
    svc: Any = services_of(request)
    async with svc.db.transaction(ctx.rls()) as s:
        q = select(DsrRequest).order_by(DsrRequest.due_at).limit(500)
        if status:
            q = q.where(DsrRequest.status == status)
        return [_out(r) for r in (await s.execute(q)).scalars()]


@router.post("/dsr-requests", status_code=201)
async def log_dsr(
    body: DsrIn, request: Request, ctx: AdminContext = admin_authorize(AdminCapability.PRIVACY_MANAGE)
) -> DsrOut:
    svc: Any = services_of(request)
    org_id = decode_id(Prefix.ORGANISATION, body.org_id)
    link_id = decode_id(Prefix.FAMILY_LINK, body.family_link_id)
    if org_id is None or link_id is None:
        raise DomainError(ErrorCode.RESOURCE_NOT_FOUND)
    async with svc.db.transaction(ctx.rls(org_id)) as s:
        link = (
            await s.execute(
                select(FamilyLink.id).where(FamilyLink.id == link_id, FamilyLink.org_id == org_id)
            )
        ).first()
        if link is None:
            raise DomainError(ErrorCode.RESOURCE_NOT_FOUND)
        now = utcnow()
        row = DsrRequest(
            id=uuid7(),
            org_id=org_id,
            family_link_id=link_id,
            kind=body.kind,
            subject=body.subject,
            status="RECEIVED",
            received_at=now,
            due_at=now + DSR_SLA,
            created_by_admin=ctx.admin_id,
        )
        s.add(row)
        await s.flush()
        await _audit(svc, s, ctx, "privacy.dsr_received", row, kind=body.kind, subject=body.subject)
        return _out(row)


@router.post("/dsr-requests/{dsr_id}/complete")
async def complete_dsr(
    dsr_id: str,
    body: DsrComplete,
    request: Request,
    ctx: AdminContext = admin_authorize(AdminCapability.PRIVACY_MANAGE),
) -> DsrOut:
    svc: Any = services_of(request)
    rid = decode_id(Prefix.DSR, dsr_id)
    async with svc.db.transaction(ctx.rls()) as s:
        org = (
            (await s.execute(select(DsrRequest.org_id).where(DsrRequest.id == rid))).scalar_one_or_none()
            if rid
            else None
        )
    if org is None:
        raise DomainError(ErrorCode.RESOURCE_NOT_FOUND)
    async with svc.db.transaction(ctx.rls(org)) as s:
        row = (await s.execute(select(DsrRequest).where(DsrRequest.id == rid).with_for_update())).scalar_one()
        if row.status != "RECEIVED":
            raise DomainError(ErrorCode.CONFLICT_STATE)
        if body.outcome == "COMPLETED":
            await _apply(svc, s, row, body)
        now = utcnow()
        row.status, row.completed_at = body.outcome, now
        row.resolution, row.completed_by_admin = body.resolution, ctx.admin_id
        await s.flush()
        await _audit(
            svc, s, ctx, f"privacy.dsr_{body.outcome.lower()}", row, kind=row.kind, subject=row.subject
        )
        return _out(row)


class _Corrected(BaseModel):
    """Exactly the field the request is about, and only for a correction."""

    kind: str
    subject: str
    name: str | None
    contact: str | None

    @model_validator(mode="after")
    def _matches(self) -> _Corrected:
        wants_name = self.kind == "CORRECTION" and self.subject == "INVITATION_NAME"
        wants_contact = self.kind == "CORRECTION" and self.subject == "INVITATION_CONTACT"
        if (self.name is not None) != wants_name or (self.contact is not None) != wants_contact:
            raise ValueError("give the corrected value for a correction, and nothing for a deletion")
        return self


async def _apply(svc: Any, s: AsyncSession, row: DsrRequest, body: DsrComplete) -> None:
    try:
        fix = _Corrected(
            kind=row.kind, subject=row.subject, name=body.corrected_name, contact=body.corrected_contact
        )
    except ValueError as exc:
        raise _bad("corrected_value", str(exc).split("\n")[-1].strip()) from None
    # Column-only update: the admin role cannot read family links, only fix these fields.
    values: dict[str, Any] = {"updated_at": utcnow()}
    if row.subject == "INVITATION_NAME":
        values["invitation_display_name"] = fix.name  # None for a deletion
    else:
        contact = fix.contact.strip().lower() if fix.contact else None
        values["invitation_contact_enc"] = (
            svc.cipher.encrypt(contact.encode(), context=f"link-contact:{row.family_link_id}".encode())
            if contact
            else None
        )
        values["invitation_contact_bidx"] = (
            svc.blind_index.compute(contact, domain="family-invite-contact") if contact else None
        )
    await s.execute(update(FamilyLink).where(FamilyLink.id == row.family_link_id).values(**values))


async def _audit(
    svc: Any, s: AsyncSession, ctx: AdminContext, event: str, row: DsrRequest, **details: Any
) -> None:
    await svc.audit.record(
        s,
        admin_entry(
            ctx, event, event.rsplit(".", 1)[1], row.org_id,
            object_type="dsr_request", object_id=row.id, details=details,
        ),
        ctx.meta,
    )  # fmt: skip
