"""Partner referrals API (T-115, T-118; design §13.3, §13.4)."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Query, Request, Response
from sqlalchemy import func, select

from app.authz.capabilities import Capability
from app.authz.guards import authorize, request_meta, services_of
from app.authz.pdp import Principal
from app.authz.visibility import visible_link_ids
from app.core.errors import DomainError, ErrorCode, FieldError
from app.core.ids import Prefix, decode_id, encode_id
from app.core.pagination import SortSpec, apply_keyset, build_page, clamp_limit
from app.modules.families.models import FamilyLink, FamilySnapshot
from app.modules.families.schemas import PageInfo
from app.modules.referrals import schemas as sc
from app.modules.referrals.codes import link_url, render_qr
from app.modules.referrals.funnel import funnel_counts
from app.modules.referrals.models import Referral, ReferralCode, ReferralEvent, Stage
from app.modules.tiers import service as tiers

router = APIRouter(prefix="/partner", tags=["referrals"])
SORT = SortSpec("attributed_at", Referral.attributed_at, descending=True)


def link_out(code: ReferralCode, base: str) -> sc.LinkOut:
    return sc.LinkOut(
        id=encode_id(Prefix.REFERRAL_LINK, code.id),
        code=code.code,
        kind=code.kind,
        label=code.label,
        campaign_code=code.campaign_code,
        owner_user_id=encode_id(Prefix.USER, code.owner_user_id) if code.owner_user_id else None,
        url=link_url(base, code),
        status=code.status,
        created_at=code.created_at,
    )


@router.get("/referrals")
async def list_referrals(  # noqa: PLR0917 - FastAPI query parameters
    request: Request,
    from_: Annotated[datetime | None, Query(alias="from")] = None,
    to: datetime | None = None,
    code_id: str | None = None,
    cursor: str | None = None,
    limit: Annotated[int | None, Query(ge=1, le=100)] = None,
    principal: Principal = authorize(Capability.REFERRAL_READ),
) -> sc.ReferralList:
    svc: Any = services_of(request)
    org_id = principal.ctx.org_id
    filters = {
        "from": from_.isoformat() if from_ else None,
        "to": to.isoformat() if to else None,
        "code": code_id,
    }
    async with svc.db.transaction(principal.ctx.rls) as s:
        where_ref: list[Any] = [Referral.org_id == org_id]
        where_evt: list[Any] = []
        if code_id is not None:
            cid = decode_id(Prefix.REFERRAL_LINK, code_id)
            if cid is None:
                empty = sc.Funnel(clicks=0, leads=0, signups=0, activations=0, paid=0, conversion_rate=0.0)
                return sc.ReferralList(funnel=empty, data=[], page=PageInfo(next_cursor=None, has_more=False))
            where_ref.append(Referral.code_id == cid)
            where_evt.append(ReferralEvent.code_id == cid)
        if from_ is not None:
            where_ref.append(Referral.attributed_at >= from_)
            where_evt.append(ReferralEvent.occurred_at >= from_)
        if to is not None:
            where_ref.append(Referral.attributed_at < to)
            where_evt.append(ReferralEvent.occurred_at < to)
        counts = await funnel_counts(s, org_id, where_evt)
        reached = (
            await s.execute(
                select(
                    func.count().filter(Referral.stage != Stage.SIGNUP),
                    func.count().filter(Referral.first_paid_at.is_not(None)),
                ).where(*where_ref)
            )
        ).one()
        clicks, paid = counts.get("CLICK", 0), int(reached[1])
        funnel = sc.Funnel(
            clicks=clicks,
            leads=counts.get("LEAD", 0),
            signups=counts.get("SIGNUP", 0),
            activations=int(reached[0]),
            paid=paid,
            conversion_rate=round(paid / clicks, 4) if clicks else 0.0,
        )
        size = clamp_limit(limit)
        after = svc.cursors.decode(cursor, sort=SORT.name, filters=filters) if cursor else None
        q = apply_keyset(
            select(Referral, ReferralCode.code)
            .join(ReferralCode, ReferralCode.id == Referral.code_id)
            .where(*where_ref),
            sort=SORT,
            id_column=Referral.id,
            after=after,
            limit=size,
        )
        rows = list((await s.execute(q)).tuples())
        page = build_page(
            rows,
            limit=size,
            codec=svc.cursors,
            sort=SORT,
            sort_value=lambda r: r[0].attributed_at,
            row_id=lambda r: r[0].id,
            filters=filters,
        )
        names: dict[Any, str] = {}
        families = {r.family_id for r, _ in page.items if r.family_id}
        if families and Capability.FAMILY_READ in principal.capabilities:
            # A family's name is shown only while its link is ACTIVE and the caller may see it.
            names = dict(
                (
                    await s.execute(
                        select(FamilyLink.family_id, FamilySnapshot.display_name)
                        .join(FamilySnapshot, FamilySnapshot.family_link_id == FamilyLink.id)
                        .where(
                            FamilyLink.family_id.in_(families),
                            FamilyLink.id.in_(visible_link_ids(principal, Capability.FAMILY_READ)),
                        )
                    )
                )
                .tuples()
                .all()
            )
        data = [
            sc.ReferralRow(
                referral_id=encode_id(Prefix.REFERRAL, r.id),
                stage=r.stage,
                attributed_at=r.attributed_at,
                family_display_name=names.get(r.family_id) if r.family_id else None,
                plan_code=r.plan_code,
                code=code,
                flagged=r.flagged_reason is not None,
            )
            for r, code in page.items
        ]
    return sc.ReferralList(
        funnel=funnel, data=data, page=PageInfo(next_cursor=page.next_cursor, has_more=page.has_more)
    )


@router.get("/referrals/links")
async def list_links(
    request: Request, principal: Principal = authorize(Capability.REFERRAL_READ)
) -> sc.LinkList:
    svc: Any = services_of(request)
    async with svc.db.transaction(principal.ctx.rls) as s:
        codes = (
            await s.execute(
                select(ReferralCode)
                .where(ReferralCode.org_id == principal.ctx.org_id)
                .order_by(ReferralCode.created_at, ReferralCode.id)
            )
        ).scalars()
        tier = await tiers.tier_of(s, principal.ctx.org_id)
        base = svc.settings.referral_link_base
        return sc.LinkList(
            data=[link_out(c, base) for c in codes],
            limit=int(tier.entitlements.get("max_referral_links") or 0),
        )


@router.post("/referrals/links", status_code=201)
async def create_link(
    body: sc.LinkCreate, request: Request, principal: Principal = authorize(Capability.REFERRAL_MANAGE)
) -> sc.LinkOut:
    svc: Any = services_of(request)
    if (body.kind == "CAMPAIGN") != (body.campaign_code is not None):
        raise DomainError(
            ErrorCode.VALIDATION_FAILED,
            [
                FieldError(
                    "campaign_code", "invalid", "Campaign links need a campaign code; other links do not."
                )
            ],
        )
    await svc.limiter.enforce("referral_link_create_user", str(principal.ctx.user_id))
    async with svc.db.transaction(principal.ctx.rls) as s:
        code = await svc.referral_codes.create(
            s,
            principal,
            kind=body.kind,
            label=body.label,
            campaign_code=body.campaign_code,
            meta=request_meta(request),
        )
        await s.refresh(code)
        return link_out(code, svc.settings.referral_link_base)


@router.get("/referrals/links/{referral_link_id}/qr")
async def link_qr(
    referral_link_id: str,
    request: Request,
    format: Annotated[str, Query(pattern=r"^(svg|png)$")] = "svg",  # noqa: A002 - the API's name
    principal: Principal = authorize(Capability.REFERRAL_READ),
) -> Response:
    svc: Any = services_of(request)
    async with svc.db.transaction(principal.ctx.rls) as s:
        code = await svc.referral_codes.get(s, referral_link_id)
        url = link_url(svc.settings.referral_link_base, code)
    content, media = render_qr(url, format)
    return Response(
        content,
        media_type=media,
        headers={
            "Content-Disposition": f'attachment; filename="tijori-referral-{code.code}.{format}"',
            "Cache-Control": "private, max-age=300",
        },
    )
