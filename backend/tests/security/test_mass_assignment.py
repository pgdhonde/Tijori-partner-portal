"""Mass assignment (T-131, REQ-SEC-013): no request body accepts fields it does not declare.

Statically, every JSON body model on every surface must forbid extra fields (recursively), so a
client can never smuggle ``org_id``, ``status``, ``role`` or similar into a write. Dynamically, a
sample of writes with injected fields is refused with 422 before anything happens.
"""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.routing import APIRoute
from pydantic import BaseModel

from app.entrypoints import admin_partner_api, customer_partner_api, partner_api
from tests.support.auth import bearer, login
from tests.support.factories import create_org, create_user

SURFACES = {
    "partner": partner_api.ROUTERS,
    "customer": customer_partner_api.ROUTERS,
    "admin": admin_partner_api.ROUTERS,
}


def _models(annotation: Any, seen: set[type]) -> list[type[BaseModel]]:
    """Every BaseModel reachable from a body annotation (fields, lists, unions)."""
    found: list[type[BaseModel]] = []
    stack = [annotation]
    while stack:
        item = stack.pop()
        if isinstance(item, type) and issubclass(item, BaseModel):
            if item in seen:
                continue
            seen.add(item)
            found.append(item)
            stack.extend(f.annotation for f in item.model_fields.values())
        else:
            stack.extend(getattr(item, "__args__", ()) or ())
    return found


def body_models() -> list[tuple[str, str, type[BaseModel]]]:
    out = []
    for surface, routers in SURFACES.items():
        for router in routers:
            for route in router.routes:
                if not isinstance(route, APIRoute) or route.body_field is None:
                    continue
                for model in _models(route.body_field.field_info.annotation, set()):
                    out.append((surface, f"{sorted(route.methods)} {route.path}", model))
    return out


def test_every_request_body_forbids_unknown_fields() -> None:
    models = body_models()
    assert len(models) > 40  # the check must actually see the bodies
    lax = sorted({f"{s} {r}: {m.__name__}" for s, r, m in models if m.model_config.get("extra") != "forbid"})
    assert lax == []


@pytest.mark.usefixtures("clean_db")
@pytest.mark.parametrize(
    ("method", "path", "body", "injected"),
    [
        ("POST", "/api/v1/partner/tasks", {"title": "x", "due_at": "2099-01-01T00:00:00Z"}, {"org_id": "org_x"}),
        ("POST", "/api/v1/partner/tasks", {"title": "x", "due_at": "2099-01-01T00:00:00Z"}, {"status": "COMPLETED"}),
        ("POST", "/api/v1/partner/team/invitations", {"email": "n@f.in", "full_name": "N", "roles": []},
         {"role": "PARTNER_OWNER"}),
        ("PATCH", "/api/v1/partner/organisation", {"website": "https://f.in"}, {"status": "ACTIVE"}),
        ("POST", "/api/v1/partner/referrals/links", {"kind": "USER", "label": "x"}, {"org_id": "org_x"}),
        ("POST", "/api/v1/partner/audit/exports", {}, {"requested_by": "pus_x"}),
    ],
)  # fmt: skip
async def test_injected_fields_are_refused(
    client: Any, services: Any, method: str, path: str, body: dict[str, Any], injected: dict[str, Any]
) -> None:
    org = await create_org(services)
    owner = await create_user(services, org, email="o@rao.in", roles=(("PARTNER_OWNER", "ORG", None),))
    h = {**bearer(await login(client, owner)), "If-Match": '"1"', "Idempotency-Key": "mass-0001"}
    r = await client.request(method, path, headers=h, json={**body, **injected})
    assert r.status_code == 422, (path, injected, r.text)
    assert r.json()["code"] == "VALIDATION_FAILED"
