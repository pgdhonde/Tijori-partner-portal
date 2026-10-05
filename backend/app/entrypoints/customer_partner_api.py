"""Entrypoint for the customer surface: app.tijori.ai /api/v1/app/partner-* (design §3.1).

Run: uvicorn --factory app.entrypoints.customer_partner_api:create
"""

from __future__ import annotations

from fastapi import APIRouter, FastAPI

from app.core.app_factory import create_app
from app.core.config import Settings, Surface, get_settings

SURFACE = Surface.CUSTOMER

# Routers for this surface only. Modules register theirs here as they are built.
ROUTERS: tuple[APIRouter, ...] = ()


def build(settings: Settings | None = None) -> FastAPI:
    return create_app(SURFACE, settings or get_settings(), routers=ROUTERS)


def create() -> FastAPI:
    return build()
