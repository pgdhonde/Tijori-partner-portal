"""Family visibility scopes (T-046, REQ-AUTHZ-004, design §7.4).

A user sees the union, over their role assignments, of:

* ORG       -> every ACTIVE link of the organisation
* BRANCH    -> ACTIVE links whose ``branch_id`` is the assignment's branch
* TEAM      -> ACTIVE links with a current assignment to the assignment's team
* ASSIGNED  -> ACTIVE links with a current assignment to the user personally
* NONE      -> nothing

Links that are pending, paused or ended are never visible. Every family-scoped query must go
through ``visible_link_ids`` (or ``get_visible_link``) so a miss is indistinguishable from a
non-existent ID (REQ-AUTHZ-002). RLS still applies underneath as the second line of defence.
"""

from __future__ import annotations

import uuid

from sqlalchemy import ColumnElement, Select, and_, false, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.authz.capabilities import Capability
from app.authz.pdp import Principal
from app.core.errors import DomainError, ErrorCode
from app.modules.families.models import FamilyAssignment, FamilyLink, LinkStatus
from app.modules.team.models import ScopeType


def _scope_predicate(principal: Principal, capability: Capability) -> ColumnElement[bool]:
    # Only roles that themselves grant the capability contribute their scope. Otherwise a broad
    # scope from one role (e.g. Auditor at ORG) would combine with a capability from another
    # (e.g. Advisor's family.read) and expose every family.
    grants = [g for g in principal.roles if capability.value in g.capabilities]
    if any(g.scope_type == ScopeType.ORG for g in grants):
        return FamilyLink.org_id == principal.ctx.org_id  # already org-filtered; explicit for clarity
    clauses: list[ColumnElement[bool]] = []
    branches = {g.scope_id for g in grants if g.scope_type == ScopeType.BRANCH and g.scope_id}
    if branches:
        clauses.append(FamilyLink.branch_id.in_(branches))
    teams = {g.scope_id for g in grants if g.scope_type == ScopeType.TEAM and g.scope_id}
    if teams:
        clauses.append(
            FamilyLink.id.in_(
                select(FamilyAssignment.family_link_id).where(
                    FamilyAssignment.team_id.in_(teams), FamilyAssignment.ended_at.is_(None)
                )
            )
        )
    if any(g.scope_type == ScopeType.ASSIGNED for g in grants):
        clauses.append(
            FamilyLink.id.in_(
                select(FamilyAssignment.family_link_id).where(
                    FamilyAssignment.user_id == principal.ctx.user_id, FamilyAssignment.ended_at.is_(None)
                )
            )
        )
    return or_(*clauses) if clauses else false()


def visible_links(
    principal: Principal, capability: Capability = Capability.FAMILY_READ
) -> Select[tuple[FamilyLink]]:
    return select(FamilyLink).where(
        and_(
            FamilyLink.org_id == principal.ctx.org_id,
            FamilyLink.status == LinkStatus.ACTIVE,
            _scope_predicate(principal, capability),
        )
    )


def visible_link_ids(
    principal: Principal, capability: Capability = Capability.FAMILY_READ
) -> Select[tuple[uuid.UUID]]:
    return select(FamilyLink.id).where(
        FamilyLink.org_id == principal.ctx.org_id,
        FamilyLink.status == LinkStatus.ACTIVE,
        _scope_predicate(principal, capability),
    )


def scoped_link_ids(
    principal: Principal, capability: Capability = Capability.FAMILY_READ
) -> Select[tuple[uuid.UUID]]:
    """Links in the caller's scope whatever their status: for registers of past activity (grants,
    consent history) that must stay readable after a link ends."""
    return select(FamilyLink.id).where(
        FamilyLink.org_id == principal.ctx.org_id, _scope_predicate(principal, capability)
    )


async def get_visible_link(
    session: AsyncSession,
    principal: Principal,
    link_id: uuid.UUID | None,
    capability: Capability = Capability.FAMILY_READ,
) -> FamilyLink:
    """The link, or 404 for anything not visible, including malformed or foreign IDs."""
    if link_id is None:
        raise DomainError(ErrorCode.RESOURCE_NOT_FOUND)
    link = (
        await session.execute(visible_links(principal, capability).where(FamilyLink.id == link_id))
    ).scalar_one_or_none()
    if link is None:
        raise DomainError(ErrorCode.RESOURCE_NOT_FOUND)
    return link
