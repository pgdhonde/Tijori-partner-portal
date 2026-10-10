"""Cross-tenant ID swapping (T-131; REQ-AUTHZ-002, REQ-TEST-002).

Organisation A gets one of everything a path can name (family link, request, consent, grant,
share, task, referral link, audit export, branch, team, member, device key, session). The Owner
of organisation B, who holds every capability in B, then calls **every** partner route that has
a path parameter, with A's real IDs filled in.

Nothing may succeed: no 2xx on any route. Reads must answer exactly 403 or 404, which is also
what an ID that never existed gets, so B cannot even learn that A's IDs are real. Afterwards A's
data is checked to be unchanged. Deviation: a fixed fuzz over real IDs instead of schemathesis
(not a dependency); every route is covered because the list comes from the routers themselves.
"""

from __future__ import annotations

import re
from typing import Any

import pytest
from fastapi.routing import APIRoute
from sqlalchemy import text

from app.bootstrap import Services
from app.core.app_factory import API_PREFIX
from app.core.config import Surface
from app.core.db import RlsContext
from app.core.ids import Prefix, encode_id
from app.entrypoints.partner_api import ROUTERS
from tests.integration.test_requests import create as create_request
from tests.support.auth import CustomerIdP, bearer, login
from tests.support.factories import create_branch, create_org, create_team, create_user
from tests.support.sharing import Client, approve, ask, make_world
from tests.support.zk_client import ReferenceCustomer

pytestmark = pytest.mark.usefixtures("clean_db")
SKIP_PARAMS = {"section", "template_id"}  # not tenant resources: onboarding sections, global templates


async def org_a_ids(
    client: Client, customer_client: Client, services: Services, customer_idp: CustomerIdP
) -> dict[str, str]:
    w = await make_world(client, services, customer_idp)
    owner = await create_user(
        services, w.org, email="owner-a@rao.in", roles=(("PARTNER_OWNER", "ORG", None),)
    )
    owner_h = bearer(await login(client, owner))
    consent = await ask(client, w)
    assert (await approve(customer_client, w, consent["id"], ReferenceCustomer())).status_code == 200
    [shared] = (await client.get("/api/v1/partner/documents/shared", headers=w.advisor.h)).json()["data"]
    [grant] = (await client.get("/api/v1/partner/permissions/mine", headers=w.advisor.h)).json()["data"]
    req = await create_request(client, w)
    assert req.status_code == 201, req.text
    task = await client.post(
        "/api/v1/partner/tasks",
        headers=w.advisor.h,
        json={"title": "Call", "owner": {"type": "PARTNER_USER", "id": w.advisor.user_id},
              "due_at": "2099-01-01T00:00:00Z"},
    )  # fmt: skip
    assert task.status_code == 201, task.text
    async with services.db.transaction(RlsContext(Surface.PARTNER, w.org)) as s:
        code = await services.referral_codes.issue_default(s, w.org)
    assert code is not None
    export = await client.post("/api/v1/partner/audit/exports", headers=owner_h, json={})
    branch = await create_branch(services, w.org, "Pune")
    team = await create_team(services, w.org, "Wealth", branch)
    me = (await client.get("/api/v1/partner/me", headers=w.advisor.h)).json()
    return {
        "link_id": w.link,
        "consent_id": consent["id"],
        "grant_id": grant["id"],
        "share_id": shared["share_id"],
        "request_id": req.json()["id"],
        "task_id": task.json()["id"],
        "referral_link_id": encode_id(Prefix.REFERRAL_LINK, code.id),
        "export_id": export.json()["id"],
        "branch_id": encode_id(Prefix.BRANCH, branch),
        "team_id": encode_id(Prefix.TEAM, team),
        "user_id": w.advisor.user_id,
        "key_id": w.advisor.key_id,
        "session_id": me["session"]["id"],
    }


def routes_with_params() -> list[tuple[str, str, set[str]]]:
    out = []
    for router in ROUTERS:
        for route in router.routes:
            if not isinstance(route, APIRoute):
                continue
            params = set(re.findall(r"\{([a-z_]+)\}", route.path))
            if params and not params & SKIP_PARAMS:
                out.extend((m, API_PREFIX + route.path, params) for m in sorted(route.methods or ()))
    return out


async def test_no_route_reaches_another_organisations_resources(
    client: Client, customer_client: Client, services: Services, customer_idp: CustomerIdP
) -> None:
    ids = await org_a_ids(client, customer_client, services, customer_idp)
    org_b = await create_org(services, name="Other LLP")
    owner_b = await create_user(
        services, org_b, email="owner-b@other.in", roles=(("PARTNER_OWNER", "ORG", None),)
    )
    h = bearer(await login(client, owner_b))
    checked = 0
    for method, template, params in routes_with_params():
        path = template
        for p in params:
            path = path.replace(f"{{{p}}}", ids.get(p, "x_missing"))
        query = {"key_id": ids["key_id"]} if path.endswith("/key") else None  # a required query parameter
        r = await client.request(method, path, headers={**h, "If-Match": '"1"'}, json={}, params=query)
        where = f"{method} {template} -> {r.status_code} {r.text[:120]}"
        assert not 200 <= r.status_code < 300, where
        if method == "GET":
            assert r.status_code in (403, 404), where
        checked += 1
    assert checked > 40
    # Organisation A is untouched: still one live link, its task open, its grant active.
    async with services.db.transaction(RlsContext(Surface.PARTNER, None)) as s:
        a_org = (await s.execute(text("SELECT org_id FROM auth_find_login('owner-a@rao.in')"))).scalar_one()
    async with services.db.transaction(RlsContext(Surface.PARTNER, a_org)) as s:
        state: Any = (
            await s.execute(
                text(
                    "SELECT (SELECT status FROM partner_family_links), (SELECT status FROM partner_tasks), "
                    "(SELECT count(*) FROM partner_permissions WHERE revoked_at IS NULL)"
                )
            )
        ).one()
    assert tuple(state) == ("ACTIVE", "OPEN", 1)
