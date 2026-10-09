"""Partner dashboard API (T-108; design §13.4)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict

from app.authz.capabilities import Capability
from app.authz.guards import authorize, services_of
from app.authz.pdp import Principal

router = APIRouter(prefix="/partner", tags=["dashboard"])


class DashboardOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    generated_at: datetime
    freshness_s: int
    # Only widgets the caller may see are present (REQ-DASH-002).
    counters: dict[str, int]
    lists: dict[str, list[dict[str, Any]]]


@router.get("/dashboard")
async def dashboard(
    request: Request, principal: Principal = authorize(Capability.DASHBOARD_READ)
) -> DashboardOut:
    svc: Any = services_of(request)
    async with svc.db.transaction(principal.ctx.rls) as s:
        return DashboardOut.model_validate(await svc.dashboard.get(s, principal))
