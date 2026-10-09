"""Entrypoint for the partner surface: partner.tijori.ai /api/v1/partner/* and /api/v1/public/*
(design §3.1).

Run: uvicorn --factory app.entrypoints.partner_api:create
"""

from __future__ import annotations

from fastapi import APIRouter, FastAPI

from app.audit.router_partner import router as audit_router
from app.bootstrap import Services, build_app, build_services
from app.core.config import Settings, Surface, get_settings
from app.modules.commissions.router_partner import router as commissions_router
from app.modules.consents.router_partner import router as consents_router
from app.modules.dashboard.router_partner import router as dashboard_router
from app.modules.families.router_partner import router as families_router
from app.modules.identity.router_partner import router as identity_router
from app.modules.keys.router_partner import router as keys_router
from app.modules.notifications.router_partner import router as notifications_router
from app.modules.onboarding.router_partner import router as onboarding_router
from app.modules.onboarding.router_public import router as public_onboarding_router
from app.modules.organisations.router_partner import router as organisation_router
from app.modules.referrals.router_partner import router as referrals_router
from app.modules.referrals.router_public import router as public_referrals_router
from app.modules.requests.router_partner import router as requests_router
from app.modules.shares.router_partner import router as shares_router
from app.modules.tasks.router_partner import router as tasks_router
from app.modules.team.router_partner import router as team_router

SURFACE = Surface.PARTNER

# Routers for this surface only. Modules register theirs here as they are built.
ROUTERS: tuple[APIRouter, ...] = (
    identity_router,
    public_onboarding_router,
    onboarding_router,
    organisation_router,
    team_router,
    keys_router,
    families_router,
    consents_router,
    shares_router,
    requests_router,
    tasks_router,
    notifications_router,
    dashboard_router,
    referrals_router,
    public_referrals_router,
    commissions_router,
    audit_router,
)


def build(settings: Settings | None = None, services: Services | None = None) -> FastAPI:
    settings = settings or get_settings()
    return build_app(SURFACE, services or build_services(settings), ROUTERS)


def create() -> FastAPI:
    """uvicorn factory: settings and connections are created at process start, not import."""
    return build()
