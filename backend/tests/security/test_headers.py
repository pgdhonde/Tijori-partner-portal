"""Security headers on every route of every surface (T-131; REQ-SEC-001 – REQ-SEC-003).

The app-skeleton tests check the header middleware on sample paths; this walks every real route
of the partner, customer and admin surfaces, unauthenticated, and checks the headers on whatever
comes back (401, 403, 404, 422 or 503). Error responses are where headers are most often lost.
"""

from __future__ import annotations

import re
import uuid
from typing import Any

import pytest
from fastapi.routing import APIRoute

from app.core.app_factory import API_PREFIX
from app.core.security_headers import API_CSP
from app.entrypoints import admin_partner_api, customer_partner_api, partner_api

pytestmark = pytest.mark.usefixtures("clean_db")
EXPECTED = {
    "content-security-policy": API_CSP,
    "x-content-type-options": "nosniff",
    "x-frame-options": "DENY",
    "referrer-policy": "no-referrer",
    "cross-origin-opener-policy": "same-origin",
    "cross-origin-resource-policy": "same-origin",
}


def routes(routers: Any) -> list[tuple[str, str]]:
    out = []
    for router in routers:
        for route in router.routes:
            if isinstance(route, APIRoute):
                path = re.sub(r"\{[a-z_]+\}", lambda _: f"x_{uuid.uuid4().hex[:26]}", route.path)
                out.extend((m, API_PREFIX + path) for m in sorted(route.methods or ()))
    return out


def check(response: Any, where: str) -> None:
    for name, value in EXPECTED.items():
        assert response.headers.get(name) == value, (where, name, response.status_code)
    assert response.headers["x-request-id"].startswith("req_"), where
    assert "no-store" in response.headers.get("cache-control", ""), where


async def test_partner_surface_headers(client: Any) -> None:
    seen = routes(partner_api.ROUTERS)
    assert len(seen) > 100
    for method, path in seen:
        check(await client.request(method, path, json={}), f"{method} {path}")


async def test_customer_surface_headers(customer_client: Any) -> None:
    for method, path in routes(customer_partner_api.ROUTERS):
        check(await customer_client.request(method, path, json={}), f"{method} {path}")


async def test_admin_surface_headers(admin_client: Any) -> None:
    for method, path in routes(admin_partner_api.ROUTERS):
        check(await admin_client.request(method, path, json={}), f"{method} {path}")
