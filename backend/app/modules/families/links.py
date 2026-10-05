"""Family link lifecycle (T-070, REQ-LINK-001–004, design §15.3).

Only this module changes ``partner_family_links.status``. Each transition is checked against the
table below, audited and published (``partner.link.*``) in the caller's transaction.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.audit.writer import ActorType, AuditEntry, AuditWriter, RequestMeta, Result
from app.core import events
from app.core.clock import utcnow
from app.core.errors import DomainError, ErrorCode
from app.modules.families.models import FamilyLink, LinkStatus

L = LinkStatus

# What the family may share in its safe summary (REQ-FAM-004). Display name is always shared.
SUMMARY_SCOPE_KEYS = ("primary_contact", "members_count", "plan", "city", "readiness")
DEFAULT_SCOPE = {
    "primary_contact": True,
    "members_count": True,
    "plan": False,
    "city": True,
    "readiness": True,
}


class LinkAction(StrEnum):
    ACCEPT = "accept"
    DECLINE = "decline"
    PAUSE = "pause"
    RESUME = "resume"
    END = "end"
    CANCEL = "cancel"  # partner withdraws its own invitation
    EXPIRE = "expire"  # invitation not answered in 30 days


class LinkActor(StrEnum):
    CUSTOMER = "CUSTOMER"
    PARTNER = "PARTNER"
    SYSTEM = "SYSTEM"


@dataclass(frozen=True)
class LinkRule:
    to: str
    actors: frozenset[LinkActor]
    event: str


C, P, S = LinkActor.CUSTOMER, LinkActor.PARTNER, LinkActor.SYSTEM
TRANSITIONS: dict[tuple[str, LinkAction], LinkRule] = {
    (L.PENDING_CUSTOMER_ACCEPTANCE, LinkAction.ACCEPT): LinkRule(
        L.ACTIVE, frozenset({C}), "partner.link.activated"
    ),
    (L.PENDING_CUSTOMER_ACCEPTANCE, LinkAction.DECLINE): LinkRule(
        L.ENDED, frozenset({C}), "partner.link.ended"
    ),
    (L.PENDING_CUSTOMER_ACCEPTANCE, LinkAction.CANCEL): LinkRule(
        L.ENDED, frozenset({P}), "partner.link.ended"
    ),
    (L.PENDING_CUSTOMER_ACCEPTANCE, LinkAction.EXPIRE): LinkRule(
        L.ENDED, frozenset({S}), "partner.link.ended"
    ),
    (L.ACTIVE, LinkAction.PAUSE): LinkRule(L.PAUSED, frozenset({C}), "partner.link.paused"),
    (L.PAUSED, LinkAction.RESUME): LinkRule(L.ACTIVE, frozenset({C}), "partner.link.resumed"),
    (L.ACTIVE, LinkAction.END): LinkRule(L.ENDED, frozenset({C, S}), "partner.link.ended"),
    (L.PAUSED, LinkAction.END): LinkRule(L.ENDED, frozenset({C, S}), "partner.link.ended"),
}


def normalise_scope(requested: dict[str, Any] | None) -> dict[str, bool]:
    """Only known keys, only booleans; anything not granted is false."""
    requested = requested or {}
    return {key: requested.get(key) is True for key in SUMMARY_SCOPE_KEYS}


def rule_for(current: str, action: LinkAction, actor: LinkActor) -> LinkRule:
    rule = TRANSITIONS.get((current, action))
    if rule is None or actor not in rule.actors:
        raise DomainError(ErrorCode.CONFLICT_STATE)
    return rule


async def transition(
    s: AsyncSession,
    audit: AuditWriter,
    link: FamilyLink,
    action: LinkAction,
    *,
    actor: LinkActor,
    actor_id: uuid.UUID | None,
    meta: RequestMeta,
    reason: str | None = None,
    scope: dict[str, bool] | None = None,
) -> LinkRule:
    previous = link.status
    rule = rule_for(previous, action, actor)
    now = utcnow()
    link.status = rule.to
    if action is LinkAction.ACCEPT:
        link.summary_scope = scope or normalise_scope(None)
        link.accepted_at, link.accepted_by_customer_id = now, actor_id
        link.approval_ref = f"link-accept:{link.id}:{now.isoformat()}"
    elif rule.to == L.PAUSED:
        link.paused_at = now
    elif rule.to == L.ACTIVE:
        link.paused_at = None
    elif rule.to == L.ENDED:
        link.ended_at, link.ended_reason = now, reason or action.value.upper()
    actor_type = {C: ActorType.CUSTOMER, P: ActorType.PARTNER_USER, S: ActorType.SYSTEM}[actor]
    await audit.record(
        s,
        AuditEntry(
            "family.link_changed",
            action.value,
            Result.ALLOWED,
            actor_type,
            actor_id=actor_id,
            org_id=link.org_id,
            family_id=link.family_id,
            object_type="family_link",
            object_id=link.id,
            reason_code=link.ended_reason if rule.to == L.ENDED else None,
            details={"from": previous, "to": rule.to},
        ),
        meta,
    )
    await events.emit(
        s,
        rule.event,
        aggregate_type="family_link",
        aggregate_id=link.id,
        aggregate_version=(link.version or 0) + 1,
        org_id=link.org_id,
        family_id=link.family_id,
        data={
            "link_id": str(link.id),
            "from_status": previous,
            "to_status": rule.to,
            "actor_type": actor.value,
        },
    )
    return rule
