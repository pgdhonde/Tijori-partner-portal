"""Family list and safe summary (T-073, T-074; REQ-FAM-001–005, REQ-FAM-007, design §13.4).

Every query starts from ``visible_link_ids`` (T-046): filters and search narrow that set and can
never widen it. Only ACTIVE links are visible, so paused or ended families disappear at once
(REQ-LINK-004). Values outside the family's summary scope are NULL in the projection and are
listed in ``redacted``.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import Select, and_, exists, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.authz.capabilities import Capability
from app.authz.pdp import Principal
from app.authz.visibility import visible_link_ids
from app.core.ids import Prefix, encode_id
from app.core.pagination import CursorCodec, SortSpec, apply_keyset, build_page, clamp_limit, resolve_sort
from app.modules.families import schemas as sc
from app.modules.families.links import SUMMARY_SCOPE_KEYS
from app.modules.families.models import FamilyAssignment, FamilyLink, FamilySnapshot
from app.modules.team.models import PartnerUser

SORTS = {
    "display_name": SortSpec("display_name", FamilySnapshot.display_name),
    "readiness": SortSpec("readiness", FamilySnapshot.readiness_sort),
    "last_interaction_at": SortSpec("last_interaction_at", FamilySnapshot.last_interaction_at),
}
DEFAULT_SORT = "-last_interaction_at"
# summary-scope key -> response fields it controls
REDACTION_FIELDS = {
    "primary_contact": ("primary_contact",),
    "members_count": ("members_count",),
    "plan": ("plan",),
    "city": ("city",),
    "readiness": ("readiness_score", "categories_completed"),
}


@dataclass(frozen=True)
class ListFilters:
    advisor_id: uuid.UUID | None = None
    branch_id: uuid.UUID | None = None
    city: str | None = None
    plan: str | None = None
    readiness_gte: int | None = None
    readiness_lte: int | None = None
    onboarding_stage: str | None = None
    referral_source: str | None = None
    active_after: datetime | None = None
    active_before: datetime | None = None
    q: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {k: v for k, v in self.__dict__.items() if v is not None}


def redacted(scope: dict[str, Any] | None, fields: set[str]) -> list[str]:
    scope = scope or {}
    out: list[str] = []
    for key in SUMMARY_SCOPE_KEYS:
        if not scope.get(key):
            out.extend(f for f in REDACTION_FIELDS[key] if f in fields)
    return sorted(out)


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _apply_filters(query: Select[Any], f: ListFilters) -> Select[Any]:
    snap = FamilySnapshot
    if f.advisor_id is not None:
        query = query.where(
            exists().where(
                FamilyAssignment.family_link_id == snap.family_link_id,
                FamilyAssignment.user_id == f.advisor_id,
                FamilyAssignment.ended_at.is_(None),
            )
        )
    if f.branch_id is not None:
        query = query.where(FamilyLink.branch_id == f.branch_id)
    if f.city:
        query = query.where(snap.city.ilike(_escape_like(f.city), escape="\\"))
    if f.plan:
        query = query.where(snap.plan_code == f.plan)
    if f.readiness_gte is not None:
        query = query.where(snap.readiness_overall >= f.readiness_gte)
    if f.readiness_lte is not None:
        query = query.where(snap.readiness_overall <= f.readiness_lte)
    if f.onboarding_stage:
        query = query.where(snap.onboarding_stage == f.onboarding_stage)
    if f.referral_source:
        query = query.where(snap.referral_source == f.referral_source)
    if f.active_after is not None:
        query = query.where(snap.last_interaction_at >= f.active_after)
    if f.active_before is not None:
        query = query.where(snap.last_interaction_at < f.active_before)
    if f.q:
        # REQ-FAM-007: name and primary contact name only (trigram indexes).
        pattern = f"%{_escape_like(f.q)}%"
        query = query.where(
            or_(
                snap.display_name.ilike(pattern, escape="\\"),
                snap.primary_contact_name.ilike(pattern, escape="\\"),
            )
        )
    return query


async def advisors_for(s: AsyncSession, link_ids: list[uuid.UUID]) -> dict[uuid.UUID, sc.AdvisorRef]:
    if not link_ids:
        return {}
    rows = (
        await s.execute(
            select(FamilyAssignment.family_link_id, PartnerUser.id, PartnerUser.full_name)
            .join(PartnerUser, PartnerUser.id == FamilyAssignment.user_id)
            .where(
                FamilyAssignment.family_link_id.in_(link_ids),
                FamilyAssignment.ended_at.is_(None),
                FamilyAssignment.role == "PRIMARY_ADVISOR",
            )
        )
    ).all()
    return {link: sc.AdvisorRef(id=encode_id(Prefix.USER, uid), name=name) for link, uid, name in rows}


async def list_families(
    s: AsyncSession,
    principal: Principal,
    codec: CursorCodec,
    *,
    filters: ListFilters,
    sort: str | None,
    limit: int | None,
    cursor: str | None,
) -> sc.FamilyList:
    spec = resolve_sort(sort, SORTS, DEFAULT_SORT)
    size = clamp_limit(limit)
    bound = filters.as_dict()
    after = codec.decode(cursor, sort=spec.name, filters=bound) if cursor else None
    query = (
        select(FamilySnapshot, FamilyLink.status, FamilyLink.summary_scope)
        .join(FamilyLink, FamilyLink.id == FamilySnapshot.family_link_id)
        .where(FamilySnapshot.family_link_id.in_(visible_link_ids(principal, Capability.FAMILY_READ)))
    )
    query = apply_keyset(
        _apply_filters(query, filters),
        sort=spec,
        id_column=FamilySnapshot.family_link_id,
        after=after,
        limit=size,
    )
    rows = list((await s.execute(query)).all())
    page = build_page(
        rows,
        limit=size,
        codec=codec,
        sort=spec,
        sort_value=lambda r: getattr(r[0], spec.column.key),
        row_id=lambda r: r[0].family_link_id,
        filters=bound,
    )
    advisors = await advisors_for(s, [r[0].family_link_id for r in page.items])
    fields = set(sc.FamilyRow.model_fields)
    return sc.FamilyList(
        data=[
            sc.FamilyRow(
                id=encode_id(Prefix.FAMILY_LINK, snap.family_link_id),
                display_name=snap.display_name,
                primary_contact=snap.primary_contact_name,
                plan=snap.plan_code,
                city=snap.city,
                assigned_advisor=advisors.get(snap.family_link_id),
                readiness_score=snap.readiness_overall,
                onboarding_status=snap.onboarding_stage,
                open_tasks=snap.open_tasks,
                missing_information_count=snap.missing_info_count,
                last_interaction_at=snap.last_interaction_at,
                next_action=sc.NextAction(code=snap.next_action_code, due_at=snap.next_action_due)
                if snap.next_action_code
                else None,
                permission_status=snap.permission_status,
                link_status=status,
                redacted=redacted(scope, fields),
            )
            for snap, status, scope in page.items
        ],
        page=sc.PageInfo(next_cursor=page.next_cursor, has_more=page.has_more),
    )


async def team_of(s: AsyncSession, link_id: uuid.UUID) -> uuid.UUID | None:
    return (
        await s.execute(
            select(FamilyAssignment.team_id).where(
                and_(
                    FamilyAssignment.family_link_id == link_id,
                    FamilyAssignment.team_id.is_not(None),
                    FamilyAssignment.ended_at.is_(None),
                )
            )
        )
    ).scalar_one_or_none()


async def summary(s: AsyncSession, link: FamilyLink, snapshot: FamilySnapshot) -> sc.FamilySummary:
    advisors = await advisors_for(s, [link.id])
    team = await team_of(s, link.id)
    return sc.FamilySummary(
        id=encode_id(Prefix.FAMILY_LINK, link.id),
        display_name=snapshot.display_name,
        primary_contact=snapshot.primary_contact_name,
        members_count=snapshot.members_count,
        readiness_score=snapshot.readiness_overall,
        categories_completed=snapshot.categories_completed,
        onboarding_status=snapshot.onboarding_stage,
        open_requests=snapshot.open_requests,
        active_permissions=snapshot.active_grants,
        assigned_advisor=advisors.get(link.id),
        link=sc.LinkInfo(
            origin=link.origin,
            since=link.accepted_at,
            summary_scope={k: bool((link.summary_scope or {}).get(k)) for k in SUMMARY_SCOPE_KEYS},
            branch_id=encode_id(Prefix.BRANCH, link.branch_id) if link.branch_id else None,
            team_id=encode_id(Prefix.TEAM, team) if team else None,
        ),
        redacted=redacted(link.summary_scope, set(sc.FamilySummary.model_fields)),
    )
