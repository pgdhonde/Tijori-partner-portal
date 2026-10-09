"""Admin commission plans, assignments, attribution rules and ledger actions (T-119, T-121;
design §13.6). Mounted on the admin surface only.

* Plans: create a DRAFT (the next version of its code), publish it, retire it. A published
  plan's rules are immutable (also enforced by a database trigger).
* Assignments: an organisation's plan (``PUT /organisations/{id}/commission-plan``), or a tier's
  or campaign's (``POST /commission-plan-assignments``). A new assignment ends the previous one
  for the same target at its start, so the history stays complete.
* Attribution rules: publish a new version; the previous version is retired.
* Ledger: list one organisation's entries, and hold, release or approve one entry.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.authz.admin_context import AdminCapability, AdminContext, admin_authorize
from app.authz.guards import services_of
from app.core.clock import utcnow
from app.core.errors import DomainError, ErrorCode, FieldError
from app.core.ids import Prefix, decode_id, encode_id, uuid7
from app.modules.commissions.models import (
    Commission,
    CommissionPlan,
    PlanAssignment,
    PlanStatus,
)
from app.modules.commissions.plans import PlanError, validate_plan
from app.modules.onboarding.schemas import Strict
from app.modules.organisations.admin_service import admin_entry
from app.modules.organisations.models import Organisation
from app.modules.referrals.attribution import RuleError, validate_rule
from app.modules.referrals.models import AttributionRule

router = APIRouter(prefix="/admin/partners", tags=["admin"])
CodeStr = Annotated[str, Field(pattern=r"^[A-Z][A-Z0-9_]{1,40}$")]
CampaignStr = Annotated[str, Field(pattern=r"^[A-Z0-9][A-Z0-9_-]{1,39}$")]


def _bad(field: str, message: str) -> DomainError:
    return DomainError(ErrorCode.VALIDATION_FAILED, [FieldError(field, "invalid", message)])


# ---------------------------------------------------------------- plans


class PlanIn(Strict):
    code: CodeStr
    name: Annotated[str, Field(min_length=1, max_length=120)]
    rules: dict[str, Any]


class PlanOut(BaseModel):
    id: str
    code: str
    version: int
    name: str
    status: str
    rules: dict[str, Any]
    published_at: datetime | None
    created_at: datetime


def _plan_out(p: CommissionPlan) -> PlanOut:
    return PlanOut(
        id=encode_id(Prefix.COMMISSION_PLAN, p.id),
        code=p.code,
        version=p.version,
        name=p.name,
        status=p.status,
        rules=p.rules,
        published_at=p.published_at,
        created_at=p.created_at,
    )


async def _plan(s: AsyncSession, plan_id: str, *, lock: bool = False) -> CommissionPlan:
    pid = decode_id(Prefix.COMMISSION_PLAN, plan_id)
    q = select(CommissionPlan).where(CommissionPlan.id == pid)
    plan = (await s.execute(q.with_for_update() if lock else q)).scalar_one_or_none() if pid else None
    if plan is None:
        raise DomainError(ErrorCode.RESOURCE_NOT_FOUND)
    return plan


@router.get("/commission-plans")
async def list_plans(
    request: Request, ctx: AdminContext = admin_authorize(AdminCapability.ORG_READ)
) -> list[PlanOut]:
    svc: Any = services_of(request)
    async with svc.db.transaction(ctx.rls()) as s:
        rows = (
            await s.execute(
                select(CommissionPlan).order_by(CommissionPlan.code, CommissionPlan.version.desc())
            )
        ).scalars()
        return [_plan_out(p) for p in rows]


@router.post("/commission-plans", status_code=201)
async def create_plan(
    body: PlanIn, request: Request, ctx: AdminContext = admin_authorize(AdminCapability.COMMISSION_MANAGE)
) -> PlanOut:
    try:
        validate_plan(body.rules)
    except PlanError as e:
        raise _bad(f"rules.{e.path}", str(e)) from None
    svc: Any = services_of(request)
    async with svc.db.transaction(ctx.rls()) as s:
        latest = (
            await s.execute(select(func.max(CommissionPlan.version)).where(CommissionPlan.code == body.code))
        ).scalar_one()
        plan = CommissionPlan(
            id=uuid7(),
            code=body.code,
            version=(latest or 0) + 1,
            name=body.name,
            rules=body.rules,
            status=PlanStatus.DRAFT,
            created_at=utcnow(),
            created_by_admin=ctx.admin_id,
        )
        s.add(plan)
        try:
            await s.flush()
        except IntegrityError:
            raise DomainError(ErrorCode.CONFLICT_VERSION) from None  # a concurrent draft took the version
        await _audit(
            svc, s, ctx, "commission_plan.created", plan.id, plan_code=plan.code, version=plan.version
        )
        return _plan_out(plan)


@router.post("/commission-plans/{plan_id}/{action}")
async def change_plan(
    plan_id: str,
    action: Literal["publish", "retire"],
    request: Request,
    ctx: AdminContext = admin_authorize(AdminCapability.COMMISSION_MANAGE),
) -> PlanOut:
    svc: Any = services_of(request)
    async with svc.db.transaction(ctx.rls()) as s:
        plan = await _plan(s, plan_id, lock=True)
        if action == "publish":
            if plan.status != PlanStatus.DRAFT:
                raise DomainError(ErrorCode.CONFLICT_STATE)
            validate_plan(plan.rules)  # drafts were validated; re-check against today's schema
            plan.status, plan.published_at = PlanStatus.PUBLISHED, utcnow()
        else:
            if plan.status != PlanStatus.PUBLISHED:
                raise DomainError(ErrorCode.CONFLICT_STATE)
            plan.status = PlanStatus.RETIRED
        await s.flush()
        done = {"publish": "published", "retire": "retired"}[action]
        await _audit(svc, s, ctx, f"commission_plan.{done}", plan.id, version=plan.version)
        return _plan_out(plan)


# ---------------------------------------------------------------- assignments


class AssignmentIn(Strict):
    plan_id: str
    tier_code: CodeStr | None = None
    campaign_code: CampaignStr | None = None
    effective_from: datetime | None = None

    @model_validator(mode="after")
    def _one_target(self) -> AssignmentIn:
        if (self.tier_code is None) == (self.campaign_code is None):
            raise ValueError("name exactly one of tier_code or campaign_code")
        return self


class OrgAssignmentIn(Strict):
    plan_id: str
    effective_from: datetime | None = None


class AssignmentOut(BaseModel):
    id: str
    plan_id: str
    org_id: str | None
    tier_code: str | None
    campaign_code: str | None
    effective_from: datetime
    effective_to: datetime | None


async def _assign(
    svc: Any, ctx: AdminContext, plan_id: str, target: dict[str, Any], effective_from: datetime | None
) -> AssignmentOut:
    start = effective_from or utcnow()
    async with svc.db.transaction(ctx.rls()) as s:
        plan = await _plan(s, plan_id)
        if plan.status != PlanStatus.PUBLISHED:
            raise _bad("plan_id", "Only a published plan can be assigned.")
        ((column, value),) = target.items()
        current = getattr(PlanAssignment, column) == value
        await s.execute(
            update(PlanAssignment)
            .where(current, PlanAssignment.effective_to.is_(None), PlanAssignment.effective_from < start)
            .values(effective_to=start)
        )
        clash = (
            await s.execute(select(PlanAssignment.id).where(current, PlanAssignment.effective_from >= start))
        ).first()
        if clash is not None:
            raise DomainError(ErrorCode.CONFLICT_STATE)  # a later assignment already starts after this one
        row = PlanAssignment(
            id=uuid7(),
            plan_id=plan.id,
            effective_from=start,
            created_at=utcnow(),
            created_by_admin=ctx.admin_id,
            **target,
        )
        s.add(row)
        await s.flush()
        # Platform configuration: audited without a tenant, naming the target in the details.
        await _audit(
            svc, s, ctx, "commission_plan.assigned", row.id, plan_code=plan.code, version=plan.version,
            target=column, value=str(value),
        )  # fmt: skip
        return AssignmentOut(
            id=encode_id(Prefix.PLAN_ASSIGNMENT, row.id),
            plan_id=encode_id(Prefix.COMMISSION_PLAN, plan.id),
            org_id=encode_id(Prefix.ORGANISATION, row.org_id) if row.org_id else None,
            tier_code=row.tier_code,
            campaign_code=row.campaign_code,
            effective_from=row.effective_from,
            effective_to=row.effective_to,
        )


@router.put("/organisations/{org_id}/commission-plan")
async def assign_org_plan(
    org_id: str,
    body: OrgAssignmentIn,
    request: Request,
    ctx: AdminContext = admin_authorize(AdminCapability.COMMISSION_MANAGE),
) -> AssignmentOut:
    svc: Any = services_of(request)
    oid = decode_id(Prefix.ORGANISATION, org_id)
    async with svc.db.transaction(ctx.rls()) as s:
        found = (
            (await s.execute(select(Organisation.id).where(Organisation.id == oid))).first() if oid else None
        )
    if found is None:
        raise DomainError(ErrorCode.RESOURCE_NOT_FOUND)
    return await _assign(svc, ctx, body.plan_id, {"org_id": oid}, body.effective_from)


@router.post("/commission-plan-assignments", status_code=201)
async def assign_plan(
    body: AssignmentIn,
    request: Request,
    ctx: AdminContext = admin_authorize(AdminCapability.COMMISSION_MANAGE),
) -> AssignmentOut:
    target = {"tier_code": body.tier_code} if body.tier_code else {"campaign_code": body.campaign_code}
    return await _assign(services_of(request), ctx, body.plan_id, target, body.effective_from)


# ---------------------------------------------------------------- attribution rules


class AttributionIn(Strict):
    rule: dict[str, Any]
    effective_from: datetime | None = None


class AttributionOut(BaseModel):
    version: int
    status: str
    rule: dict[str, Any]
    effective_from: datetime


@router.get("/attribution-rules")
async def list_attribution_rules(
    request: Request, ctx: AdminContext = admin_authorize(AdminCapability.ORG_READ)
) -> list[AttributionOut]:
    svc: Any = services_of(request)
    async with svc.db.transaction(ctx.rls()) as s:
        rows = (await s.execute(select(AttributionRule).order_by(AttributionRule.version.desc()))).scalars()
        return [
            AttributionOut(version=r.version, status=r.status, rule=r.rule, effective_from=r.effective_from)
            for r in rows
        ]


@router.post("/attribution-rules", status_code=201)
async def publish_attribution_rule(
    body: AttributionIn, request: Request, ctx: AdminContext = admin_authorize(AdminCapability.CONFIG_MANAGE)
) -> AttributionOut:
    try:
        validate_rule(body.rule)
    except RuleError as e:
        raise _bad("rule", str(e)) from None
    start = body.effective_from or utcnow()
    if start < utcnow():
        raise _bad("effective_from", "A new rule cannot apply to past signups.")
    svc: Any = services_of(request)
    async with svc.db.transaction(ctx.rls()) as s:
        latest = (
            await s.execute(
                select(AttributionRule.version)
                .order_by(AttributionRule.version.desc())
                .limit(1)
                .with_for_update()
            )
        ).scalar_one_or_none()
        row = AttributionRule(
            id=uuid7(),
            version=(latest or 0) + 1,
            rule=body.rule,
            effective_from=start,
            status="ACTIVE",
            created_at=utcnow(),
            created_by_admin=ctx.admin_id,
        )
        s.add(row)
        await s.flush()
        await _audit(svc, s, ctx, "attribution_rule.published", row.id, version=row.version)
        return AttributionOut(
            version=row.version, status=row.status, rule=row.rule, effective_from=row.effective_from
        )


# ---------------------------------------------------------------- ledger


class AdminEntryOut(BaseModel):
    id: str
    org_id: str
    entry_type: str
    amount_minor: int
    status: str
    hold_until: datetime
    hold_reason: str | None
    line_id: str
    plan_version: int
    referral_id: str
    source_type: str
    occurred_at: datetime


def _entry_out(c: Commission) -> AdminEntryOut:
    return AdminEntryOut(
        id=encode_id(Prefix.COMMISSION, c.id),
        org_id=encode_id(Prefix.ORGANISATION, c.org_id),
        entry_type=c.entry_type,
        amount_minor=c.amount_minor,
        status=c.status,
        hold_until=c.hold_until,
        hold_reason=c.hold_reason,
        line_id=c.line_id,
        plan_version=c.plan_version,
        referral_id=encode_id(Prefix.REFERRAL, c.referral_id),
        source_type=c.source_type,
        occurred_at=c.occurred_at,
    )


@router.get("/commissions")
async def list_org_commissions(
    request: Request,
    org_id: str,
    status: Annotated[str | None, Query(pattern=r"^(PENDING|APPROVED|ON_HOLD|REVERSED|PAID)$")] = None,
    ctx: AdminContext = admin_authorize(AdminCapability.ORG_READ),
) -> list[AdminEntryOut]:
    svc: Any = services_of(request)
    oid = decode_id(Prefix.ORGANISATION, org_id)
    if oid is None:
        return []
    async with svc.db.transaction(ctx.rls()) as s:
        q = (
            select(Commission)
            .where(Commission.org_id == oid)
            .order_by(Commission.created_at.desc())
            .limit(500)
        )
        if status:
            q = q.where(Commission.status == status)
        return [_entry_out(c) for c in (await s.execute(q)).scalars()]


class ActionIn(Strict):
    reason_code: Annotated[str, Field(pattern=r"^[A-Z][A-Z_]{2,40}$")] | None = None


@router.post("/commissions/{commission_id}/{action}")
async def commission_action(
    commission_id: str,
    action: Literal["hold", "release", "approve"],
    body: ActionIn,
    request: Request,
    ctx: AdminContext = admin_authorize(AdminCapability.COMMISSION_MANAGE),
) -> AdminEntryOut:
    svc: Any = services_of(request)
    cid = decode_id(Prefix.COMMISSION, commission_id)
    async with svc.db.transaction(ctx.rls()) as s:
        org = (
            (await s.execute(select(Commission.org_id).where(Commission.id == cid))).scalar_one_or_none()
            if cid
            else None
        )
    if org is None:
        raise DomainError(ErrorCode.RESOURCE_NOT_FOUND)
    async with svc.db.transaction(ctx.rls(org)) as s:  # writes need the entry's tenant
        entry = (
            await s.execute(select(Commission).where(Commission.id == cid).with_for_update())
        ).scalar_one()
        await svc.commissions.admin_transition(s, entry, action, ctx, body.reason_code)
        return _entry_out(entry)


async def _audit(svc: Any, s: Any, ctx: AdminContext, event: str, object_id: Any, **details: Any) -> None:
    kind, action = event.split(".", 1)
    await svc.audit.record(
        s,
        admin_entry(ctx, event, action, None, object_type=kind, object_id=object_id, details=details),
        ctx.meta,
    )
