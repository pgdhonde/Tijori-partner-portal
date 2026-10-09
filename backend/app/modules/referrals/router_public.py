"""Referral click endpoint for the edge Worker (T-116). Mounted at /api/v1/public.

The route's guard is the Worker's HMAC: there is no user session, so it is a ``public`` route
whose dependency authenticates the caller before the body is used. Without an edge secret
configured the endpoint fails closed with 503.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Request

from app.authz.guards import _mark, services_of
from app.core.config import Surface
from app.core.db import RlsContext
from app.core.errors import DomainError, ErrorCode
from app.modules.referrals import schemas as sc
from app.modules.referrals.clicks import verify_edge


async def _edge_guard(request: Request) -> None:
    svc: Any = services_of(request)
    secret = svc.referral_edge_secret
    if not secret:
        raise DomainError(ErrorCode.SERVICE_UNAVAILABLE)
    verify_edge(
        secret,
        request.headers.get("X-Tj-Edge-Timestamp"),
        request.headers.get("X-Tj-Edge-Signature"),
        await request.body(),
    )


edge_worker = Depends(_mark(_edge_guard, "public"))
router = APIRouter(prefix="/public", tags=["public"])


@router.post("/referrals/click", dependencies=[edge_worker])
async def click(body: sc.ClickIn, request: Request) -> sc.ClickOut:
    svc: Any = services_of(request)
    async with svc.db.transaction(RlsContext(Surface.PARTNER, None)) as s:
        result = await svc.clicks.record(
            s,
            code=body.code,
            campaign=body.campaign,
            visitor_hash=body.visitor_hash,
            bot_score=body.bot_score,
        )
    return sc.ClickOut(
        token=result.token, landing_url=svc.settings.referral_landing_url, deduplicated=result.deduplicated
    )
