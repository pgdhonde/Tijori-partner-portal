"""The dev stack's demo family seeding works and is idempotent (scripts/dev_families.py)."""

from __future__ import annotations

from typing import Any

import pytest

from app.bootstrap import Services
from scripts.dev_families import seed_families
from tests.support.auth import bearer, login
from tests.support.factories import create_org, create_user

pytestmark = pytest.mark.usefixtures("clean_db")


async def test_demo_families_appear_for_the_demo_owner(client: Any, services: Services) -> None:
    org = await create_org(services)
    owner = await create_user(
        services, org, email="owner@demo.tijori.ai", roles=(("PARTNER_OWNER", "ORG", None),)
    )
    await seed_families(services, "owner@demo.tijori.ai")
    await seed_families(services, "owner@demo.tijori.ai")  # second start: nothing duplicated
    h = bearer(await login(client, owner))
    rows = (await client.get("/api/v1/partner/families", headers=h, params={"sort": "display_name"})).json()[
        "data"
    ]
    assert [r["display_name"] for r in rows] == ["Iyer Family", "Kapoor Family", "Mehta Family"]
    checklist = (await client.get(f"/api/v1/partner/families/{rows[0]['id']}/checklist", headers=h)).json()
    assert len(checklist["items"]) == 10
    readiness = (await client.get(f"/api/v1/partner/readiness/{rows[0]['id']}", headers=h)).json()
    assert readiness["status"] == "AVAILABLE"
