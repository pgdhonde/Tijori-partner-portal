"""Organisation-scoped audit search (T-127; REQ-AUD-006, design §13.4).

Rows come from ``partner_audit_events`` under RLS, so a caller only ever sees its own
organisation's events. What leaves the API is deliberately less than what is stored: the full
IP (``ip_enc``), the user-agent hash, risk scores, denial reasons and free-form details are
never returned; only the /24 or /48 ``ip_prefix`` is.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import Select, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit.models import AuditEvent
from app.core.ids import Prefix, decode_id, encode_id
from app.core.pagination import SortSpec
from app.modules.families.models import FamilyLink, FamilySnapshot
from app.modules.team.models import PartnerUser

SORT = SortSpec("occurred_at", AuditEvent.occurred_at, descending=True)
RESULTS = ("ALLOWED", "DENIED", "FAILED")


class Filters:
    """Validated filters; ``empty`` means a filter named something that cannot match."""

    def __init__(
        self,
        *,
        from_: datetime | None,
        to: datetime | None,
        actor_id: str | None,
        family_id: str | None,
        action: str | None,
        result: str | None,
    ) -> None:
        self.from_, self.to, self.action, self.result = from_, to, action, result
        self.actor = decode_id(Prefix.USER, actor_id) if actor_id else None
        self.link = decode_id(Prefix.FAMILY_LINK, family_id) if family_id else None
        self.empty = bool((actor_id and self.actor is None) or (family_id and self.link is None))
        self.raw = {"from": from_, "to": to, "actor_id": actor_id, "family_id": family_id,
                    "action": action, "result": result}  # fmt: skip

    def as_json(self) -> dict[str, Any]:
        return {k: (v.isoformat() if isinstance(v, datetime) else v) for k, v in self.raw.items() if v}

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> Filters:
        def when(key: str) -> datetime | None:
            return datetime.fromisoformat(data[key]) if data.get(key) else None

        return cls(
            from_=when("from"),
            to=when("to"),
            actor_id=data.get("actor_id"),
            family_id=data.get("family_id"),
            action=data.get("action"),
            result=data.get("result"),
        )

    async def apply(self, s: AsyncSession, q: Select[Any]) -> Select[Any]:
        if self.from_:
            q = q.where(AuditEvent.occurred_at >= self.from_)
        if self.to:
            q = q.where(AuditEvent.occurred_at < self.to)
        if self.actor:
            q = q.where(AuditEvent.actor_id == self.actor)
        if self.action:
            q = q.where(AuditEvent.event_type.startswith(self.action))
        if self.result:
            q = q.where(AuditEvent.result == self.result)
        if self.link:
            family = (
                await s.execute(select(FamilyLink.family_id).where(FamilyLink.id == self.link))
            ).scalar()
            q = q.where(AuditEvent.family_id == (family or uuid.UUID(int=0)))
        return q


async def present(s: AsyncSession, rows: list[AuditEvent]) -> list[dict[str, Any]]:
    """The public shape of audit rows, with actor and family names resolved in the tenant."""
    users = {r.actor_id for r in rows if r.actor_type == "PARTNER_USER" and r.actor_id}
    names = (
        dict(
            (await s.execute(select(PartnerUser.id, PartnerUser.full_name).where(PartnerUser.id.in_(users))))
            .tuples()
            .all()
        )
        if users
        else {}
    )
    families = {r.family_id for r in rows if r.family_id}
    links: dict[uuid.UUID, tuple[uuid.UUID, str | None]] = {}
    if families:
        for family_id, link_id, display in (
            await s.execute(
                select(FamilyLink.family_id, FamilyLink.id, FamilySnapshot.display_name)
                .outerjoin(FamilySnapshot, FamilySnapshot.family_link_id == FamilyLink.id)
                .where(FamilyLink.family_id.in_(families))
                .order_by(FamilyLink.created_at)
            )
        ).tuples():
            if family_id is not None:
                links[family_id] = (link_id, display)
    out = []
    for r in rows:
        actor_id = None
        if r.actor_id and r.actor_type == "PARTNER_USER":
            actor_id = encode_id(Prefix.USER, r.actor_id)
        elif r.actor_id and r.actor_type == "ADMIN":
            actor_id = encode_id(Prefix.ADMIN, r.actor_id)
        link = links.get(r.family_id) if r.family_id is not None else None
        out.append(
            {
                "event_id": encode_id(Prefix.AUDIT_EVENT, r.id),
                "occurred_at": r.occurred_at,
                "event_type": r.event_type,
                "actor": {
                    "type": r.actor_type,
                    "id": actor_id,
                    "name": names.get(r.actor_id)
                    if r.actor_id
                    else ("Tijori" if r.actor_type == "ADMIN" else None),
                    "roles": r.actor_roles or [],
                },
                "family": {"id": encode_id(Prefix.FAMILY_LINK, link[0]), "display_name": link[1]}
                if link
                else None,
                "object": {"type": r.object_type, "id": str(r.object_id) if r.object_id else None},
                "action": r.action,
                "purpose_code": r.purpose_code,
                "permission_id": encode_id(Prefix.GRANT, r.permission_id) if r.permission_id else None,
                "result": r.result,
                "request_id": r.request_id,
                "ip_prefix": str(r.ip_prefix) if r.ip_prefix else None,
            }
        )
    return out
