"""T-049: authorisation matrix (REQ-TEST-002)."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from typing import Any

import httpx2
import pytest
from fastapi import APIRouter, Request
from sqlalchemy import text

from app.authz.capabilities import Capability
from app.authz.guards import GUARD_ATTR, _api_routes, _guards, authorize
from app.authz.pdp import Principal
from app.authz.visibility import get_visible_link
from app.bootstrap import Services, build_app
from app.core.app_factory import API_PREFIX
from app.core.config import Environment, Settings, Surface
from app.core.db import RlsContext
from app.core.ids import Prefix, decode_id, encode_id
from app.entrypoints.partner_api import ROUTERS, build
from tests.authz_matrix.registry import MATRIX, Spec
from tests.support.factories import SeedUser, create_link, create_org, create_user, set_org_status


def _guarded_routes(routers: tuple[APIRouter, ...]) -> dict[tuple[str, str], str]:
    """Effective (method, path) -> guard kind, for the routers mounted under API_PREFIX."""
    found: dict[tuple[str, str], str] = {}
    for route in _api_routes(list(routers)):
        for method in route.methods or ():
            found[(method, API_PREFIX + route.path)] = _guards(route.dependant)[0]
    return found


def test_registry_is_complete() -> None:
    """Every partner route has a matrix entry whose kind matches its real guard."""
    app = build(Settings(env=Environment.CI, database_url="postgresql+asyncpg://u:p@127.0.0.1:1/x"))
    assert app.state.guarded_route_count == len({k[1] + k[0] for k in _guarded_routes(ROUTERS)})
    routes = _guarded_routes(ROUTERS)
    missing = sorted(set(routes) - set(MATRIX))
    stale = sorted(set(MATRIX) - set(routes))
    assert missing == [], f"add Spec entries for: {missing}"
    assert stale == [], f"remove stale entries: {stale}"
    wrong = {k: (routes[k], MATRIX[k].kind) for k in routes if routes[k] != MATRIX[k].kind}
    assert wrong == {}


async def _login(client: Any, user: SeedUser) -> str:
    first = (
        await client.post("/api/v1/partner/auth/login", json={"email": user.email, "password": user.password})
    ).json()
    if not first["mfa_required"]:
        return str(first["access_token"])
    r = await client.post(
        "/api/v1/partner/auth/mfa/verify",
        json={"challenge_id": first["challenge_id"], "method": "TOTP", "code": user.totp_now()},
    )
    return str(r.json()["access_token"])


# ---------------------------------------------------------------- session-route cases

SESSION_ROUTES = [(k, v) for k, v in MATRIX.items() if v.kind == "session"]


@pytest.mark.usefixtures("clean_db")
@pytest.mark.parametrize(("key", "spec"), SESSION_ROUTES, ids=[f"{k[0]} {k[1]}" for k, _ in SESSION_ROUTES])
async def test_session_route_cases(client: Any, services: Services, key: tuple[str, str], spec: Spec) -> None:
    org = await create_org(services)
    user = await create_user(services, org, email="matrix@firm.in")
    token = await _login(client, user)
    me = (await client.get("/api/v1/partner/me", headers={"Authorization": f"Bearer {token}"})).json()
    url = key[1].replace("{session_id}", me["session"]["id"]) if spec.path_param == "session_id" else key[1]

    async def call(headers: dict[str, str]) -> Any:
        return await client.request(key[0], url, headers=headers, json=spec.body)

    assert (await call({})).status_code == 401, "anonymous"
    assert (await call({"Authorization": f"Bearer {token[:-4]}AAAA"})).status_code == 401, "tampered token"

    fresh = await create_user(services, org, email="enrol@firm.in", totp=False)
    enrol = await call({"Authorization": f"Bearer {await _login(client, fresh)}"})
    if spec.allow_enrolment:
        assert enrol.status_code != 403
    else:
        assert enrol.json()["code"] == "AUTH_MFA_ENROLMENT_REQUIRED"

    async with services.db.transaction(RlsContext(Surface.PARTNER, org)) as s:
        await s.execute(
            text("UPDATE partner_sessions SET status = 'REVOKED' WHERE user_id = :u"), {"u": user.id}
        )
    assert (await call({"Authorization": f"Bearer {token}"})).json()["code"] == "AUTH_SESSION_REVOKED"


# ---------------------------------------------------------------- capability-route matrix (REQ-TEST-002)
# Proven on a test-only route that uses the real guard and the real visibility rules. Real
# capability routes (M2 onwards) register Spec("capability", ...) entries and reuse these cases.


def _probe_router() -> APIRouter:
    router = APIRouter(prefix="/partner")

    @router.get("/_matrix/families/{link_id}")
    async def probe(
        link_id: str, request: Request, principal: Principal = authorize(Capability.FAMILY_READ)
    ) -> dict[str, str]:
        db = request.app.state.services.db
        async with db.transaction(principal.ctx.rls) as s:
            link = await get_visible_link(s, principal, decode_id(Prefix.FAMILY_LINK, link_id))
        return {"id": encode_id(Prefix.FAMILY_LINK, link.id)}

    return router


@pytest.fixture
async def probe_client(services: Services) -> AsyncIterator[Any]:
    app = build_app(Surface.PARTNER, services, (*ROUTERS, _probe_router()))
    transport = httpx2.ASGITransport(app=app, client=("203.0.113.20", 50000))
    async with httpx2.AsyncClient(transport=transport, base_url="https://partner.tijori.ai") as http:
        yield http


@pytest.mark.usefixtures("clean_db")
async def test_capability_matrix(probe_client: Any, services: Services) -> None:
    org = await create_org(services, name="A")
    other = await create_org(services, name="B")
    advisor = await create_user(services, org, email="adv@a.in", roles=(("ADVISOR", "ASSIGNED", None),))
    colleague = await create_user(services, org, email="col@a.in", roles=(("ADVISOR", "ASSIGNED", None),))
    finance = await create_user(services, org, email="fin@a.in", roles=(("FINANCE_USER", "NONE", None),))
    outsider = await create_user(services, other, email="out@b.in", roles=(("PARTNER_OWNER", "ORG", None),))
    mine = await create_link(services, org, assign_user=advisor.id)
    unrelated = await create_link(services, org)
    base = "/api/v1/partner/_matrix/families/"

    # One login per user: TOTP codes are single-use, so re-logging within 30 s would be refused.
    tokens = {u.id: await _login(probe_client, u) for u in (advisor, colleague, finance, outsider)}

    async def get(user: SeedUser | None, path_id: str) -> Any:
        headers = {"Authorization": f"Bearer {tokens[user.id]}"} if user else {}
        return await probe_client.get(base + path_id, headers=headers)

    def ext(link: uuid.UUID) -> str:
        return encode_id(Prefix.FAMILY_LINK, link)

    # 1 correct partner allowed
    assert (await get(advisor, ext(mine))).status_code == 200
    # 2 other partner denied, indistinguishable from a non-existent ID
    other_org, random_id = await get(outsider, ext(mine)), await get(outsider, ext(uuid.uuid4()))
    assert other_org.status_code == random_id.status_code == 404
    assert other_org.json()["code"] == random_id.json()["code"] == "RESOURCE_NOT_FOUND"
    # 3 same organisation, correct role, not assigned: denied
    assert (await get(colleague, ext(mine))).status_code == 404
    # 4 wrong role denied
    assert (await get(finance, ext(mine))).json()["code"] == "AUTHZ_FORBIDDEN"
    # 5 unrelated family denied
    assert (await get(advisor, ext(unrelated))).status_code == 404
    # 6, 7 expired / revoked permission: pending data grants (M4, T-092)
    # 8 suspended partner denied
    await set_org_status(services, org, "SUSPENDED")
    assert (await get(advisor, ext(mine))).json()["code"] == "ORG_NOT_ACTIVE"
    await set_org_status(services, org, "ACTIVE")
    # 9 anonymous denied
    assert (await get(None, ext(mine))).status_code == 401
    # 10 tampered IDs denied, indistinguishably
    real = ext(mine)
    for tampered in ("lnk_garbage", "fam_" + real[4:], real[:-1] + ("0" if real[-1] != "0" else "1")):
        assert (await get(advisor, tampered)).status_code == 404, tampered


# ---------------------------------------------------------------- every real capability route (M2+)

CAPABILITY_ROUTES = sorted(k for k, v in MATRIX.items() if v.kind == "capability")
_PATH_PREFIXES = {
    "{file_id}": Prefix.FILE,
    "{template_id}": Prefix.AGREEMENT_TEMPLATE,
    "{branch_id}": Prefix.BRANCH,
    "{team_id}": Prefix.TEAM,
    "{user_id}": Prefix.USER,
    "{key_id}": Prefix.KEY,
    "{link_id}": Prefix.FAMILY_LINK,
    "{consent_id}": Prefix.CONSENT,
    "{grant_id}": Prefix.GRANT,
    "{share_id}": Prefix.SHARE,
    "{request_id}": Prefix.REQUEST,
    "{task_id}": Prefix.TASK,
    "{referral_link_id}": Prefix.REFERRAL_LINK,
    "{export_id}": Prefix.AUDIT_EXPORT,
}


def _fill(path: str) -> str:
    for param, prefix in _PATH_PREFIXES.items():
        path = path.replace(param, encode_id(prefix, uuid.uuid4()))
    return path.replace("{section}", "organisation").replace("{item_id}", str(uuid.uuid4()))


def test_capability_specs_name_the_real_guard() -> None:
    """The registry documents each route's capability; it must be the one the guard enforces."""
    for route in _api_routes(list(ROUTERS)):
        for method in route.methods or ():
            spec = MATRIX[(method, API_PREFIX + route.path)]
            if spec.kind != "capability":
                continue
            guard = next(d.call for d in route.dependant.dependencies if getattr(d.call, GUARD_ATTR, None))
            assert guard.__name__ == f"authorize_{Capability(spec.capability).name.lower()}", route.path


