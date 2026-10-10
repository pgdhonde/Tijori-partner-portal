"""The load-test seed (T-133) works end to end on a small dataset, and its sessions refresh."""

from __future__ import annotations

import importlib.util
import pathlib
from typing import Any

import pytest

from app.bootstrap import Services

pytestmark = pytest.mark.usefixtures("clean_db")
SEED = pathlib.Path(__file__).resolve().parents[3] / "tests" / "load" / "data-seed" / "seed.py"


def load_seed() -> Any:
    spec = importlib.util.spec_from_file_location("load_seed", SEED)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


async def test_seed_creates_signed_in_advisors(client: Any, services: Services) -> None:
    users = await load_seed().seed(services, orgs=2, advisors=2, families=4)
    assert len(users) == 4
    assert all(len(u["family_ids"]) == 2 for u in users)
    u = users[0]
    r = await client.post(
        "/api/v1/partner/auth/refresh",
        # As k6 sends it: the cookies in a header.
        headers={
            "X-CSRF-Token": u["csrf_token"],
            "Cookie": f"tj_rt={u['refresh_token']}; tj_csrf={u['csrf_token']}",
        },
    )
    assert r.status_code == 200, r.text
    h = {"Authorization": f"Bearer {r.json()['access_token']}"}
    families = (await client.get("/api/v1/partner/families", headers=h)).json()["data"]
    assert {f["id"] for f in families} == set(u["family_ids"])
