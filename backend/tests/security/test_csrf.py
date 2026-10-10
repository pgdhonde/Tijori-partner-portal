"""CSRF and cookie scope (T-131; REQ-SEC-004, REQ-SEC-005).

The only cookie-authenticated calls are ``/auth/refresh`` and ``/auth/logout``. They need the
double-submit token: the ``tj_csrf`` cookie value echoed in ``X-CSRF-Token``. Everything else
authenticates with a bearer token only, so a cross-site request that carries cookies gets
nowhere. A foreign origin is never granted CORS access.
"""

from __future__ import annotations

from typing import Any

import pytest

from app.bootstrap import Services
from tests.support.factories import create_org, create_user

pytestmark = pytest.mark.usefixtures("clean_db")
REFRESH = "/api/v1/partner/auth/refresh"


async def signed_in(client: Any, services: Services) -> None:
    org = await create_org(services)
    user = await create_user(services, org, email="csrf@rao.in", roles=(("PARTNER_OWNER", "ORG", None),))
    first = await client.post(
        "/api/v1/partner/auth/login", json={"email": user.email, "password": user.password}
    )
    challenge = first.json()["challenge_id"]
    second = await client.post(
        "/api/v1/partner/auth/mfa/verify",
        json={"challenge_id": challenge, "method": "TOTP", "code": user.totp_now()},
    )
    assert second.status_code == 200, second.text


async def test_refresh_needs_the_double_submit_token(client: Any, services: Services) -> None:
    await signed_in(client, services)
    csrf = client.cookies.get("tj_csrf")
    assert csrf
    assert (await client.post(REFRESH)).json()["code"] == "AUTH_CSRF_FAILED"
    wrong = await client.post(REFRESH, headers={"X-CSRF-Token": "x" + csrf[1:]})
    assert wrong.json()["code"] == "AUTH_CSRF_FAILED"
    ok = await client.post(REFRESH, headers={"X-CSRF-Token": csrf})
    assert ok.status_code == 200, ok.text
    assert ok.json()["access_token"]


async def test_logout_needs_the_token_too(client: Any, services: Services) -> None:
    await signed_in(client, services)
    assert (await client.post("/api/v1/partner/auth/logout")).json()["code"] == "AUTH_CSRF_FAILED"


async def test_cookies_alone_authenticate_nothing_else(client: Any, services: Services) -> None:
    await signed_in(client, services)
    assert client.cookies  # the browser would send these on a cross-site request
    for path in ("/api/v1/partner/me", "/api/v1/partner/team", "/api/v1/partner/families"):
        r = await client.get(path)
        assert r.status_code == 401, path


@pytest.mark.parametrize("origin", ["https://evil.example", "https://partner.tijori.ai.evil.example", "null"])
async def test_foreign_origins_get_no_cors_access(client: Any, origin: str) -> None:
    pre = await client.options(
        REFRESH,
        headers={
            "Origin": origin,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "x-csrf-token",
        },
    )
    assert "access-control-allow-origin" not in pre.headers
    ok = await client.options(
        REFRESH,
        headers={
            "Origin": "https://partner.tijori.ai",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "x-csrf-token",
        },
    )
    assert ok.headers.get("access-control-allow-origin") == "https://partner.tijori.ai"
