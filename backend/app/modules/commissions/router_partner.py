"""Partner commission ledger and summary (T-122; REQ-COMM-005, REQ-DASH-001, design §13.4)."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Query, Request
from pydantic import Field
from sqlalchemy import func, select

from app.authz.capabilities import Capability
from app.authz.guards import authorize, services_of
from app.authz.pdp import Principal
from app.core.ids import Prefix, encode_id
from app.core.pagination import SortSpec, apply_keyset, build_page, clamp_limit
from app.modules.commissions.models import Commission, CommissionPlan, EntryStatus
from app.modules.families.schemas import Out, PageInfo
from app.modules.referrals.models import Referral, ReferralEvent

router = APIRouter(prefix="/partner", tags=["commissions"])
SORT = SortSpec("created_at", Commission.created_at, descending=True)
REVENUE_TYPES = ("PAYMENT", "RENEWAL", "REFUND")


class SourceOut(Out):
    type: str
    occurred_at: datetime


class PlanRef(Out):
    code: str
    version: int


class EntryOut(Out):
    id: str
    entry_type: str
    amount_minor: int
    currency: str
    status: str
    hold_until: datetime
    approved_at: datetime | None
    source: SourceOut
    plan: PlanRef
    line_id: str
    referral_id: str
    reverses_id: str | None


class EntryList(Out):
    data: list[EntryOut]
    page: PageInfo


class NextPayout(Out):
    date: datetime
    estimated_minor: int


class Summary(Out):
    total_referrals: int
    paid_customers: int
    conversion_rate: float = Field(description="paid_customers / total_referrals, 0 when there are none.")
    revenue_generated_minor: int = Field(description="Referred customers' payments net of tax, less refunds.")
    commission_earned_minor: int = Field(description="Every ledger entry, reversals included.")
    approved_minor: int
    pending_minor: int = Field(description="PENDING and ON_HOLD entries.")
    paid_minor: int
    next_payout: NextPayout | None = Field(description="Payouts arrive in Phase 2; null until then.")
    currency: str


@router.get("/commissions")
async def list_commissions(
    request: Request,
    status: Annotated[str | None, Query(pattern=r"^(PENDING|APPROVED|ON_HOLD|REVERSED|PAID)$")] = None,
    cursor: str | None = None,
    limit: Annotated[int | None, Query(ge=1, le=100)] = None,
    principal: Principal = authorize(Capability.COMMISSION_READ),
) -> EntryList:
    svc: Any = services_of(request)
    filters = {"status": status}
    size = clamp_limit(limit)
    async with svc.db.transaction(principal.ctx.rls) as s:
        after = svc.cursors.decode(cursor, sort=SORT.name, filters=filters) if cursor else None
        q = select(Commission, CommissionPlan.code).join(
            CommissionPlan, CommissionPlan.id == Commission.plan_id
        )
        q = q.where(Commission.org_id == principal.ctx.org_id)
        if status:
            q = q.where(Commission.status == status)
        rows = list(
            (
                await s.execute(apply_keyset(q, sort=SORT, id_column=Commission.id, after=after, limit=size))
            ).tuples()
        )
        page = build_page(
            rows,
            limit=size,
            codec=svc.cursors,
            sort=SORT,
            sort_value=lambda r: r[0].created_at,
            row_id=lambda r: r[0].id,
            filters=filters,
        )
    return EntryList(
        data=[
            EntryOut(
                id=encode_id(Prefix.COMMISSION, c.id),
                entry_type=c.entry_type,
                amount_minor=c.amount_minor,
                currency=c.currency,
                status=c.status,
                hold_until=c.hold_until,
                approved_at=c.approved_at,
                source=SourceOut(type=c.source_type, occurred_at=c.occurred_at),
                plan=PlanRef(code=code, version=c.plan_version),
                line_id=c.line_id,
                referral_id=encode_id(Prefix.REFERRAL, c.referral_id),
                reverses_id=encode_id(Prefix.COMMISSION, c.reverses_id) if c.reverses_id else None,
            )
            for c, code in page.items
        ],
        page=PageInfo(next_cursor=page.next_cursor, has_more=page.has_more),
    )


async def summary_of(s: Any, org_id: Any) -> Summary:
    total, paid = (
        await s.execute(
            select(func.count(), func.count().filter(Referral.first_paid_at.is_not(None))).where(
                Referral.org_id == org_id
            )
        )
    ).one()
    revenue = (
        await s.execute(
            select(func.coalesce(func.sum(ReferralEvent.net_minor), 0)).where(
                ReferralEvent.org_id == org_id, ReferralEvent.type.in_(REVENUE_TYPES)
            )
        )
    ).scalar_one()
    by_status = dict(
        (
            await s.execute(
                select(Commission.status, func.sum(Commission.amount_minor))
                .where(Commission.org_id == org_id)
                .group_by(Commission.status)
            )
        )
        .tuples()
        .all()
    )

    def amount(*statuses: str) -> int:
        return int(sum(by_status.get(x) or 0 for x in statuses))

    return Summary(
        total_referrals=int(total),
        paid_customers=int(paid),
        conversion_rate=round(int(paid) / int(total), 4) if total else 0.0,
        revenue_generated_minor=int(revenue),
        commission_earned_minor=amount(*by_status),
        approved_minor=amount(EntryStatus.APPROVED),
        pending_minor=amount(EntryStatus.PENDING, EntryStatus.ON_HOLD),
        paid_minor=amount(EntryStatus.PAID),
        next_payout=None,
        currency="INR",
    )


@router.get("/commissions/summary")
async def commission_summary(
    request: Request, principal: Principal = authorize(Capability.COMMISSION_READ)
) -> Summary:
    svc: Any = services_of(request)
    async with svc.db.transaction(principal.ctx.rls) as s:
        return await summary_of(s, principal.ctx.org_id)
