"""The family's partner access log (T-128; REQ-AUD-007, REQ-PRIV-001/003, design §13.5).

``GET /api/v1/app/partner-access-log`` lists every action a partner user took on this family:
by which organisation and person, what (the action and the scope of the grant used), why (the
purpose) and when, across every organisation the family is or was linked to. It reads the audit
trail through the ``customer_family_read`` policy, so only this family's rows are visible.

Partner IP addresses, devices, session and request identifiers are never shown to families.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel
from sqlalchemy import select

from app.audit.models import AuditEvent
from app.authz.customer_context import CustomerContext, customer_session
from app.authz.guards import services_of
from app.core.ids import Prefix, encode_id
from app.core.pagination import SortSpec, apply_keyset, build_page, clamp_limit
from app.modules.consents.router_customer import org_out
from app.modules.consents.schemas import OrgOut
from app.modules.dashboard.service import scope_label
from app.modules.families.schemas import PageInfo
from app.modules.families.service import ORG_PUBLIC, OrgPublic
from app.modules.grants.models import Grant
from app.modules.organisations.models import Organisation
from app.modules.team.models import PartnerUser

router = APIRouter(prefix="/app", tags=["customer-audit"])
SORT = SortSpec("occurred_at", AuditEvent.occurred_at, descending=True)

# Plain-language labels for what a partner did. Unknown event types fall back to the code.
ACTION_LABELS = {
    "share.metadata_read": "Opened shared item details",
    "share.key_released": "Opened a shared item",
    "share.rewrapped": "Opened shared items on a new device",
    "consent.requested": "Asked for access",
    "consent.cancelled": "Withdrew an access request",
    "request.created": "Created a request",
    "request.updated": "Updated a request",
    "request.reviewed": "Reviewed your response",
    "grant.revoked": "Gave up access",
    "family.assigned": "Assigned an advisor",
    "family.invited": "Invited your family",
}


class AccessEntry(BaseModel):
    occurred_at: datetime
    organisation: OrgOut | None
    partner_user_name: str | None
    action: str
    action_label: str
    result: str
    scope_label: str | None
    purpose_code: str | None
    permission_id: str | None


class AccessLog(BaseModel):
    data: list[AccessEntry]
    page: PageInfo


@router.get("/partner-access-log")
async def access_log(
    request: Request,
    cursor: str | None = None,
    limit: Annotated[int | None, Query(ge=1, le=100)] = None,
    ctx: CustomerContext = customer_session(),
) -> AccessLog:
    svc: Any = services_of(request)
    size = clamp_limit(limit)
    filters = {"family": str(ctx.family_id)}
    async with svc.db.transaction(ctx.rls()) as s:
        after = svc.cursors.decode(cursor, sort=SORT.name, filters=filters) if cursor else None
        q = select(AuditEvent).where(
            AuditEvent.family_id == ctx.family_id, AuditEvent.actor_type == "PARTNER_USER"
        )
        rows = list(
            (
                await s.execute(apply_keyset(q, sort=SORT, id_column=AuditEvent.id, after=after, limit=size))
            ).scalars()
        )
        page = build_page(
            rows, limit=size, codec=svc.cursors, sort=SORT,
            sort_value=lambda r: r.occurred_at, row_id=lambda r: r.id, filters=filters,
        )  # fmt: skip
        items = page.items
        users = {r.actor_id for r in items if r.actor_id}
        names = (
            dict(
                (
                    await s.execute(
                        select(PartnerUser.id, PartnerUser.full_name).where(PartnerUser.id.in_(users))
                    )
                )
                .tuples()
                .all()
            )
            if users
            else {}
        )
        orgs = {r.org_id for r in items if r.org_id}
        org_rows = (
            {
                row[0]: OrgPublic(*row)
                for row in (await s.execute(select(*ORG_PUBLIC).where(Organisation.id.in_(orgs)))).all()
            }
            if orgs
            else {}
        )
        grant_ids = {r.permission_id for r in items if r.permission_id}
        grants = (
            {g.id: g for g in (await s.execute(select(Grant).where(Grant.id.in_(grant_ids)))).scalars()}
            if grant_ids
            else {}
        )
    data = []
    for r in items:
        grant = grants.get(r.permission_id) if r.permission_id else None
        org = org_rows.get(r.org_id) if r.org_id else None
        data.append(
            AccessEntry(
                occurred_at=r.occurred_at,
                organisation=org_out(org) if org else None,
                partner_user_name=names.get(r.actor_id) if r.actor_id else None,
                action=r.event_type,
                action_label=ACTION_LABELS.get(r.event_type, r.event_type),
                result=r.result,
                scope_label=scope_label(grant) if grant else None,
                purpose_code=r.purpose_code or (grant.purpose_code if grant else None),
                permission_id=encode_id(Prefix.GRANT, r.permission_id) if r.permission_id else None,
            )
        )
    return AccessLog(data=data, page=PageInfo(next_cursor=page.next_cursor, has_more=page.has_more))
