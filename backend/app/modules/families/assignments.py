"""Assign a linked family to a branch, team and advisor (T-075, REQ-LINK-005).

* The assigner must see the family through ``family.assign`` (visibility, T-046).
* An assigner whose ``family.assign`` comes only from BRANCH/TEAM-scoped roles may move families
  only within those branches and teams; ORG scope may assign anywhere in the organisation.
* The new advisor must be an active member holding a role that can see families.
* The previous assignment is ended, not deleted, so history is kept. Affected users' authz
  versions are bumped so visibility changes apply on their next request.
"""

from __future__ import annotations

import uuid

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit.writer import ActorType, AuditEntry, AuditWriter, RequestMeta, Result
from app.authz.capabilities import Capability
from app.authz.pdp import Principal
from app.core import events
from app.core.clock import utcnow
from app.core.errors import DomainError, ErrorCode, FieldError
from app.modules.families.models import FamilyAssignment, FamilyLink
from app.modules.organisations.models import Branch, Team
from app.modules.team.models import PartnerUser, Role, RoleCapability, ScopeType, UserRole, UserStatus


def _bad(field: str, message: str) -> DomainError:
    return DomainError(ErrorCode.VALIDATION_FAILED, [FieldError(field, "invalid", message)])


def _assigner_bounds(principal: Principal) -> tuple[bool, set[uuid.UUID], set[uuid.UUID]]:
    grants = [g for g in principal.roles if Capability.FAMILY_ASSIGN.value in g.capabilities]
    org_wide = any(g.scope_type == ScopeType.ORG for g in grants)
    branches = {g.scope_id for g in grants if g.scope_type == ScopeType.BRANCH and g.scope_id}
    teams = {g.scope_id for g in grants if g.scope_type == ScopeType.TEAM and g.scope_id}
    return org_wide, branches, teams


async def _can_see_families(s: AsyncSession, user_id: uuid.UUID) -> bool:
    row = (
        await s.execute(
            select(UserRole.id)
            .join(Role, Role.id == UserRole.role_id)
            .join(RoleCapability, RoleCapability.role_id == Role.id)
            .where(
                UserRole.user_id == user_id,
                UserRole.revoked_at.is_(None),
                UserRole.scope_type != ScopeType.NONE,
                RoleCapability.capability_code == Capability.FAMILY_READ.value,
            )
            .limit(1)
        )
    ).first()
    return row is not None


async def _bump(s: AsyncSession, user_ids: set[uuid.UUID]) -> None:
    if user_ids:
        await s.execute(
            update(PartnerUser)
            .where(PartnerUser.id.in_(user_ids))
            .values(authz_version=PartnerUser.authz_version + 1)
        )


async def assign(  # noqa: PLR0912 - one branch per assignment rule
    s: AsyncSession,
    audit: AuditWriter,
    principal: Principal,
    link: FamilyLink,
    *,
    sent: set[str],
    branch_id: uuid.UUID | None,
    team_id: uuid.UUID | None,
    advisor_id: uuid.UUID | None,
    meta: RequestMeta,
) -> None:
    ctx = principal.ctx
    org_wide, my_branches, my_teams = _assigner_bounds(principal)
    team_branch: uuid.UUID | None = None
    if "branch_id" in sent and branch_id is not None:
        if not (
            await s.execute(select(Branch.id).where(Branch.id == branch_id, Branch.archived_at.is_(None)))
        ).first():
            raise _bad("branch_id", "Choose an existing branch.")
        if not org_wide and branch_id not in my_branches:
            raise DomainError(ErrorCode.AUTHZ_FORBIDDEN)
    if "team_id" in sent and team_id is not None:
        team = (
            await s.execute(select(Team).where(Team.id == team_id, Team.archived_at.is_(None)))
        ).scalar_one_or_none()
        if team is None:
            raise _bad("team_id", "Choose an existing team.")
        team_branch = team.branch_id
        if not org_wide and team_id not in my_teams and team_branch not in my_branches:
            raise DomainError(ErrorCode.AUTHZ_FORBIDDEN)
    if "advisor_id" in sent and advisor_id is not None:
        active = (
            await s.execute(
                select(PartnerUser.id).where(
                    PartnerUser.id == advisor_id, PartnerUser.status == UserStatus.ACTIVE
                )
            )
        ).first()
        if not active or not await _can_see_families(s, advisor_id):
            raise _bad("advisor_id", "Choose an active team member whose role can work with families.")

    now = utcnow()
    current = list(
        (
            await s.execute(
                select(FamilyAssignment)
                .where(FamilyAssignment.family_link_id == link.id, FamilyAssignment.ended_at.is_(None))
                .with_for_update()
            )
        ).scalars()
    )
    affected: set[uuid.UUID] = set()
    if "branch_id" in sent:
        link.branch_id = branch_id
    for kind, value in (("team_id", team_id), ("advisor_id", advisor_id)):
        if kind not in sent:
            continue
        column = "team_id" if kind == "team_id" else "user_id"
        for row in current:
            if getattr(row, column) is not None and getattr(row, column) != value:
                row.ended_at = now
                if row.user_id:
                    affected.add(row.user_id)
        if value is not None and not any(getattr(r, column) == value and r.ended_at is None for r in current):
            s.add(
                FamilyAssignment(
                    org_id=ctx.org_id,
                    family_link_id=link.id,
                    user_id=value if column == "user_id" else None,
                    team_id=value if column == "team_id" else None,
                    role="PRIMARY_ADVISOR",
                    started_at=now,
                    assigned_by=ctx.user_id,
                )
            )
            if column == "user_id":
                affected.add(value)
    await s.flush()
    await _bump(s, affected)
    await audit.record(
        s,
        AuditEntry(
            "family.assigned",
            "assign",
            Result.ALLOWED,
            ActorType.PARTNER_USER,
            actor_id=ctx.user_id,
            org_id=ctx.org_id,
            actor_roles=principal.role_codes,
            family_id=link.family_id,
            object_type="family_link",
            object_id=link.id,
            session_id=ctx.session_id,
            details={"fields": sorted(sent)},
        ),
        meta,
    )
    await events.emit(
        s,
        "partner.link.assigned",
        aggregate_type="family_link",
        aggregate_id=link.id,
        org_id=ctx.org_id,
        family_id=link.family_id,
        data={
            "link_id": str(link.id),
            "assigned_by": str(ctx.user_id),
            "user_id": str(advisor_id) if advisor_id else None,
            "team_id": str(team_id) if team_id else None,
            "branch_id": str(link.branch_id) if link.branch_id else None,
        },
    )
