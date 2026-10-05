"""Entrypoint for the partner surface: partner.tijori.ai /api/v1/partner/* and /api/v1/public/*
(design §3.1).

Run: uvicorn --factory app.entrypoints.partner_api:create
"""

from __future__ import annotations

from fastapi import APIRouter, FastAPI

from app.bootstrap import Services, build_app, build_services
from app.core.config import Settings, Surface, get_settings
from app.modules.identity.router_partner import router as identity_router

SURFACE = Surface.PARTNER

# Routers for this surface only. Modules register theirs here as they are built.
ROUTERS: tuple[APIRouter, ...] = (identity_router,)


def build(settings: Settings | None = None, services: Services | None = None) -> FastAPI:
    settings = settings or get_settings()
    return build_app(SURFACE, services or build_services(settings), ROUTERS)


def create() -> FastAPI:
    """uvicorn factory: settings and connections are created at process start, not import."""
    return build()
