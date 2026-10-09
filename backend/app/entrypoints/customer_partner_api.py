"""Entrypoint for the customer surface: app.tijori.ai /api/v1/app/partner-* (design §3.1).

Run: uvicorn --factory app.entrypoints.customer_partner_api:create

Deployed with the ``customer_partner_app`` database role. Only core-issued customer tokens
(``aud=customer``) are accepted, and RLS confines every query to the token's family.
"""

from __future__ import annotations

from fastapi import APIRouter, FastAPI

from app.audit.router_customer import router as access_log_router
from app.bootstrap import Services, build_app, build_services
from app.core.config import Settings, Surface, get_settings
from app.modules.consents.router_customer import router as consents_router
from app.modules.families.router_customer import router as links_router
from app.modules.grants.router_customer import router as grants_router
from app.modules.requests.router_customer import router as requests_router

SURFACE = Surface.CUSTOMER

# Routers for this surface only. Modules register theirs here as they are built.
ROUTERS: tuple[APIRouter, ...] = (
    links_router,
    consents_router,
    grants_router,
    requests_router,
    access_log_router,
)


def build(settings: Settings | None = None, services: Services | None = None) -> FastAPI:
    settings = settings or get_settings()
    services = services or build_services(settings)
    if services.customer_auth is None and settings.is_deployed:
        raise RuntimeError("TJ_CUSTOMER_JWKS is required for the customer surface")
    return build_app(SURFACE, services, ROUTERS)


def create() -> FastAPI:
    return build()
