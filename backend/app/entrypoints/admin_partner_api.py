"""Entrypoint for the admin surface: admin.tijori.ai /api/v1/admin/partners/* (design §3.1).

Run: uvicorn --factory app.entrypoints.admin_partner_api:create

Deployed with the ``admin_partner_app`` database role, behind Cloudflare Access. It mounts only
admin routers: no share, wrapped-key or device-key route exists in this process (PRIN-07).
"""

from __future__ import annotations

from fastapi import APIRouter, FastAPI

from app.bootstrap import Services, build_app, build_services
from app.core.config import Settings, Surface, get_settings
from app.modules.commissions.router_admin import router as commissions_admin_router
from app.modules.dashboard.router_admin import router as nba_admin_router
from app.modules.onboarding.router_admin import router as onboarding_admin_router
from app.modules.organisations.router_admin import router as organisations_admin_router
from app.modules.organisations.router_termination import router as termination_admin_router
from app.modules.privacy.router_admin import router as privacy_admin_router

SURFACE = Surface.ADMIN

# Routers for this surface only. Modules register theirs here as they are built.
ROUTERS: tuple[APIRouter, ...] = (
    organisations_admin_router,
    onboarding_admin_router,
    nba_admin_router,
    commissions_admin_router,
    termination_admin_router,
    privacy_admin_router,
)


def build(settings: Settings | None = None, services: Services | None = None) -> FastAPI:
    settings = settings or get_settings()
    services = services or build_services(settings)
    if services.admin_auth is None and settings.is_deployed:
        raise RuntimeError("TJ_ADMIN_JWKS is required for the admin surface")
    return build_app(SURFACE, services, ROUTERS)


def create() -> FastAPI:
    return build()