@pytest.mark.usefixtures("clean_db")
async def test_every_capability_route_fails_closed(client: Any, services: Services) -> None:
    """Cases 4, 8, 9 and session revocation for every capability route (REQ-TEST-002).

    Guards run before request bodies are parsed, so no valid body is needed to prove a denial.
    """
    org = await create_org(services)
    nobody = await create_user(services, org, email="noroles@a.in", roles=())
    enrolling = await create_user(
        services, org, email="enrol@a.in", totp=False, roles=(("PARTNER_OWNER", "ORG", None),)
    )
    owner = await create_user(services, org, email="owner@a.in", roles=(("PARTNER_OWNER", "ORG", None),))
    tokens = {u.id: await _login(client, u) for u in (nobody, enrolling, owner)}

    async def call(key: tuple[str, str], user: SeedUser | None) -> Any:
        headers = {"Authorization": f"Bearer {tokens[user.id]}"} if user else {}
        return await client.request(key[0], _fill(key[1]), headers=headers)

    for key in CAPABILITY_ROUTES:
        assert (await call(key, None)).status_code == 401, key
        assert (await call(key, nobody)).json()["code"] == "AUTHZ_FORBIDDEN", key
        assert (await call(key, enrolling)).json()["code"] == "AUTH_MFA_ENROLMENT_REQUIRED", key

    await set_org_status(services, org, "SUSPENDED")
    for key in CAPABILITY_ROUTES:
        code = (await call(key, owner)).json().get("code")
        if Capability(MATRIX[key].capability).info.compliance_allowed:
            assert code != "ORG_NOT_ACTIVE", key
        else:
            assert code == "ORG_NOT_ACTIVE", key

    async with services.db.transaction(RlsContext(Surface.PARTNER, org)) as s:
        await s.execute(
            text("UPDATE partner_sessions SET status = 'REVOKED' WHERE user_id = :u"), {"u": owner.id}
        )
    for key in CAPABILITY_ROUTES:
        assert (await call(key, owner)).json()["code"] == "AUTH_SESSION_REVOKED", key
