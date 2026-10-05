"""Team members, invitations and role assignment (T-060; REQ-RBAC-004/005/007/008, REQ-TIER-002).

Rules for granting roles (checked server-side, never trusted from the client):

1. **No escalation.** Every capability of the role being granted must already be held by the
   assigner (REQ-RBAC-005), and only an Owner may grant the Owner role.
2. **Within the assigner's scope.** An assigner whose ``role.assign`` comes from an ORG-scoped
   role may grant any scope; a BRANCH-scoped assigner only that branch, its teams, or
   ASSIGNED/NONE scopes.
3. **Owner and Admin are organisation-wide.** They can only be granted with ORG scope.
4. **At least one active Owner remains** after any role change or disable (409 otherwise).

Every change bumps the user's ``authz_version``, so the next request is evaluated against the
new roles even if a capability set is cached (REQ-RBAC-008).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit.writer import ActorType, AuditEntry, AuditWriter, RequestMeta, Result
from app.authz.capabilities import Capability
from app.authz.pdp import PolicyDecisionPoint, Principal
from app.authz.roles import BuiltinRole
from app.core import events
from app.core.clock import utcnow
from app.core.errors import DomainError, ErrorCode, FieldError
from app.core.ids import Prefix, decode_id
from app.modules.identity.models import EmailTokenPurpose
from app.modules.identity.service import IdentityService
from app.modules.organisations.models import Branch, Team
from app.modules.team.models import PartnerUser, Role, RoleCapability, ScopeType, UserRole, UserStatus
from app.modules.team.schemas import RoleAssignmentIn
from app.modules.tiers import service as tiers

INVITATION_TTL = timedelta(days=7)
ORG_WIDE_ROLES = frozenset({BuiltinRole.PARTNER_OWNER, BuiltinRole.PARTNER_ADMIN})
COUNTED_STATUSES = (UserStatus.INVITED, UserStatus.ACTIVE, UserStatus.LOCKED, UserStatus.DISABLED)


@dataclass(frozen=True)
class RoleDef:
    id: uuid.UUID
    code: str
    name: str
    default_scope_type: str
    capabilities: frozenset[str]


@dataclass(frozen=True)
class Assignment:
    role: RoleDef
    scope_type: str
    scope_id: uuid.UUID | None


async def role_catalogue(s: AsyncSession) -> dict[str, RoleDef]:
    rows = (
        await s.execute(
            select(
                Role.id,
                Role.code,
                Role.name,
                Role.default_scope_type,
                func.array_agg(RoleCapability.capability_code),
            )
            .join(RoleCapability, RoleCapability.role_id == Role.id, isouter=True)
            .group_by(Role.id)
            .order_by(Role.code)
        )
    ).all()
    return {
        code: RoleDef(rid, code, name, scope, frozenset(c for c in caps if c))
        for rid, code, name, scope, caps in rows
    }


async def team_branches(s: AsyncSession) -> dict[uuid.UUID, uuid.UUID | None]:
    return dict((await s.execute(select(Team.id, Team.branch_id))).tuples().all())


def can_assign(  # noqa: PLR0911 - one return per rule, like the PDP decision table
    principal: Principal,
    role: RoleDef,
    scope_type: str,
    scope_id: uuid.UUID | None,
    team_branch: dict[uuid.UUID, uuid.UUID | None],
) -> bool:
    held = {c.value for c in principal.capabilities}
    if not role.capabilities <= held:
        return False
    if role.code == BuiltinRole.PARTNER_OWNER and BuiltinRole.PARTNER_OWNER not in principal.role_codes:
        return False
    assigner = [g for g in principal.roles if Capability.ROLE_ASSIGN.value in g.capabilities]
    if any(g.scope_type == ScopeType.ORG for g in assigner):
        return True
    branches = {g.scope_id for g in assigner if g.scope_type == ScopeType.BRANCH and g.scope_id}
    if scope_type == ScopeType.BRANCH:
        return scope_id in branches
    if scope_type == ScopeType.TEAM:
        return scope_id is not None and team_branch.get(scope_id) in branches
    if scope_type in (ScopeType.ASSIGNED, ScopeType.NONE):
        return bool(branches)
    return False


async def resolve_assignments(
    s: AsyncSession, principal: Principal, requested: list[RoleAssignmentIn]
) -> list[Assignment]:
    catalogue = await role_catalogue(s)
    team_branch = await team_branches(s)
    live_branches = set((await s.execute(select(Branch.id).where(Branch.archived_at.is_(None)))).scalars())
    live_teams = set((await s.execute(select(Team.id).where(Team.archived_at.is_(None)))).scalars())
    out: list[Assignment] = []
    seen: set[tuple[str, str, uuid.UUID | None]] = set()
    for i, item in enumerate(requested):
        role = catalogue.get(item.role_code)
        if role is None:
            raise DomainError(
                ErrorCode.VALIDATION_FAILED, [FieldError(f"roles.{i}.role_code", "unknown", "Unknown role.")]
            )
        scope_id: uuid.UUID | None = None
        if item.scope_type in (ScopeType.BRANCH, ScopeType.TEAM):
            prefix, live = (
                (Prefix.BRANCH, live_branches)
                if item.scope_type == ScopeType.BRANCH
                else (Prefix.TEAM, live_teams)
            )
            scope_id = decode_id(prefix, item.scope_id or "")
            if scope_id is None or scope_id not in live:
                raise DomainError(
                    ErrorCode.VALIDATION_FAILED,
                    [FieldError(f"roles.{i}.scope_id", "unknown", "Choose an existing branch or team.")],
                )
        elif item.scope_id is not None:
            raise DomainError(
                ErrorCode.VALIDATION_FAILED,
                [
                    FieldError(
                        f"roles.{i}.scope_id", "not_allowed", "This scope does not take a branch or team."
                    )
                ],
            )
        if role.code in ORG_WIDE_ROLES and item.scope_type != ScopeType.ORG:
            raise DomainError(
                ErrorCode.VALIDATION_FAILED,
                [
                    FieldError(
                        f"roles.{i}.scope_type", "org_only", "This role applies to the whole organisation."
                    )
                ],
            )
        if not can_assign(principal, role, item.scope_type, scope_id, team_branch):
            raise DomainError(ErrorCode.AUTHZ_FORBIDDEN)  # escalation attempt (REQ-RBAC-005)
        key = (role.code, item.scope_type, scope_id)
        if key not in seen:
            seen.add(key)
            out.append(Assignment(role, item.scope_type, scope_id))
    return out


async def active_owner_count(s: AsyncSession) -> int:
    return int(
        (
            await s.execute(
                text("""
                    SELECT count(DISTINCT u.id) FROM partner_users u
                    JOIN partner_user_roles ur ON ur.user_id = u.id AND ur.revoked_at IS NULL
                    JOIN partner_roles r ON r.id = ur.role_id AND r.code = 'PARTNER_OWNER'
                    WHERE u.status = 'ACTIVE'
                """)
            )
        ).scalar_one()
    )


async def _require_owner_left(s: AsyncSession) -> None:
    await s.flush()
    if await active_owner_count(s) < 1:
        raise DomainError(ErrorCode.CONFLICT_STATE)  # the last Owner cannot be removed (REQ-RBAC-007)


def _entry(
    principal: Principal, event: str, action: str, user_id: uuid.UUID, **details: object
) -> AuditEntry:
    ctx = principal.ctx
    return AuditEntry(
        event,
        action,
        Result.ALLOWED,
        ActorType.PARTNER_USER,
        actor_id=ctx.user_id,
        org_id=ctx.org_id,
        actor_roles=principal.role_codes,
        object_type="user",
        object_id=user_id,
        session_id=ctx.session_id,
        details=dict(details),
    )


class TeamService:
    def __init__(self, *, audit: AuditWriter, identity: IdentityService, pdp: PolicyDecisionPoint) -> None:
        self.audit = audit
        self.identity = identity
        self.pdp = pdp

    async def invite(
        self,
        s: AsyncSession,
        principal: Principal,
        *,
        email: str,
        full_name: str,
        roles: list[RoleAssignmentIn],
        meta: RequestMeta,
    ) -> tuple[PartnerUser, str]:
        """Create (or re-invite) an INVITED user. Returns the user and the invitation token."""
        ctx = principal.ctx
        existing = (
            await s.execute(text("SELECT org_id, user_status FROM auth_find_login(:e)"), {"e": email})
        ).first()
        if existing is not None:
            org_id, status = existing
            if org_id != ctx.org_id or status != UserStatus.INVITED:
                raise DomainError(
                    ErrorCode.DUPLICATE_RESOURCE,
                    [FieldError("email", "taken", "This person already has a Tijori partner account.")],
                )
            user = (
                await s.execute(select(PartnerUser).where(PartnerUser.email == email).with_for_update())
            ).scalar_one()
            token = await self.identity.issue_email_token(
                s, user, EmailTokenPurpose.INVITATION, INVITATION_TTL
            )
            await self.audit.record(s, _entry(principal, "user.invitation_resent", "invite", user.id), meta)
            return user, token
        if roles:
            # Granting roles at invitation time is role assignment: same capability and step-up.
            error = self.pdp.check(principal, Capability.ROLE_ASSIGN)
            if error is not None:
                raise DomainError(error)
        assignments = await resolve_assignments(s, principal, roles)
        counted = (
            await s.execute(
                select(func.count()).select_from(PartnerUser).where(PartnerUser.status.in_(COUNTED_STATUSES))
            )
        ).scalar_one()
        await tiers.require(s, ctx.org_id, "max_team_users", counted + 1)
        user = PartnerUser(org_id=ctx.org_id, email=email, full_name=full_name, status=UserStatus.INVITED)
        s.add(user)
        await s.flush()
        now = utcnow()
        for a in assignments:
            s.add(
                UserRole(
                    org_id=ctx.org_id,
                    user_id=user.id,
                    role_id=a.role.id,
                    scope_type=a.scope_type,
                    scope_id=a.scope_id,
                    granted_by=ctx.user_id,
                    granted_at=now,
                )
            )
        token = await self.identity.issue_email_token(s, user, EmailTokenPurpose.INVITATION, INVITATION_TTL)
        await self.audit.record(
            s,
            _entry(principal, "user.invited", "invite", user.id, roles=[a.role.code for a in assignments]),
            meta,
        )
        await events.emit(
            s,
            "partner.user.invited",
            aggregate_type="user",
            aggregate_id=user.id,
            org_id=ctx.org_id,
            data={"user_id": str(user.id), "invited_by": str(ctx.user_id)},
        )
        return user, token

    async def set_roles(
        self,
        s: AsyncSession,
        principal: Principal,
        user_id: uuid.UUID,
        roles: list[RoleAssignmentIn],
        meta: RequestMeta,
    ) -> None:
        ctx = principal.ctx
        user = (
            await s.execute(select(PartnerUser).where(PartnerUser.id == user_id).with_for_update())
        ).scalar_one_or_none()
        if user is None:
            raise DomainError(ErrorCode.RESOURCE_NOT_FOUND)
        if user.status == UserStatus.OFFBOARDED:
            raise DomainError(ErrorCode.CONFLICT_STATE)
        wanted = await resolve_assignments(s, principal, roles)
        current = (
            await s.execute(
                select(UserRole, Role.code)
                .join(Role, Role.id == UserRole.role_id)
                .where(UserRole.user_id == user_id, UserRole.revoked_at.is_(None))
                .with_for_update(of=UserRole)
            )
        ).all()
        catalogue = await role_catalogue(s)
        team_branch = await team_branches(s)
        now = utcnow()
        wanted_keys = {(a.role.id, a.scope_type, a.scope_id) for a in wanted}
        current_keys = set()
        for grant, code in current:
            key = (grant.role_id, grant.scope_type, grant.scope_id)
            current_keys.add(key)
            if key in wanted_keys:
                continue
            # Removing a grant is also limited to what the assigner could have granted.
            if not can_assign(principal, catalogue[code], grant.scope_type, grant.scope_id, team_branch):
                raise DomainError(ErrorCode.AUTHZ_FORBIDDEN)
            grant.revoked_at = now
        for a in wanted:
            if (a.role.id, a.scope_type, a.scope_id) in current_keys:
                continue
            s.add(
                UserRole(
                    org_id=ctx.org_id,
                    user_id=user_id,
                    role_id=a.role.id,
                    scope_type=a.scope_type,
                    scope_id=a.scope_id,
                    granted_by=ctx.user_id,
                    granted_at=now,
                )
            )
        if wanted_keys == current_keys:
            return
        user.authz_version += 1
        await _require_owner_left(s)
        await self.audit.record(
            s,
            _entry(
                principal,
                "user.roles_changed",
                "assign_roles",
                user_id,
                before=sorted({code for _, code in current}),
                after=sorted({a.role.code for a in wanted}),
            ),
            meta,
        )
        await events.emit(
            s,
            "partner.user.roles_changed",
            aggregate_type="user",
            aggregate_id=user_id,
            aggregate_version=user.authz_version,
            org_id=ctx.org_id,
            data={"user_id": str(user_id), "changed_by": str(ctx.user_id)},
        )

    async def set_status(
        self, s: AsyncSession, principal: Principal, user: PartnerUser, status: str, meta: RequestMeta
    ) -> None:
        ctx = principal.ctx
        if user.status == status:
            return
        allowed = {
            UserStatus.DISABLED: (UserStatus.ACTIVE, UserStatus.LOCKED),
            UserStatus.ACTIVE: (UserStatus.DISABLED, UserStatus.LOCKED),
        }
        if user.status not in allowed[status]:
            raise DomainError(ErrorCode.CONFLICT_STATE)
        if user.id == ctx.user_id:
            raise DomainError(ErrorCode.CONFLICT_STATE)  # nobody disables or unlocks themselves
        target_is_owner = (
            await s.execute(
                select(func.count())
                .select_from(UserRole)
                .join(Role, Role.id == UserRole.role_id)
                .where(
                    UserRole.user_id == user.id,
                    UserRole.revoked_at.is_(None),
                    Role.code == BuiltinRole.PARTNER_OWNER,
                )
            )
        ).scalar_one()
        if target_is_owner and BuiltinRole.PARTNER_OWNER not in principal.role_codes:
            raise DomainError(ErrorCode.AUTHZ_FORBIDDEN)
        previous = user.status
        user.status = status
        user.authz_version += 1
        if status == UserStatus.ACTIVE:
            user.failed_login_count, user.locked_until = 0, None
        else:
            await self.identity.revoke_user_sessions(s, user.id, "USER_NOT_ACTIVE")
            await _require_owner_left(s)
        await self.audit.record(
            s,
            _entry(principal, "user.status_changed", "set_status", user.id, before=previous, after=status),
            meta,
        )
        await events.emit(
            s,
            "partner.user.status_changed",
            aggregate_type="user",
            aggregate_id=user.id,
            org_id=ctx.org_id,
            data={
                "user_id": str(user.id),
                "from_status": previous,
                "to_status": status,
                "changed_by": str(ctx.user_id),
            },
        )
