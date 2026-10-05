"""Organisation profile, branches, teams and payout bank account (T-058, T-059; design §13.3).

Mounted at /api/v1/partner. Versioned resources return an ETag and require If-Match to change.
Branch and team lists only need ``org.read``: everyone in the organisation needs the names to
read assignments, and they reveal nothing about families.
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Header, Request, Response
from sqlalchemy import func, select

from app.audit.writer import ActorType, AuditEntry, Result
from app.authz.capabilities import Capability
from app.authz.guards import authorize, request_meta, services_of
from app.authz.pdp import Principal
from app.core.clock import utcnow
from app.core.errors import DomainError, ErrorCode, FieldError
from app.core.etag import etag, require_if_match
from app.core.ids import Prefix, decode_id, encode_id
from app.modules.families.models import FamilyLink, LinkStatus
from app.modules.onboarding import profile
from app.modules.onboarding.schemas import SECTION_MODELS
from app.modules.onboarding.service import application_of
from app.modules.organisations import bank
from app.modules.organisations import schemas as sc
from app.modules.organisations import state_machine as sm
from app.modules.organisations.models import Branch, Organisation, OrgStatus, Team, TeamMember
from app.modules.team.models import PartnerUser, UserStatus
from app.modules.tiers import service as tiers

router = APIRouter(prefix="/partner/organisation", tags=["organisation"])
PROFILE_EDITABLE = frozenset(
    {OrgStatus.DRAFT, OrgStatus.ADDITIONAL_INFO_REQUIRED, OrgStatus.APPROVED, OrgStatus.ACTIVE}
)


def _id(prefix: str, value: str | None) -> uuid.UUID:
    decoded = decode_id(prefix, value) if value else None
    if decoded is None:
        raise DomainError(ErrorCode.RESOURCE_NOT_FOUND)
    return decoded


def _audit(
    principal: Principal, event: str, action: str, object_type: str, object_id: uuid.UUID, **details: Any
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
        object_type=object_type,
        object_id=object_id,
        session_id=ctx.session_id,
        details=details,
    )


# ================================================================ profile


async def _org_out(svc: Any, s: Any, org: Organisation) -> sc.OrganisationOut:
    tier = await tiers.tier_of(s, org.id)
    app = await application_of(s, org.id)
    return sc.OrganisationOut(
        id=encode_id(Prefix.ORGANISATION, org.id),
        legal_name=org.legal_name,
        display_name=org.display_name,
        partner_type=org.partner_type,
        status=org.status,
        tier=sc.TierOut(
            id=encode_id(Prefix.TIER, tier.id),
            code=tier.code,
            name=tier.name,
            version=tier.version,
            entitlements=tier.entitlements,
        ),
        profile=profile.section_values(org, app, svc.onboarding.crypto),
        version=org.version,
    )


@router.get("")
async def get_organisation(
    request: Request, response: Response, principal: Principal = authorize(Capability.ORG_READ)
) -> sc.OrganisationOut:
    svc: Any = services_of(request)
    async with svc.db.transaction(principal.ctx.rls) as s:
        org = (
            await s.execute(select(Organisation).where(Organisation.id == principal.ctx.org_id))
        ).scalar_one()
        out = await _org_out(svc, s, org)
    response.headers["ETag"] = etag(out.version)
    return out


@router.patch("")
async def patch_organisation(
    body: sc.OrganisationPatch,
    request: Request,
    response: Response,
    if_match: str | None = Header(default=None, alias="If-Match"),
    principal: Principal = authorize(Capability.ORG_UPDATE),
) -> sc.OrganisationOut:
    svc: Any = services_of(request)
    meta = request_meta(request)
    async with svc.db.transaction(principal.ctx.rls) as s:
        org = await sm.lock_org(s, principal.ctx.org_id)
        require_if_match(if_match, org.version)
        if org.status not in PROFILE_EDITABLE:
            raise DomainError(ErrorCode.CONFLICT_STATE)
        for section, fields in profile.SECTION_FIELDS.items():
            sent = body.model_fields_set & set(fields)
            if not sent:
                continue
            model_cls = SECTION_MODELS[section]
            data = model_cls.model_validate(body.model_dump(include=sent))
            await svc.onboarding.write_profile(s, principal, org, section=section, data=data, meta=meta)
        await s.flush()
        await s.refresh(org)
        out = await _org_out(svc, s, org)
    response.headers["ETag"] = etag(out.version)
    return out


# ================================================================ bank account (T-058)


def _bank_out(row: bank.MaskedBankAccount) -> sc.BankAccountOut:
    return sc.BankAccountOut(
        id=encode_id(Prefix.BANK_ACCOUNT, row.id),
        account_holder=row.account_holder,
        ifsc=row.ifsc,
        account_number_masked=f"XXXXXX{row.last4}",
        status=row.status,
        created_at=row.created_at,
    )


@router.get("/bank-account")
async def get_bank_account(
    request: Request, principal: Principal = authorize(Capability.PAYOUT_READ)
) -> sc.BankAccountOut:
    svc: Any = services_of(request)
    async with svc.db.transaction(principal.ctx.rls) as s:
        row = await bank.current(s, principal.ctx.org_id)
    if row is None:
        raise DomainError(ErrorCode.RESOURCE_NOT_FOUND)
    return _bank_out(row)


@router.put("/bank-account")
async def put_bank_account(
    body: sc.BankAccountPut, request: Request, principal: Principal = authorize(Capability.ORG_BANK_MANAGE)
) -> sc.BankAccountOut:
    svc: Any = services_of(request)
    async with svc.db.transaction(principal.ctx.rls) as s:
        row, owners = await bank.replace(
            s,
            principal=principal,
            account_holder=body.account_holder,
            account_number=body.account_number,
            ifsc=body.ifsc,
            crypto=svc.onboarding.crypto,
            audit=svc.audit,
            meta=request_meta(request),
        )
    await bank.notify_owners(svc.email, owners, row.last4)
    return _bank_out(row)


# ================================================================ branches


def _branch_out(row: Branch) -> sc.BranchOut:
    return sc.BranchOut(
        id=encode_id(Prefix.BRANCH, row.id),
        name=row.name,
        city=row.city,
        address=row.address,
        archived=row.archived_at is not None,
        version=row.version,
    )


@router.get("/branches")
async def list_branches(
    request: Request, principal: Principal = authorize(Capability.ORG_READ)
) -> sc.ListOf[sc.BranchOut]:
    svc: Any = services_of(request)
    async with svc.db.transaction(principal.ctx.rls) as s:
        rows = (await s.execute(select(Branch).order_by(Branch.name))).scalars().all()
    return sc.ListOf[sc.BranchOut](data=[_branch_out(r) for r in rows])


@router.post("/branches", status_code=201)
async def create_branch(
    body: sc.BranchCreate,
    request: Request,
    response: Response,
    principal: Principal = authorize(Capability.BRANCH_MANAGE),
) -> sc.BranchOut:
    svc: Any = services_of(request)
    ctx = principal.ctx
    async with svc.db.transaction(ctx.rls) as s:
        await sm.lock_org(s, ctx.org_id)  # serialises the tier-limit check
        if (await s.execute(select(Branch.id).where(Branch.name == body.name))).first():
            raise DomainError(
                ErrorCode.DUPLICATE_RESOURCE,
                [FieldError("name", "duplicate", "A branch with this name exists.")],
            )
        live = (
            await s.execute(select(func.count()).select_from(Branch).where(Branch.archived_at.is_(None)))
        ).scalar_one()
        await tiers.require(s, ctx.org_id, "max_branches", live + 1)
        row = Branch(
            org_id=ctx.org_id,
            name=body.name,
            city=body.city,
            address=body.address.model_dump(mode="json") if body.address else None,
        )
        s.add(row)
        await s.flush()
        await svc.audit.record(
            s, _audit(principal, "org.branch_created", "create", "branch", row.id), request_meta(request)
        )
        out = _branch_out(row)
    response.headers["ETag"] = etag(out.version)
    return out


@router.patch("/branches/{branch_id}")
async def patch_branch(
    branch_id: str,
    body: sc.BranchPatch,
    *,
    request: Request,
    response: Response,
    if_match: str | None = Header(default=None, alias="If-Match"),
    principal: Principal = authorize(Capability.BRANCH_MANAGE),
) -> sc.BranchOut:
    svc: Any = services_of(request)
    bid = _id(Prefix.BRANCH, branch_id)
    async with svc.db.transaction(principal.ctx.rls) as s:
        row = (await s.execute(select(Branch).where(Branch.id == bid).with_for_update())).scalar_one_or_none()
        if row is None:
            raise DomainError(ErrorCode.RESOURCE_NOT_FOUND)
        require_if_match(if_match, row.version)
        sent = body.model_fields_set
        if "name" in sent and body.name:
            clash = (
                await s.execute(select(Branch.id).where(Branch.name == body.name, Branch.id != bid))
            ).first()
            if clash:
                raise DomainError(
                    ErrorCode.DUPLICATE_RESOURCE,
                    [FieldError("name", "duplicate", "A branch with this name exists.")],
                )
            row.name = body.name
        if "city" in sent:
            row.city = body.city
        if "address" in sent:
            row.address = body.address.model_dump(mode="json") if body.address else None
        if "archived" in sent:
            if body.archived and row.archived_at is None:
                assigned = (
                    await s.execute(
                        select(func.count())
                        .select_from(FamilyLink)
                        .where(FamilyLink.branch_id == bid, FamilyLink.status != LinkStatus.ENDED)
                    )
                ).scalar_one()
                if assigned:
                    raise DomainError(ErrorCode.CONFLICT_STATE)  # move the families first (REQ-ORG-007)
                row.archived_at = utcnow()
            elif body.archived is False:
                row.archived_at = None
        await s.flush()
        await svc.audit.record(
            s,
            _audit(principal, "org.branch_updated", "update", "branch", row.id, fields=sorted(sent)),
            request_meta(request),
        )
        out = _branch_out(row)
    response.headers["ETag"] = etag(out.version)
    return out


# ================================================================ teams


async def _team_out(s: Any, row: Team) -> sc.TeamOut:
    members = (
        await s.execute(
            select(func.count())
            .select_from(TeamMember)
            .where(TeamMember.team_id == row.id, TeamMember.removed_at.is_(None))
        )
    ).scalar_one()
    return sc.TeamOut(
        id=encode_id(Prefix.TEAM, row.id),
        name=row.name,
        branch_id=encode_id(Prefix.BRANCH, row.branch_id) if row.branch_id else None,
        archived=row.archived_at is not None,
        member_count=members,
        version=row.version,
    )


async def _live_branch(s: Any, value: str | None) -> uuid.UUID | None:
    if value is None:
        return None
    bid = decode_id(Prefix.BRANCH, value)
    ok = (
        bid
        and (await s.execute(select(Branch.id).where(Branch.id == bid, Branch.archived_at.is_(None)))).first()
    )
    if not ok:
        raise DomainError(
            ErrorCode.VALIDATION_FAILED, [FieldError("branch_id", "unknown", "Choose an existing branch.")]
        )
    return bid


@router.get("/teams")
async def list_teams(
    request: Request, principal: Principal = authorize(Capability.ORG_READ)
) -> sc.ListOf[sc.TeamOut]:
    svc: Any = services_of(request)
    async with svc.db.transaction(principal.ctx.rls) as s:
        rows = (await s.execute(select(Team).order_by(Team.name))).scalars().all()
        data = [await _team_out(s, r) for r in rows]
    return sc.ListOf[sc.TeamOut](data=data)


@router.post("/teams", status_code=201)
async def create_team(
    body: sc.TeamCreate,
    request: Request,
    response: Response,
    principal: Principal = authorize(Capability.TEAM_MANAGE),
) -> sc.TeamOut:
    svc: Any = services_of(request)
    ctx = principal.ctx
    async with svc.db.transaction(ctx.rls) as s:
        branch_id = await _live_branch(s, body.branch_id)
        if (await s.execute(select(Team.id).where(Team.name == body.name))).first():
            raise DomainError(
                ErrorCode.DUPLICATE_RESOURCE,
                [FieldError("name", "duplicate", "A team with this name exists.")],
            )
        row = Team(org_id=ctx.org_id, name=body.name, branch_id=branch_id)
        s.add(row)
        await s.flush()
        await svc.audit.record(
            s, _audit(principal, "org.team_created", "create", "team", row.id), request_meta(request)
        )
        out = await _team_out(s, row)
    response.headers["ETag"] = etag(out.version)
    return out


@router.patch("/teams/{team_id}")
async def patch_team(
    team_id: str,
    body: sc.TeamPatch,
    *,
    request: Request,
    response: Response,
    if_match: str | None = Header(default=None, alias="If-Match"),
    principal: Principal = authorize(Capability.TEAM_MANAGE),
) -> sc.TeamOut:
    svc: Any = services_of(request)
    tid = _id(Prefix.TEAM, team_id)
    async with svc.db.transaction(principal.ctx.rls) as s:
        row = (await s.execute(select(Team).where(Team.id == tid).with_for_update())).scalar_one_or_none()
        if row is None:
            raise DomainError(ErrorCode.RESOURCE_NOT_FOUND)
        require_if_match(if_match, row.version)
        sent = body.model_fields_set
        if "name" in sent and body.name:
            clash = (await s.execute(select(Team.id).where(Team.name == body.name, Team.id != tid))).first()
            if clash:
                raise DomainError(
                    ErrorCode.DUPLICATE_RESOURCE,
                    [FieldError("name", "duplicate", "A team with this name exists.")],
                )
            row.name = body.name
        if "branch_id" in sent:
            row.branch_id = await _live_branch(s, body.branch_id)
        if "archived" in sent:
            row.archived_at = utcnow() if body.archived else None
        await s.flush()
        await svc.audit.record(
            s,
            _audit(principal, "org.team_updated", "update", "team", row.id, fields=sorted(sent)),
            request_meta(request),
        )
        out = await _team_out(s, row)
    response.headers["ETag"] = etag(out.version)
    return out


@router.get("/teams/{team_id}/members")
async def list_team_members(
    team_id: str, request: Request, principal: Principal = authorize(Capability.ORG_READ)
) -> sc.ListOf[sc.TeamMemberOut]:
    svc: Any = services_of(request)
    tid = _id(Prefix.TEAM, team_id)
    async with svc.db.transaction(principal.ctx.rls) as s:
        if not (await s.execute(select(Team.id).where(Team.id == tid))).first():
            raise DomainError(ErrorCode.RESOURCE_NOT_FOUND)
        rows = (
            await s.execute(
                select(TeamMember.user_id, PartnerUser.full_name, TeamMember.added_at)
                .join(PartnerUser, PartnerUser.id == TeamMember.user_id)
                .where(TeamMember.team_id == tid, TeamMember.removed_at.is_(None))
                .order_by(PartnerUser.full_name)
            )
        ).all()
    return sc.ListOf[sc.TeamMemberOut](
        data=[
            sc.TeamMemberOut(user_id=encode_id(Prefix.USER, u), full_name=n, added_at=a) for u, n, a in rows
        ]
    )


async def _bump_user(s: Any, user_id: uuid.UUID) -> None:
    user = (
        await s.execute(select(PartnerUser).where(PartnerUser.id == user_id).with_for_update())
    ).scalar_one()
    user.authz_version += 1


@router.post("/teams/{team_id}/members", status_code=204)
async def add_team_member(
    team_id: str,
    body: sc.TeamMemberAdd,
    request: Request,
    principal: Principal = authorize(Capability.TEAM_MANAGE),
) -> None:
    svc: Any = services_of(request)
    tid, uid = _id(Prefix.TEAM, team_id), _id(Prefix.USER, body.user_id)
    async with svc.db.transaction(principal.ctx.rls) as s:
        team = (
            await s.execute(select(Team).where(Team.id == tid, Team.archived_at.is_(None)))
        ).scalar_one_or_none()
        user = (
            await s.execute(
                select(PartnerUser.id).where(
                    PartnerUser.id == uid, PartnerUser.status.in_((UserStatus.ACTIVE, UserStatus.INVITED))
                )
            )
        ).first()
        if team is None or user is None:
            raise DomainError(ErrorCode.RESOURCE_NOT_FOUND)
        existing = (
            await s.execute(
                select(TeamMember.id).where(
                    TeamMember.team_id == tid, TeamMember.user_id == uid, TeamMember.removed_at.is_(None)
                )
            )
        ).first()
        if existing:
            return
        s.add(TeamMember(org_id=principal.ctx.org_id, team_id=tid, user_id=uid, added_at=utcnow()))
        await _bump_user(s, uid)
        await svc.audit.record(
            s,
            _audit(principal, "org.team_member_added", "add_member", "team", tid, user_id=str(uid)),
            request_meta(request),
        )


@router.delete("/teams/{team_id}/members/{user_id}", status_code=204)
async def remove_team_member(
    team_id: str, user_id: str, request: Request, principal: Principal = authorize(Capability.TEAM_MANAGE)
) -> None:
    svc: Any = services_of(request)
    tid, uid = _id(Prefix.TEAM, team_id), _id(Prefix.USER, user_id)
    async with svc.db.transaction(principal.ctx.rls) as s:
        member = (
            await s.execute(
                select(TeamMember)
                .where(TeamMember.team_id == tid, TeamMember.user_id == uid, TeamMember.removed_at.is_(None))
                .with_for_update()
            )
        ).scalar_one_or_none()
        if member is None:
            raise DomainError(ErrorCode.RESOURCE_NOT_FOUND)
        member.removed_at = utcnow()
        await _bump_user(s, uid)
        await svc.audit.record(
            s,
            _audit(principal, "org.team_member_removed", "remove_member", "team", tid, user_id=str(uid)),
            request_meta(request),
        )
