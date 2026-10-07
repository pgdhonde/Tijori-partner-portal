"""Customer-surface consent requests, share preparation and the decision (T-090, T-091; design §13.5).

Mounted at /api/v1/app on the customer API. RLS confines every read to the family in the
customer's token. The customer client receives each recipient's public keys with their
endorsements so it can verify them before wrapping (REQ-ZK-003, REQ-KEY-007); the server never
receives a data key or plaintext.
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.authz.customer_context import CustomerContext, customer_session
from app.authz.guards import services_of
from app.core.errors import DomainError, ErrorCode
from app.core.ids import Prefix, decode_id, encode_id
from app.modules.consents import decision
from app.modules.consents import schemas as sc
from app.modules.consents.models import ConsentRequest
from app.modules.consents.service import item_out, items_of, recipients_of
from app.modules.families.service import ORG_PUBLIC, OrgPublic
from app.modules.keys.models import KeyStatus, UserKey
from app.modules.organisations.models import Organisation
from app.modules.privacy.models import Purpose
from app.modules.shares.service import b64
from app.modules.team.models import PartnerUser

router = APIRouter(prefix="/app", tags=["customer-consents"])


def _consent_id(value: str) -> uuid.UUID:
    decoded = decode_id(Prefix.CONSENT, value)
    if decoded is None:
        raise DomainError(ErrorCode.RESOURCE_NOT_FOUND)
    return decoded


def key_out(k: UserKey) -> sc.RecipientKeyOut:
    return sc.RecipientKeyOut(
        key_id=encode_id(Prefix.KEY, k.id),
        suite=k.suite,
        enc_public_key=b64(k.enc_public_key) or "",
        sig_public_key=b64(k.sig_public_key) or "",
        fingerprint=k.fingerprint,
        endorsement_type=k.endorsement_type,
        endorsed_by_key_id=encode_id(Prefix.KEY, k.endorsed_by_key_id) if k.endorsed_by_key_id else None,
        endorsement_sig=b64(k.endorsement_sig),
        created_at=k.created_at,
    )


def org_out(org: OrgPublic) -> sc.OrgOut:
    return sc.OrgOut(
        id=encode_id(Prefix.ORGANISATION, org.id),
        display_name=org.display_name,
        partner_type=org.partner_type,
        verified=org.status == "ACTIVE" and org.verification_status == "VERIFIED",
    )


async def _recipients(s: AsyncSession, request: ConsentRequest) -> list[sc.RecipientOut]:
    user_ids = await recipients_of(s, request.id)
    users = dict(
        (await s.execute(select(PartnerUser.id, PartnerUser.full_name).where(PartnerUser.id.in_(user_ids))))
        .tuples()
        .all()
    )
    keys = (
        await s.execute(
            select(UserKey)
            .where(UserKey.user_id.in_(user_ids), UserKey.status == KeyStatus.ACTIVE)
            .order_by(UserKey.created_at)
        )
    ).scalars()
    by_user: dict[uuid.UUID, list[sc.RecipientKeyOut]] = {u: [] for u in user_ids}
    for k in keys:
        by_user[k.user_id].append(key_out(k))
    return [
        sc.RecipientOut(user_id=encode_id(Prefix.USER, u), full_name=users.get(u, ""), keys=by_user[u])
        for u in user_ids
    ]


async def _out(s: AsyncSession, request: ConsentRequest) -> sc.CustomerConsentOut:
    org = OrgPublic(*(await s.execute(select(*ORG_PUBLIC).where(Organisation.id == request.org_id))).one())
    label = (
        (
            await s.execute(
                select(Purpose.label)
                .where(Purpose.code == request.purpose_code)
                .order_by(Purpose.version.desc())
            )
        )
        .scalars()
        .first()
    )
    return sc.CustomerConsentOut(
        id=encode_id(Prefix.CONSENT, request.id),
        family_ref=encode_id(Prefix.FAMILY_LINK, request.family_link_id),
        status=request.status,
        organisation=org_out(org),
        purpose_code=request.purpose_code,
        purpose_label=label or request.purpose_code,
        purpose_detail=request.purpose_detail,
        duration_type=request.duration_type,
        requested_expires_at=request.requested_expires_at,
        expires_at=request.expires_at,
        items=[item_out(i) for i in await items_of(s, request.id)],
        recipients=await _recipients(s, request),
    )


@router.get("/partner-consent-requests")
async def list_consents(
    request: Request, status: str | None = None, ctx: CustomerContext = customer_session()
) -> sc.CustomerConsentList:
    svc: Any = services_of(request)
    async with svc.db.transaction(ctx.rls()) as s:
        q = select(ConsentRequest).order_by(ConsentRequest.created_at.desc()).limit(100)
        if status:
            q = q.where(ConsentRequest.status == status.upper())
        rows = list((await s.execute(q)).scalars())
        return sc.CustomerConsentList(data=[await _out(s, r) for r in rows])


@router.get("/partner-consent-requests/{consent_id}")
async def get_consent(
    consent_id: str, request: Request, ctx: CustomerContext = customer_session()
) -> sc.CustomerConsentOut:
    svc: Any = services_of(request)
    cid = _consent_id(consent_id)
    async with svc.db.transaction(ctx.rls()) as s:
        row = (await s.execute(select(ConsentRequest).where(ConsentRequest.id == cid))).scalar_one_or_none()
        if row is None:
            raise DomainError(ErrorCode.RESOURCE_NOT_FOUND)
        return await _out(s, row)


@router.post("/partner-shares/prepare", status_code=201)
async def prepare_shares(
    body: sc.PrepareRequest, request: Request, ctx: CustomerContext = customer_session(approver=True)
) -> sc.PrepareResponse:
    svc: Any = services_of(request)
    schema = await svc.consents.schema()
    async with svc.db.transaction(ctx.rls()) as s:
        return await decision.prepare(s, ctx, svc.store, body, schema.version)


@router.post("/partner-consent-requests/{consent_id}/decision")
async def decide_consent(
    consent_id: str,
    body: sc.DecisionRequest,
    request: Request,
    ctx: CustomerContext = customer_session(approver=True),
) -> sc.CustomerConsentOut:
    svc: Any = services_of(request)
    cid = _consent_id(consent_id)
    schema = await svc.consents.schema()
    async with svc.db.transaction(ctx.rls()) as s:
        row = await svc.decisions.decide(s, ctx, cid, body, schema)
        await s.flush()
        return await _out(s, row)
