"""Family activity feed from the audit trail (T-079, REQ-FAM-006, REQ-AUD-001).

The feed is the organisation's own audit rows for that family: RLS limits it to the caller's
organisation, so another organisation's dealings with the same family never appear. Non-auditor
roles see only the event types listed in ``LABELS``; holders of ``audit.read`` see every type.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit.models import AuditEvent
from app.authz.capabilities import Capability
from app.authz.pdp import Principal
from app.core.ids import Prefix, encode_id
from app.core.pagination import CursorCodec, SortSpec, apply_keyset, build_page, clamp_limit
from app.modules.families import schemas as sc
from app.modules.families.models import FamilyLink
from app.modules.team.models import PartnerUser

LABELS: dict[tuple[str, str | None], str] = {
    ("family.invited", None): "Invitation sent to the family",
    ("family.link_claimed", None): "The family signed up from the invitation",
    ("family.link_changed", "accept"): "The family accepted the link",
    ("family.link_changed", "pause"): "The family paused the link",
    ("family.link_changed", "resume"): "The family resumed the link",
    ("family.link_changed", "end"): "The link ended",
    ("family.assigned", None): "Assignment changed",
    ("checklist.item_updated", "assign"): "Checklist step assigned",
    ("checklist.item_updated", "set_status"): "Checklist step updated",
    ("checklist.item_updated", "remind"): "Reminder sent to the family",
    ("checklist.item_updated", "comment"): "Comment added to a checklist step",
    ("checklist.item_completed", None): "The family completed a checklist step",
}
VISIBLE_TYPES = sorted({event for event, _ in LABELS})
SORT = SortSpec("-occurred_at", AuditEvent.occurred_at, descending=True)


def label_for(event_type: str, action: str) -> str:
    return LABELS.get((event_type, action)) or LABELS.get((event_type, None)) or event_type


async def feed(
    s: AsyncSession,
    principal: Principal,
    codec: CursorCodec,
    link: FamilyLink,
    *,
    limit: int | None,
    cursor: str | None,
) -> sc.ActivityList:
    size = clamp_limit(limit)
    filters = {"link": str(link.id)}
    after = codec.decode(cursor, sort=SORT.name, filters=filters) if cursor else None
    query = select(AuditEvent).where(
        AuditEvent.org_id == principal.ctx.org_id, AuditEvent.object_id == link.id
    )
    if link.family_id is not None:
        query = select(AuditEvent).where(
            AuditEvent.org_id == principal.ctx.org_id,
            (AuditEvent.family_id == link.family_id) | (AuditEvent.object_id == link.id),
        )
    if Capability.AUDIT_READ not in principal.capabilities:
        query = query.where(AuditEvent.event_type.in_(VISIBLE_TYPES))
    rows = list(
        (
            await s.execute(apply_keyset(query, sort=SORT, id_column=AuditEvent.id, after=after, limit=size))
        ).scalars()
    )
    page = build_page(
        rows,
        limit=size,
        codec=codec,
        sort=SORT,
        sort_value=lambda r: r.occurred_at,
        row_id=lambda r: r.id,
        filters=filters,
    )
    actor_ids = {r.actor_id for r in page.items if r.actor_type == "PARTNER_USER" and r.actor_id}
    names = (
        dict(
            (
                await s.execute(
                    select(PartnerUser.id, PartnerUser.full_name).where(PartnerUser.id.in_(actor_ids))
                )
            )
            .tuples()
            .all()
        )
        if actor_ids
        else {}
    )
    return sc.ActivityList(
        data=[
            sc.ActivityItem(
                id=encode_id(Prefix.AUDIT_EVENT, r.id),
                occurred_at=r.occurred_at,
                event_type=r.event_type,
                label=label_for(r.event_type, r.action),
                actor_type=r.actor_type,
                actor_name=names.get(r.actor_id) if r.actor_id else None,
            )
            for r in page.items
        ],
        page=sc.PageInfo(next_cursor=page.next_cursor, has_more=page.has_more),
    )
