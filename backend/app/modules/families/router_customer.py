"""Customer-surface partner links (T-071, design §13.5). Mounted at /api/v1/app on the customer API.

The customer's family comes from their core-issued token; RLS (``app.family_id``) confines every
query to that family's links. Decisions need a family approver who signed in recently.
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Request

from app.authz.customer_context import CustomerContext, customer_session
from app.authz.guards import services_of
from app.core.errors import DomainError, ErrorCode
from app.core.ids import Prefix, decode_id, encode_id
from app.modules.families import schemas as sc
from app.modules.families.links import LinkAction
from app.modules.families.models import FamilyLink
from app.modules.families.service import OrgPublic

router = APIRouter(prefix="/app", tags=["customer-links"])


def _link_id(value: str) -> uuid.UUID:
    decoded = decode_id(Prefix.FAMILY_LINK, value)
    if decoded is None:
        raise DomainError(ErrorCode.RESOURCE_NOT_FOUND)
    return decoded


def _out(link: FamilyLink, org: OrgPublic) -> sc.CustomerLinkOut:
    return sc.CustomerLinkOut(
        id=encode_id(Prefix.FAMILY_LINK, link.id),
        status=link.status,
        origin=link.origin,
        organisation=sc.OrganisationPublic(
            id=encode_id(Prefix.ORGANISATION, org.id),
            display_name=org.display_name,
            partner_type=org.partner_type,
            verified=org.status == "ACTIVE" and org.verification_status == "VERIFIED",
        ),
        message=link.invitation_message,
        purpose_code=link.purpose_code,
        summary_scope=link.summary_scope,
        created_at=link.created_at,
        expires_at=link.invitation_expires_at,
    )


@router.get("/partner-links")
async def list_links(request: Request, ctx: CustomerContext = customer_session()) -> sc.CustomerLinkList:
    svc: Any = services_of(request)
    return sc.CustomerLinkList(data=[_out(link, org) for link, org in await svc.families.customer_links(ctx)])


@router.post("/partner-links/claim", status_code=204)
async def claim_link(
    body: sc.ClaimLink, request: Request, ctx: CustomerContext = customer_session(approver=True)
) -> None:
    svc: Any = services_of(request)
    await svc.families.claim(ctx, body.token)


async def _decide(
    request: Request, ctx: CustomerContext, link_id: str, action: LinkAction, **kw: Any
) -> sc.CustomerLinkOut:
    svc: Any = services_of(request)
    lid = _link_id(link_id)
    await svc.families.decide(ctx, lid, action, **kw)
    link, org = next(pair for pair in await svc.families.customer_links(ctx) if pair[0].id == lid)
    return _out(link, org)


@router.post("/partner-links/{link_id}/accept")
async def accept_link(
    link_id: str,
    body: sc.AcceptLink,
    request: Request,
    ctx: CustomerContext = customer_session(approver=True),
) -> sc.CustomerLinkOut:
    return await _decide(request, ctx, link_id, LinkAction.ACCEPT, scope=body.summary_scope)


@router.post("/partner-links/{link_id}/decline")
async def decline_link(
    link_id: str, request: Request, ctx: CustomerContext = customer_session(approver=True)
) -> sc.CustomerLinkOut:
    return await _decide(request, ctx, link_id, LinkAction.DECLINE)


@router.post("/partner-links/{link_id}/pause")
async def pause_link(
    link_id: str, request: Request, ctx: CustomerContext = customer_session(approver=True)
) -> sc.CustomerLinkOut:
    return await _decide(request, ctx, link_id, LinkAction.PAUSE)


@router.post("/partner-links/{link_id}/resume")
async def resume_link(
    link_id: str, request: Request, ctx: CustomerContext = customer_session(approver=True)
) -> sc.CustomerLinkOut:
    return await _decide(request, ctx, link_id, LinkAction.RESUME)


@router.post("/partner-links/{link_id}/end")
async def end_link(
    link_id: str, request: Request, ctx: CustomerContext = customer_session(approver=True)
) -> sc.CustomerLinkOut:
    return await _decide(request, ctx, link_id, LinkAction.END)
