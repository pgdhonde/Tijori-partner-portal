"""T-046: family visibility scope matrix and uniform 404s (REQ-AUTHZ-002, REQ-AUTHZ-004)."""

from __future__ import annotations

import uuid
from typing import Any

import pytest

from app.authz.context import AuthContext
from app.authz.pdp import Principal
from app.authz.visibility import get_visible_link, visible_link_ids
from app.bootstrap import Services
from app.core.errors import DomainError, ErrorCode
from app.core.ids import decode_id
from tests.support.factories import (
    SeedUser,
    create_branch,
    create_link,
    create_org,
    create_team,
    create_user,
)

pytestmark = pytest.mark.usefixtures("clean_db")


async def principal_for(services: Services, user: SeedUser) -> Principal:
    ctx = AuthContext(
        user_id=user.id,
        org_id=user.org_id,
        session_id=uuid.uuid4(),
        device_id=None,
        user_status="ACTIVE",
        org_status="ACTIVE",
        user_authz_version=1,
        org_authz_version=1,
        mfa_enrolment_only=False,
        step_up_at=None,
        risk_score=0,
    )
    return await services.pdp.principal(ctx)


@pytest.fixture
async def world(services: Services) -> dict[str, Any]:
    org = await create_org(services, name="Org A")
    other_org = await create_org(services, name="Org B")
    b1 = await create_branch(services, org, "Mumbai")
    b2 = await create_branch(services, org, "Pune")
    t1 = await create_team(services, org, "Estates", b2)
    users = {
        "owner": await create_user(
            services, org, email="owner@a.in", roles=(("PARTNER_OWNER", "ORG", None),), totp=False
        ),
        "rm_b1": await create_user(
            services, org, email="rm@a.in", roles=(("RELATIONSHIP_MANAGER", "BRANCH", b1),), totp=False
        ),
        "team_t1": await create_user(
            services, org, email="lead@a.in", roles=(("RELATIONSHIP_MANAGER", "TEAM", t1),), totp=False
        ),
        "advisor": await create_user(
            services, org, email="adv@a.in", roles=(("ADVISOR", "ASSIGNED", None),), totp=False
        ),
        "finance": await create_user(
            services, org, email="fin@a.in", roles=(("FINANCE_USER", "NONE", None),), totp=False
        ),
        "outsider": await create_user(
            services, other_org, email="b@b.in", roles=(("PARTNER_OWNER", "ORG", None),), totp=False
        ),
        # Broad scope from a role WITHOUT family.read plus a narrow scope from a role WITH it:
        # must see only its own assigned family, never the whole organisation.
        "auditor_advisor": await create_user(
            services,
            org,
            email="aa@a.in",
            roles=(("AUDITOR", "ORG", None), ("ADVISOR", "ASSIGNED", None)),
            totp=False,
        ),
    }
    adv = users["advisor"].id
    links = {
        "L1": await create_link(services, org, branch_id=b1, assign_user=adv),
        "L4": await create_link(services, org, branch_id=b2, assign_user=users["auditor_advisor"].id),
        "L2": await create_link(services, org, branch_id=b2, assign_team=t1),
        "L3": await create_link(services, org, branch_id=b1),
        "pending": await create_link(
            services, org, branch_id=b1, status="PENDING_CUSTOMER_ACCEPTANCE", assign_user=adv
        ),
        "ended": await create_link(services, org, branch_id=b1, status="ENDED", assign_user=adv),
        "foreign": await create_link(services, other_org),
    }
    return {"users": users, "links": links}


EXPECTED = {
    "owner": {"L1", "L2", "L3", "L4"},
    "rm_b1": {"L1", "L3"},
    "team_t1": {"L2"},
    "advisor": {"L1"},
    "finance": set(),
    "outsider": {"foreign"},
    "auditor_advisor": {"L4"},
}


@pytest.mark.parametrize("who", list(EXPECTED))
async def test_scope_matrix(services: Services, world: dict[str, Any], who: str) -> None:
    user = world["users"][who]
    principal = await principal_for(services, user)
    async with services.db.transaction(principal.ctx.rls) as s:
        visible = set((await s.execute(visible_link_ids(principal))).scalars())
    names = {name for name, link_id in world["links"].items() if link_id in visible}
    assert names == EXPECTED[who]


async def test_foreign_and_hidden_links_are_indistinguishable_from_unknown(
    services: Services, world: dict[str, Any]
) -> None:
    advisor = await principal_for(services, world["users"]["advisor"])
    candidates = {
        "random": uuid.uuid4(),
        "other org": world["links"]["foreign"],
        "same org, not assigned": world["links"]["L3"],
        "pending": world["links"]["pending"],
        "malformed": decode_id("lnk", "lnk_not-a-real-id"),
        "wrong prefix": decode_id("lnk", "fam_01J9Z3ABCDEFGHJKMNPQRSTVWX"),
    }
    async with services.db.transaction(advisor.ctx.rls) as s:
        for label, link_id in candidates.items():
            with pytest.raises(DomainError) as caught:
                await get_visible_link(s, advisor, link_id)
            assert caught.value.code is ErrorCode.RESOURCE_NOT_FOUND, label
        assert (await get_visible_link(s, advisor, world["links"]["L1"])).id == world["links"]["L1"]


async def test_rls_blocks_foreign_link_even_without_visibility_filter(
    services: Services, world: dict[str, Any]
) -> None:
    """Defence in depth: a raw query that forgets the scope filter still cannot cross tenants."""
    from sqlalchemy import select  # noqa: PLC0415

    from app.modules.families.models import FamilyLink  # noqa: PLC0415

    owner = await principal_for(services, world["users"]["owner"])
    async with services.db.transaction(owner.ctx.rls) as s:
        row = (
            await s.execute(select(FamilyLink).where(FamilyLink.id == world["links"]["foreign"]))
        ).scalar_one_or_none()
    assert row is None
