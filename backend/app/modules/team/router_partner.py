"""Team members, invitations, roles (T-060; design §13.3). Mounted at /api/v1/partner."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Header, Request, Response
from fastapi.responses import JSONResponse
from sqlalchemy import func, select

from app.authz.capabilities import Capability
from app.authz.guards import authorize, request_meta, services_of
from app.authz.pdp import Principal
from app.core.errors import DomainError, ErrorCode, FieldError
from app.core.etag import etag, require_if_match
from app.core.idempotency import HEADER as IDEMPOTENCY_HEADER
from app.core.ids import Prefix, decode_id, encode_id
from app.modules.identity.models import FactorType, MfaFactor
from app.modules.keys.models import KeyStatus, UserKey
from app.modules.organisations.models import Branch, Team, TeamMember
from app.modules.team import schemas as sc
from app.modules.team.models import PartnerUser, Role, UserRole
from app.modules.team.offboarding import parse_plan
from app.modules.team.service import TeamService, can_assign, role_catalogue, team_branches
from app.ports.email import EmailMessage

router = APIRouter(prefix="/partner", tags=["team"])
MAX_TEAM_LIST = 1000


def _svc(request: Request) -> tuple[Any, TeamService]:
    svc: Any = services_of(request)
    return svc, svc.team


def _user_id(value: str) -> uuid.UUID:
    decoded = decode_id(Prefix.USER, value)
    if decoded is None:
        raise DomainError(ErrorCode.RESOURCE_NOT_FOUND)
    return decoded


async def _members(s: Any, user_ids: list[uuid.UUID] | None = None) -> list[sc.TeamMemberOut]:
    query = select(PartnerUser).order_by(PartnerUser.full_name).limit(MAX_TEAM_LIST)
    if user_ids is not None:
        query = query.where(PartnerUser.id.in_(user_ids))
    users = (await s.execute(query)).scalars().all()
    ids = [u.id for u in users]
    grants: dict[uuid.UUID, list[sc.RoleAssignmentOut]] = {i: [] for i in ids}
    for user_id, code, name, scope_type, scope_id in (
        await s.execute(
            select(UserRole.user_id, Role.code, Role.name, UserRole.scope_type, UserRole.scope_id)
            .join(Role, Role.id == UserRole.role_id)
            .where(UserRole.user_id.in_(ids), UserRole.revoked_at.is_(None))
            .order_by(Role.code)
        )
    ).all():
        prefix = Prefix.BRANCH if scope_type == "BRANCH" else Prefix.TEAM
        grants[user_id].append(
            sc.RoleAssignmentOut(
                role_code=code,
                role_name=name,
                scope_type=scope_type,
                scope_id=encode_id(prefix, scope_id) if scope_id else None,
            )
        )
    mfa = set(
        (
            await s.execute(
                select(MfaFactor.user_id).where(
                    MfaFactor.user_id.in_(ids),
                    MfaFactor.confirmed.is_(True),
                    MfaFactor.type != FactorType.RECOVERY_CODES,
                )
            )
        ).scalars()
    )
    keys: dict[uuid.UUID, set[str]] = {}
    for user_id, status in (
        await s.execute(
            select(UserKey.user_id, UserKey.status).where(
                UserKey.user_id.in_(ids), UserKey.status != KeyStatus.REVOKED
            )
        )
    ).all():
        keys.setdefault(user_id, set()).add(status)
    teams: dict[uuid.UUID, list[str]] = {}
    for user_id, name in (
        await s.execute(
            select(TeamMember.user_id, Team.name)
            .join(Team, Team.id == TeamMember.team_id)
            .where(TeamMember.user_id.in_(ids), TeamMember.removed_at.is_(None))
        )
    ).all():
        teams.setdefault(user_id, []).append(name)

    def key_status(uid: uuid.UUID) -> Any:
        statuses = keys.get(uid, set())
        if KeyStatus.ACTIVE in statuses:
            return "ACTIVE"
        return "PENDING_ATTESTATION" if statuses else "NONE"

    return [
        sc.TeamMemberOut(
            id=encode_id(Prefix.USER, u.id),
            email=u.email,
            full_name=u.full_name,
            phone=u.phone,
            status=u.status,
            roles=grants[u.id],
            mfa_enrolled=u.id in mfa,
            key_status=key_status(u.id),
            teams=sorted(teams.get(u.id, [])),
            primary_branch_id=encode_id(Prefix.BRANCH, u.primary_branch_id) if u.primary_branch_id else None,
            created_at=u.created_at,
            version=u.version,
        )
        for u in users
    ]


@router.get("/team")
async def list_team(request: Request, principal: Principal = authorize(Capability.USER_READ)) -> sc.TeamList:
    svc, _ = _svc(request)
    async with svc.db.transaction(principal.ctx.rls) as s:
        return sc.TeamList(data=await _members(s))


@router.post("/team/invitations", status_code=201, response_model=sc.TeamMemberOut)
async def invite(
    body: sc.InvitationRequest,
    request: Request,
    idempotency_key: str | None = Header(default=None, alias=IDEMPOTENCY_HEADER),
    principal: Principal = authorize(Capability.USER_INVITE),
) -> Any:
    svc, team = _svc(request)
    ctx = principal.ctx
    raw = await request.body()
    async with svc.db.transaction(ctx.rls) as s:
        replay = await svc.idempotency.begin(
            s,
            org_id=ctx.org_id,
            user_id=ctx.user_id,
            key=idempotency_key,
            route="POST /partner/team/invitations",
            body=raw,
        )
        if replay is not None:
            return JSONResponse(replay.body, status_code=replay.status)
        user, token = await team.invite(
            s,
            principal,
            email=str(body.email),
            full_name=body.full_name,
            roles=body.roles,
            meta=request_meta(request),
        )
        await s.flush()
        out = (await _members(s, [user.id]))[0].model_dump(mode="json")
        await svc.idempotency.complete(
            s, user_id=ctx.user_id, key=idempotency_key or "", status=201, body=out
        )
        inviter = (
            await s.execute(select(PartnerUser.full_name).where(PartnerUser.id == ctx.user_id))
        ).scalar_one()
    await svc.email.send(
        EmailMessage(
            str(body.email),
            "team_invitation",
            {"link": f"{svc.settings.public_base_url}/accept-invitation#token={token}", "inviter": inviter},
        )
    )
    return JSONResponse(out, status_code=201)


@router.patch("/team/{user_id}")
async def update_member(
    user_id: str,
    body: sc.UserPatch,
    *,
    request: Request,
    response: Response,
    if_match: str | None = Header(default=None, alias="If-Match"),
    principal: Principal = authorize(Capability.USER_UPDATE),
) -> sc.TeamMemberOut:
    svc, team = _svc(request)
    uid = _user_id(user_id)
    async with svc.db.transaction(principal.ctx.rls) as s:
        user = (
            await s.execute(select(PartnerUser).where(PartnerUser.id == uid).with_for_update())
        ).scalar_one_or_none()
        if user is None:
            raise DomainError(ErrorCode.RESOURCE_NOT_FOUND)
        require_if_match(if_match, user.version)
        sent = body.model_fields_set
        if "full_name" in sent and body.full_name:
            user.full_name = body.full_name
        if "phone" in sent:
            user.phone = body.phone
        if "primary_branch_id" in sent:
            bid = decode_id(Prefix.BRANCH, body.primary_branch_id) if body.primary_branch_id else None
            if body.primary_branch_id and (
                bid is None
                or not (
                    await s.execute(select(func.count()).select_from(Branch).where(Branch.id == bid))
                ).scalar_one()
            ):
                raise DomainError(
                    ErrorCode.VALIDATION_FAILED,
                    [FieldError("primary_branch_id", "unknown", "Choose an existing branch.")],
                )
            user.primary_branch_id = bid
        if "status" in sent and body.status:
            await team.set_status(s, principal, user, body.status, request_meta(request))
        await s.flush()
        out = (await _members(s, [uid]))[0]
    response.headers["ETag"] = etag(out.version)
    return out


@router.put("/team/{user_id}/roles")
async def put_roles(
    user_id: str,
    body: sc.RolesPut,
    request: Request,
    principal: Principal = authorize(Capability.ROLE_ASSIGN),
) -> sc.TeamMemberOut:
    svc, team = _svc(request)
    uid = _user_id(user_id)
    async with svc.db.transaction(principal.ctx.rls) as s:
        await team.set_roles(s, principal, uid, body.roles, request_meta(request))
        await s.flush()
        return (await _members(s, [uid]))[0]


@router.post("/team/{user_id}/offboard", status_code=202)
async def offboard(
    user_id: str,
    body: sc.OffboardIn,
    request: Request,
    principal: Principal = authorize(Capability.USER_OFFBOARD),
) -> sc.OffboardOut:
    """Offboard a member with a reassignment plan (T-125). BLOCKED changes nothing."""
    svc: Any = services_of(request)
    uid = _user_id(user_id)
    async with svc.db.transaction(principal.ctx.rls) as s:
        user = (
            await s.execute(select(PartnerUser).where(PartnerUser.id == uid).with_for_update())
        ).scalar_one_or_none()
        if user is None:
            raise DomainError(ErrorCode.RESOURCE_NOT_FOUND)
        outcome = await svc.offboarding.offboard(
            s,
            principal,
            user,
            parse_plan(body.reassignments.model_dump()),
            body.reason,
            request_meta(request),
        )
    return sc.OffboardOut(
        offboarding_id=encode_id(Prefix.AUDIT_EVENT, outcome.offboarding_id)
        if outcome.offboarding_id
        else None,
        status=outcome.status,
        unresolved=[sc.Unresolved(**u) for u in outcome.unresolved],
        follow_up=[sc.FollowUp(**f) for f in outcome.families_withdrawn],
    )


@router.get("/roles")
async def list_roles(request: Request, principal: Principal = authorize(Capability.USER_READ)) -> sc.RoleList:
    """Role options, with whether the caller may grant each one (org-wide scope)."""
    svc, _ = _svc(request)
    async with svc.db.transaction(principal.ctx.rls) as s:
        catalogue = await role_catalogue(s)
        branches = await team_branches(s)
    # Capability only, not step-up freshness: the list drives the UI, the PUT re-checks everything.
    may_assign = Capability.ROLE_ASSIGN in principal.capabilities
    return sc.RoleList(
        data=[
            sc.RoleOut(
                code=r.code,
                name=r.name,
                default_scope_type=r.default_scope_type,
                capabilities=sorted(r.capabilities),
                assignable=may_assign and can_assign(principal, r, r.default_scope_type, None, branches),
            )
            for r in catalogue.values()
        ]
    )
