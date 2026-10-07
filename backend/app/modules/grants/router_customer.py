"""Customer-surface grants and device re-wraps (T-095, T-096; design §8.8, §13.5).

The family sees every grant it has given, to whom, until when, and can revoke any of them at
once. Revocation takes effect on the partner's next key request; plaintext already viewed
cannot be recalled (REQ-GRANT-009, stated in the client).
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit.writer import ActorType
from app.authz.customer_context import CustomerContext, customer_session
from app.authz.guards import services_of
from app.core.clock import utcnow
from app.core.db import set_org
from app.core.errors import DomainError, ErrorCode
from app.core.ids import Prefix, decode_id, encode_id
from app.modules.consents import schemas as sc
from app.modules.consents.models import ConsentRequest
from app.modules.consents.router_customer import key_out, org_out
from app.modules.consents.router_partner import grant_out
from app.modules.families.models import FamilyLink
from app.modules.families.service import ORG_PUBLIC, OrgPublic
from app.modules.grants.models import Grant
from app.modules.organisations.models import Organisation
from app.modules.team.models import PartnerUser

router = APIRouter(prefix="/app", tags=["customer-grants"])


def _id(prefix: str, value: str) -> uuid.UUID:
    decoded = decode_id(prefix, value)
    if decoded is None:
        raise DomainError(ErrorCode.RESOURCE_NOT_FOUND)
    return decoded


async def _grants(s: AsyncSession, *conditions: Any) -> sc.CustomerGrantList:
    rows = (
        await s.execute(
            select(Grant, FamilyLink.id, PartnerUser.full_name, *ORG_PUBLIC)
            .join(FamilyLink, (FamilyLink.org_id == Grant.org_id) & (FamilyLink.family_id == Grant.family_id))
            .join(PartnerUser, PartnerUser.id == Grant.recipient_user_id)
            .join(Organisation, Organisation.id == Grant.org_id)
            .where(*conditions)
            .order_by(Grant.created_at.desc())
            .limit(500)
        )
    ).all()
    now = utcnow()
    out = []
    for g, link_id, name, *org in rows:
        base = grant_out(g, link_id, name, now)
        out.append(
            sc.CustomerGrantOut(
                **base.model_dump(),
                organisation=org_out(OrgPublic(*org)),
                consent_request_id=encode_id(Prefix.CONSENT, g.consent_request_id),
            )
        )
    return sc.CustomerGrantList(data=out)


@router.get("/partner-permissions")
async def list_grants(request: Request, ctx: CustomerContext = customer_session()) -> sc.CustomerGrantList:
    svc: Any = services_of(request)
    async with svc.db.transaction(ctx.rls()) as s:
        return await _grants(s)


@router.post("/partner-permissions/{grant_id}/revoke")
async def revoke_grant(
    grant_id: str,
    body: sc.RevokeIn,
    request: Request,
    ctx: CustomerContext = customer_session(approver=True),
) -> sc.CustomerGrantList:
    svc: Any = services_of(request)
    gid = _id(Prefix.GRANT, grant_id)
    async with svc.db.transaction(ctx.rls()) as s:
        grant = (await s.execute(select(Grant).where(Grant.id == gid))).scalar_one_or_none()
        if grant is None:
            raise DomainError(ErrorCode.RESOURCE_NOT_FOUND)
        if grant.revoked_at is not None:
            raise DomainError(ErrorCode.CONFLICT_STATE)
        await set_org(s, grant.org_id)
        done = await svc.grants.revoke(
            s,
            await svc.grants.with_siblings(s, grant),
            by_type=ActorType.CUSTOMER,
            by_id=ctx.customer_id,
            reason=body.reason,
            meta=ctx.meta,
        )
        return await _grants(s, Grant.id.in_([g.id for g in done]))


@router.post("/partner-consent-requests/{consent_id}/revoke")
async def revoke_consent(
    consent_id: str,
    body: sc.RevokeIn,
    request: Request,
    ctx: CustomerContext = customer_session(approver=True),
) -> sc.CustomerGrantList:
    """Withdraw everything granted under one consent request."""
    svc: Any = services_of(request)
    cid = _id(Prefix.CONSENT, consent_id)
    async with svc.db.transaction(ctx.rls()) as s:
        req = (await s.execute(select(ConsentRequest).where(ConsentRequest.id == cid))).scalar_one_or_none()
        if req is None:
            raise DomainError(ErrorCode.RESOURCE_NOT_FOUND)
        await set_org(s, req.org_id)
        grants = list(
            (
                await s.execute(
                    select(Grant)
                    .where(Grant.consent_request_id == cid, Grant.revoked_at.is_(None))
                    .with_for_update()
                )
            ).scalars()
        )
        if not grants:
            raise DomainError(ErrorCode.CONFLICT_STATE)
        done = await svc.grants.revoke(
            s, grants, by_type=ActorType.CUSTOMER, by_id=ctx.customer_id, reason=body.reason, meta=ctx.meta
        )
        return await _grants(s, Grant.id.in_([g.id for g in done]))


# ================================================================ re-wrap queue (T-096)


@router.get("/partner-rewrap-requests")
async def list_rewraps(request: Request, ctx: CustomerContext = customer_session()) -> sc.RewrapList:
    svc: Any = services_of(request)
    async with svc.db.transaction(ctx.rls()) as s:
        rows = await svc.rewraps.pending(s)
        links = dict(
            (
                await s.execute(
                    select(FamilyLink.org_id, FamilyLink.id).where(FamilyLink.family_id == ctx.family_id)
                )
            )
            .tuples()
            .all()
        )
        return sc.RewrapList(
            data=[
                sc.RewrapOut(
                    id=encode_id(Prefix.REWRAP, r.id),
                    status=r.status,
                    share_id=encode_id(Prefix.SHARE, r.share_id),
                    consent_item_id=encode_id(Prefix.CONSENT_ITEM, g.consent_item_id),
                    family_ref=encode_id(Prefix.FAMILY_LINK, links[r.org_id]),
                    organisation_id=encode_id(Prefix.ORGANISATION, r.org_id),
                    recipient_user_id=encode_id(Prefix.USER, k.user_id),
                    new_key=key_out(k),
                    endorsing_key_id=encode_id(Prefix.KEY, r.endorsing_key_id)
                    if r.endorsing_key_id
                    else None,
                    chain=r.chain,
                    created_at=r.created_at,
                )
                for r, g, k in rows
                if r.org_id in links
            ]
        )


@router.post("/partner-rewrap-requests/{rewrap_id}/complete", status_code=204)
async def complete_rewrap(
    rewrap_id: str,
    body: sc.RewrapComplete,
    request: Request,
    ctx: CustomerContext = customer_session(approver=True),
) -> None:
    svc: Any = services_of(request)
    async with svc.db.transaction(ctx.rls()) as s:
        await svc.rewraps.complete(
            s,
            ctx,
            _id(Prefix.REWRAP, rewrap_id),
            hpke_enc=body.hpke_enc,
            wrapped_dek=body.wrapped_dek,
            hpke_info=body.hpke_info,
        )


@router.post("/partner-rewrap-requests/{rewrap_id}/reject", status_code=204)
async def reject_rewrap(
    rewrap_id: str, request: Request, ctx: CustomerContext = customer_session(approver=True)
) -> None:
    svc: Any = services_of(request)
    async with svc.db.transaction(ctx.rls()) as s:
        await svc.rewraps.reject(s, ctx, _id(Prefix.REWRAP, rewrap_id))
