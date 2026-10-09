"""Admin next-best-action rules (T-109): read the versions, publish a new one. Published versions
are never edited; publishing retires the previous active version in the same transaction."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field
from sqlalchemy import select, update

from app.authz.admin_context import AdminCapability, AdminContext, admin_authorize
from app.authz.guards import services_of
from app.core.clock import utcnow
from app.core.errors import DomainError, ErrorCode, FieldError
from app.core.ids import uuid7
from app.modules.dashboard import nba
from app.modules.dashboard.models import NbaRuleset
from app.modules.onboarding.schemas import Strict
from app.modules.organisations.admin_service import admin_entry

router = APIRouter(prefix="/admin/partners", tags=["admin"])


class RulesetOut(BaseModel):
    version: int
    status: str
    rules: list[dict[str, Any]]
    created_at: datetime


class RulesetIn(Strict):
    rules: Annotated[list[dict[str, Any]], Field(min_length=1, max_length=nba.MAX_RULES)]


def _out(r: NbaRuleset) -> RulesetOut:
    return RulesetOut(version=r.version, status=r.status, rules=r.rules, created_at=r.created_at)


@router.get("/nba-rules")
async def list_rulesets(
    request: Request, ctx: AdminContext = admin_authorize(AdminCapability.ORG_READ)
) -> list[RulesetOut]:
    svc: Any = services_of(request)
    async with svc.db.transaction(ctx.rls()) as s:
        rows = (await s.execute(select(NbaRuleset).order_by(NbaRuleset.version.desc()))).scalars().all()
    return [_out(r) for r in rows]


@router.post("/nba-rules", status_code=201)
async def publish_ruleset(
    body: RulesetIn, request: Request, ctx: AdminContext = admin_authorize(AdminCapability.CONFIG_MANAGE)
) -> RulesetOut:
    try:
        nba.validate(body.rules)
    except nba.RuleError as e:
        raise DomainError(ErrorCode.VALIDATION_FAILED, [FieldError("rules", "invalid", str(e))]) from None
    svc: Any = services_of(request)
    async with svc.db.transaction(ctx.rls()) as s:
        latest = (
            await s.execute(
                select(NbaRuleset.version).order_by(NbaRuleset.version.desc()).limit(1).with_for_update()
            )
        ).scalar_one_or_none()
        await s.execute(update(NbaRuleset).where(NbaRuleset.status == "ACTIVE").values(status="RETIRED"))
        row = NbaRuleset(
            id=uuid7(),
            version=(latest or 0) + 1,
            rules=body.rules,
            status="ACTIVE",
            created_at=utcnow(),
            created_by_admin=ctx.admin_id,
        )
        s.add(row)
        await s.flush()
        await svc.audit.record(
            s,
            admin_entry(
                ctx,
                "nba_rules.published",
                "create",
                None,
                object_type="nba_ruleset",
                object_id=row.id,
                details={"version": row.version, "rules": len(body.rules)},
            ),
            ctx.meta,
        )
        return _out(row)
