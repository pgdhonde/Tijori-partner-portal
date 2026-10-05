"""Public partner application (T-050). Mounted at /api/v1/public."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request, status

from app.authz.guards import public, request_meta, services_of
from app.modules.onboarding import schemas as sc

router = APIRouter(prefix="/public", tags=["public"])


@router.post("/partner-applications", status_code=status.HTTP_202_ACCEPTED, dependencies=[public])
async def apply(body: sc.PartnerApplicationRequest, request: Request) -> sc.ApplicationAccepted:
    svc: Any = services_of(request)
    await svc.onboarding.apply(body, request_meta(request))
    return sc.ApplicationAccepted()
