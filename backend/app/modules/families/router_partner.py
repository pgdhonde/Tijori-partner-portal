"""Families, readiness, checklist and activity for partners (T-071, T-073–T-079; design §13.3).

Families are addressed by the organisation's *link* ID (``lnk_…``), never by the core family ID,
so two organisations serving the same family cannot correlate it (REQ-LINK-006). Every route
resolves the link through visibility first; anything not visible is a 404 indistinguishable from
an unknown ID (REQ-AUTHZ-002).
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Header, Query, Request
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.authz.capabilities import Capability
from app.authz.guards import authorize, request_meta, services_of
from app.authz.pdp import Principal
from app.authz.visibility import get_visible_link
from app.core.errors import DomainError, ErrorCode
from app.core.idempotency import HEADER as IDEMPOTENCY_HEADER
from app.core.ids import Prefix, decode_id, encode_id
from app.modules.checklists.models import ChecklistComment, ChecklistItem, FamilyChecklist
from app.modules.checklists.service import REMINDER_INTERVAL
from app.modules.families import activity, assignments, queries
from app.modules.families import schemas as sc
from app.modules.families.models import FamilyLink, FamilySnapshot
from app.modules.families.service import InvitationInput, contact_field_error, mask_contact
from app.ports.core_platform import CoreUnavailable

router = APIRouter(prefix="/partner", tags=["families"])


def _id(prefix: str, value: str | None) -> uuid.UUID | None:
    return decode_id(prefix, value) if value else None


def _svc(request: Request) -> Any:
    return services_of(request)


async def _snapshot(svc: Any, s: AsyncSession, link: FamilyLink) -> FamilySnapshot:
    snap = (
        await s.execute(select(FamilySnapshot).where(FamilySnapshot.family_link_id == link.id))
    ).scalar_one_or_none()
    if snap is None:  # projection not there yet (seconds after acceptance): build it now
        try:
            await svc.projector.refresh_link(s, link)
        except CoreUnavailable:
            raise DomainError(ErrorCode.SERVICE_UNAVAILABLE) from None
        snap = (
            await s.execute(select(FamilySnapshot).where(FamilySnapshot.family_link_id == link.id))
        ).scalar_one()
    return snap


# ================================================================ list (T-073)


@router.get("/families")
async def list_families(
    request: Request,
    *,
    advisor_id: str | None = None,
    branch_id: str | None = None,
    city: Annotated[str | None, Query(max_length=80)] = None,
    plan: Annotated[str | None, Query(max_length=40)] = None,
    readiness_gte: Annotated[int | None, Query(ge=0, le=100)] = None,
    readiness_lte: Annotated[int | None, Query(ge=0, le=100)] = None,
    onboarding_stage: Annotated[str | None, Query(pattern=r"^[A-Z_]{3,40}$")] = None,
    referral_source: Annotated[str | None, Query(pattern=r"^[A-Z_]{3,40}$")] = None,
    active_after: datetime | None = None,
    active_before: datetime | None = None,
    q: Annotated[str | None, Query(min_length=2, max_length=80)] = None,
    sort: Annotated[str | None, Query(max_length=40)] = None,
    limit: Annotated[int | None, Query(ge=1, le=100)] = None,
    cursor: Annotated[str | None, Query(max_length=600)] = None,
    principal: Principal = authorize(Capability.FAMILY_READ),
) -> sc.FamilyList:
    svc = _svc(request)
    filters = queries.ListFilters(
        advisor_id=_id(Prefix.USER, advisor_id),
        branch_id=_id(Prefix.BRANCH, branch_id),
        city=city,
        plan=plan,
        readiness_gte=readiness_gte,
        readiness_lte=readiness_lte,
        onboarding_stage=onboarding_stage,
        referral_source=referral_source,
        active_after=active_after,
        active_before=active_before,
        q=q,
    )
    if (advisor_id and filters.advisor_id is None) or (branch_id and filters.branch_id is None):
        return sc.FamilyList(data=[], page=sc.PageInfo(next_cursor=None, has_more=False))
    async with svc.db.transaction(principal.ctx.rls) as s:
        return await queries.list_families(
            s, principal, svc.cursors, filters=filters, sort=sort, limit=limit, cursor=cursor
        )


# ================================================================ invitations (T-071)


def _invitation_out(svc: Any, link: FamilyLink) -> sc.InvitationOut:
    contact = svc.families.contact_of(link)
    return sc.InvitationOut(
        id=encode_id(Prefix.FAMILY_LINK, link.id),
        display_name=link.invitation_display_name,
        contact=mask_contact(contact) if contact else None,
        status=link.status,
        created_at=link.created_at,
        expires_at=link.invitation_expires_at,
    )


@router.get("/families/invitations")
async def list_invitations(
    request: Request, principal: Principal = authorize(Capability.FAMILY_INVITE)
) -> sc.InvitationList:
    """REQ-LINK-002: only what the partner itself entered, and the status."""
    svc = _svc(request)
    async with svc.db.transaction(principal.ctx.rls) as s:
        rows = (
            await s.execute(
                select(FamilyLink)
                .where(FamilyLink.invited_by.is_not(None))
                .order_by(FamilyLink.created_at.desc())
                .limit(200)
            )
        ).scalars()
        return sc.InvitationList(data=[_invitation_out(svc, link) for link in rows])


@router.post("/families/invitations", status_code=201, response_model=sc.InvitationOut)
async def invite_family(
    body: sc.InvitationCreate,
    request: Request,
    idempotency_key: str | None = Header(default=None, alias=IDEMPOTENCY_HEADER),
    principal: Principal = authorize(Capability.FAMILY_INVITE),
) -> Any:
    if not body.email and not body.phone:
        raise contact_field_error()
    svc = _svc(request)
    ctx = principal.ctx
    raw = await request.body()
    async with svc.db.transaction(ctx.rls) as s:
        replay = await svc.idempotency.begin(
            s,
            org_id=ctx.org_id,
            user_id=ctx.user_id,
            key=idempotency_key,
            route="POST /partner/families/invitations",
            body=raw,
        )
        if replay is not None:
            return JSONResponse(replay.body, status_code=replay.status)
        try:
            link = await svc.families.invite(
                s,
                principal,
                InvitationInput(
                    body.display_name,
                    body.email and str(body.email),
                    body.phone,
                    body.message,
                    body.purpose_code,
                ),
                request_meta(request),
            )
        except CoreUnavailable:
            raise DomainError(ErrorCode.SERVICE_UNAVAILABLE) from None
        await s.flush()
        await s.refresh(link)
        out = _invitation_out(svc, link).model_dump(mode="json")
        await svc.idempotency.complete(
            s, user_id=ctx.user_id, key=idempotency_key or "", status=201, body=out
        )
    return JSONResponse(out, status_code=201)


@router.post("/families/invitations/{link_id}/cancel")
async def cancel_invitation(
    link_id: str, request: Request, principal: Principal = authorize(Capability.FAMILY_INVITE)
) -> sc.InvitationOut:
    svc = _svc(request)
    lid = _id(Prefix.FAMILY_LINK, link_id)
    if lid is None:
        raise DomainError(ErrorCode.RESOURCE_NOT_FOUND)
    link = await svc.families.cancel(principal, lid, request_meta(request))
    return _invitation_out(svc, link)


# ================================================================ summary, assignment, activity


async def _visible(s: AsyncSession, principal: Principal, link_id: str, capability: Capability) -> FamilyLink:
    return await get_visible_link(s, principal, _id(Prefix.FAMILY_LINK, link_id), capability)


@router.get("/families/{link_id}")
async def family_summary(
    link_id: str, request: Request, principal: Principal = authorize(Capability.FAMILY_READ)
) -> sc.FamilySummary:
    svc = _svc(request)
    async with svc.db.transaction(principal.ctx.rls) as s:
        link = await _visible(s, principal, link_id, Capability.FAMILY_READ)
        return await queries.summary(s, link, await _snapshot(svc, s, link))


@router.put("/families/{link_id}/assignment")
async def assign_family(
    link_id: str,
    body: sc.AssignmentPut,
    request: Request,
    principal: Principal = authorize(Capability.FAMILY_ASSIGN),
) -> sc.FamilySummary:
    svc = _svc(request)
    ids = {
        "branch_id": _id(Prefix.BRANCH, body.branch_id),
        "team_id": _id(Prefix.TEAM, body.team_id),
        "advisor_id": _id(Prefix.USER, body.advisor_id),
    }
    for field in body.model_fields_set:
        if getattr(body, field) is not None and ids[field] is None:
            raise DomainError(ErrorCode.RESOURCE_NOT_FOUND)
    async with svc.db.transaction(principal.ctx.rls) as s:
        link = await _visible(s, principal, link_id, Capability.FAMILY_ASSIGN)
        link = (
            await s.execute(select(FamilyLink).where(FamilyLink.id == link.id).with_for_update())
        ).scalar_one()
        await assignments.assign(
            s,
            svc.audit,
            principal,
            link,
            sent=set(body.model_fields_set),
            branch_id=ids["branch_id"],
            team_id=ids["team_id"],
            advisor_id=ids["advisor_id"],
            meta=request_meta(request),
        )
        return await queries.summary(s, link, await _snapshot(svc, s, link))


@router.get("/families/{link_id}/activity")
async def family_activity(
    link_id: str,
    request: Request,
    limit: Annotated[int | None, Query(ge=1, le=100)] = None,
    cursor: Annotated[str | None, Query(max_length=600)] = None,
    principal: Principal = authorize(Capability.FAMILY_READ),
) -> sc.ActivityList:
    svc = _svc(request)
    async with svc.db.transaction(principal.ctx.rls) as s:
        link = await _visible(s, principal, link_id, Capability.FAMILY_READ)
        return await activity.feed(s, principal, svc.cursors, link, limit=limit, cursor=cursor)


# ================================================================ checklist (T-077, T-078)


async def _checklist_out(
    s: AsyncSession, link: FamilyLink, checklist: FamilyChecklist | None
) -> sc.ChecklistOut:
    snap_stage = (
        await s.execute(
            select(FamilySnapshot.onboarding_stage).where(FamilySnapshot.family_link_id == link.id)
        )
    ).scalar_one_or_none()
    if checklist is None:
        return sc.ChecklistOut(
            family_id=encode_id(Prefix.FAMILY_LINK, link.id),
            template_version=None,
            onboarding_status=snap_stage,
            items=[],
        )
    items = (
        (
            await s.execute(
                select(ChecklistItem)
                .where(ChecklistItem.checklist_id == checklist.id)
                .order_by(ChecklistItem.position)
            )
        )
        .scalars()
        .all()
    )
    comments: dict[uuid.UUID, list[sc.CommentOut]] = {}
    for c in (
        await s.execute(
            select(ChecklistComment)
            .where(ChecklistComment.item_id.in_([i.id for i in items]))
            .order_by(ChecklistComment.created_at)
        )
    ).scalars():
        comments.setdefault(c.item_id, []).append(
            sc.CommentOut(
                id=str(c.id),
                author_id=encode_id(Prefix.USER, c.author_id),
                body=c.body,
                created_at=c.created_at,
            )
        )
    return sc.ChecklistOut(
        family_id=encode_id(Prefix.FAMILY_LINK, link.id),
        template_version=checklist.template_version,
        onboarding_status=snap_stage,
        items=[
            sc.ChecklistItemOut(
                id=str(i.id),
                item_code=i.item_code,
                label=i.label,
                source=i.source,
                status=i.status,
                due_at=i.due_at,
                assigned_to=encode_id(Prefix.USER, i.assigned_to) if i.assigned_to else None,
                completed_at=i.completed_at,
                reviewed_at=i.reviewed_at,
                can_remind_after=i.last_reminder_at + REMINDER_INTERVAL if i.last_reminder_at else None,
                comments=comments.get(i.id, []),
            )
            for i in items
        ],
    )


async def _checklist(s: AsyncSession, link: FamilyLink) -> FamilyChecklist | None:
    return (
        await s.execute(select(FamilyChecklist).where(FamilyChecklist.family_link_id == link.id))
    ).scalar_one_or_none()


def _item_id(value: str) -> uuid.UUID:
    try:
        return uuid.UUID(value)
    except ValueError:
        raise DomainError(ErrorCode.RESOURCE_NOT_FOUND) from None


@router.get("/families/{link_id}/checklist")
async def get_checklist(
    link_id: str, request: Request, principal: Principal = authorize(Capability.CHECKLIST_READ)
) -> sc.ChecklistOut:
    svc = _svc(request)
    async with svc.db.transaction(principal.ctx.rls) as s:
        link = await _visible(s, principal, link_id, Capability.CHECKLIST_READ)
        return await _checklist_out(s, link, await _checklist(s, link))


async def _for_item_action(
    s: AsyncSession, principal: Principal, link_id: str
) -> tuple[FamilyLink, FamilyChecklist]:
    link = await _visible(s, principal, link_id, Capability.CHECKLIST_MANAGE)
    checklist = await _checklist(s, link)
    if checklist is None:
        raise DomainError(ErrorCode.RESOURCE_NOT_FOUND)
    return link, checklist


@router.patch("/families/{link_id}/checklist/items/{item_id}")
async def update_checklist_item(
    link_id: str,
    item_id: str,
    body: sc.ChecklistItemPatch,
    request: Request,
    principal: Principal = authorize(Capability.CHECKLIST_MANAGE),
) -> sc.ChecklistOut:
    svc = _svc(request)
    assignee = _id(Prefix.USER, body.assigned_to)
    if body.assigned_to and assignee is None:
        raise DomainError(ErrorCode.RESOURCE_NOT_FOUND)
    async with svc.db.transaction(principal.ctx.rls) as s:
        link, checklist = await _for_item_action(s, principal, link_id)
        await svc.checklists.update_item(
            s,
            principal,
            link,
            checklist,
            _item_id(item_id),
            sent=set(body.model_fields_set),
            assigned_to=assignee,
            status=body.status,
            meta=request_meta(request),
        )
        return await _checklist_out(s, link, checklist)


@router.post("/families/{link_id}/checklist/items/{item_id}/remind")
async def remind_checklist_item(
    link_id: str,
    item_id: str,
    request: Request,
    principal: Principal = authorize(Capability.CHECKLIST_MANAGE),
) -> sc.ChecklistOut:
    svc = _svc(request)
    async with svc.db.transaction(principal.ctx.rls) as s:
        link, checklist = await _for_item_action(s, principal, link_id)
        try:
            await svc.checklists.remind(
                s,
                principal,
                link=link,
                checklist=checklist,
                item_id=_item_id(item_id),
                meta=request_meta(request),
            )
        except CoreUnavailable:
            raise DomainError(ErrorCode.SERVICE_UNAVAILABLE) from None
        return await _checklist_out(s, link, checklist)


@router.post("/families/{link_id}/checklist/items/{item_id}/comments", status_code=201)
async def comment_checklist_item(
    link_id: str,
    item_id: str,
    body: sc.CommentCreate,
    request: Request,
    principal: Principal = authorize(Capability.CHECKLIST_MANAGE),
) -> sc.ChecklistOut:
    svc = _svc(request)
    async with svc.db.transaction(principal.ctx.rls) as s:
        link, checklist = await _for_item_action(s, principal, link_id)
        await svc.checklists.comment(
            s,
            principal,
            link=link,
            checklist=checklist,
            item_id=_item_id(item_id),
            body=body.body,
            meta=request_meta(request),
        )
        return await _checklist_out(s, link, checklist)


# ================================================================ readiness (T-076)


@router.get("/readiness/{link_id}")
async def readiness(
    link_id: str, request: Request, principal: Principal = authorize(Capability.READINESS_READ)
) -> sc.ReadinessOut:
    svc = _svc(request)
    async with svc.db.transaction(principal.ctx.rls) as s:
        link = await _visible(s, principal, link_id, Capability.READINESS_READ)
    family = encode_id(Prefix.FAMILY_LINK, link.id)
    if not svc.readiness.shared(link):
        return sc.ReadinessOut(family_id=family, status="NOT_SHARED")  # REQ-RDY-006
    body = await svc.readiness.current(link)
    if body is None:
        return sc.ReadinessOut(family_id=family, status="NOT_YET_COMPUTED")
    return sc.ReadinessOut(family_id=family, status="AVAILABLE", **body)


@router.get("/readiness/{link_id}/history")
async def readiness_history(
    link_id: str,
    request: Request,
    days: Annotated[int, Query(ge=1, le=730)] = 90,
    principal: Principal = authorize(Capability.READINESS_READ),
) -> sc.ReadinessHistoryOut:
    svc = _svc(request)
    async with svc.db.transaction(principal.ctx.rls) as s:
        link = await _visible(s, principal, link_id, Capability.READINESS_READ)
        family = encode_id(Prefix.FAMILY_LINK, link.id)
        if not svc.readiness.shared(link):
            return sc.ReadinessHistoryOut(family_id=family, status="NOT_SHARED", points=[])
        points = await svc.readiness.history(s, link, days=days)
    return sc.ReadinessHistoryOut(
        family_id=family,
        status="AVAILABLE",
        points=[sc.ReadinessPoint(computed_at=at, overall=overall) for at, overall in points],
    )
