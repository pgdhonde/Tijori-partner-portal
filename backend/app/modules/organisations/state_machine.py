"""Organisation lifecycle state machine (T-055, REQ-ONB-002, design §15.1).

This is the only code that writes ``partner_organisations.status``; a test fails the build if any
other module assigns it. Every transition is checked against the table below, audited and
published through the outbox in the caller's transaction. Business preconditions (mandatory
sections, verifications, agreements, training) are checked by the callers before they ask for a
transition; the table only decides what is legal, and for whom.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from enum import StrEnum

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit.writer import ActorType, AuditEntry, AuditWriter, RequestMeta, Result
from app.core import events
from app.core.clock import utcnow
from app.core.errors import DomainError, ErrorCode
from app.modules.organisations.models import Organisation, OrgStatus

S = OrgStatus


class Actor(StrEnum):
    PARTNER = "PARTNER"
    ADMIN = "ADMIN"


class Action(StrEnum):
    SUBMIT = "submit"
    START_REVIEW = "start_review"
    REQUEST_INFO = "request_info"
    APPROVE = "approve"
    REJECT = "reject"
    ACTIVATE = "activate"
    SUSPEND = "suspend"
    REINSTATE = "reinstate"
    TERMINATE = "terminate"
    REOPEN = "reopen"


@dataclass(frozen=True)
class Rule:
    to: str
    actor: Actor
    event: str


# (from, action) -> rule. Anything not listed is illegal (409 CONFLICT_STATE).
TRANSITIONS: dict[tuple[str, Action], Rule] = {
    (S.DRAFT, Action.SUBMIT): Rule(S.SUBMITTED, Actor.PARTNER, "partner.org.submitted"),
    (S.ADDITIONAL_INFO_REQUIRED, Action.SUBMIT): Rule(S.SUBMITTED, Actor.PARTNER, "partner.org.submitted"),
    (S.SUBMITTED, Action.START_REVIEW): Rule(S.UNDER_REVIEW, Actor.ADMIN, "partner.org.review_started"),
    (S.UNDER_REVIEW, Action.REQUEST_INFO): Rule(
        S.ADDITIONAL_INFO_REQUIRED, Actor.ADMIN, "partner.org.info_requested"
    ),
    (S.UNDER_REVIEW, Action.APPROVE): Rule(S.APPROVED, Actor.ADMIN, "partner.org.approved"),
    (S.UNDER_REVIEW, Action.REJECT): Rule(S.REJECTED, Actor.ADMIN, "partner.org.rejected"),
    (S.APPROVED, Action.ACTIVATE): Rule(S.ACTIVE, Actor.ADMIN, "partner.org.activated"),
    (S.ACTIVE, Action.SUSPEND): Rule(S.SUSPENDED, Actor.ADMIN, "partner.org.suspended"),
    (S.SUSPENDED, Action.REINSTATE): Rule(S.ACTIVE, Actor.ADMIN, "partner.org.reinstated"),
    (S.ACTIVE, Action.TERMINATE): Rule(S.TERMINATED, Actor.ADMIN, "partner.org.terminated"),
    (S.SUSPENDED, Action.TERMINATE): Rule(S.TERMINATED, Actor.ADMIN, "partner.org.terminated"),
    (S.REJECTED, Action.REOPEN): Rule(S.DRAFT, Actor.ADMIN, "partner.org.reopened"),
}

EVENT_TYPES = frozenset(rule.event for rule in TRANSITIONS.values())


def rule_for(current: str, action: Action, actor: Actor) -> Rule:
    rule = TRANSITIONS.get((current, action))
    if rule is None or rule.actor is not actor:
        raise DomainError(ErrorCode.CONFLICT_STATE)
    return rule


async def lock_org(s: AsyncSession, org_id: uuid.UUID) -> Organisation:
    org = (
        await s.execute(select(Organisation).where(Organisation.id == org_id).with_for_update())
    ).scalar_one_or_none()
    if org is None:
        raise DomainError(ErrorCode.RESOURCE_NOT_FOUND)
    return org


async def transition(
    s: AsyncSession,
    audit: AuditWriter,
    org: Organisation,
    action: Action,
    *,
    actor: Actor,
    actor_id: uuid.UUID,
    meta: RequestMeta,
    reason_code: str | None = None,
    reason: str | None = None,
) -> Rule:
    """Apply one transition to a row locked with ``lock_org``. Raises 409 when illegal."""
    previous = org.status
    rule = rule_for(previous, action, actor)
    now = utcnow()
    org.status = rule.to
    # Status is read from PostgreSQL on every request; the version bump also invalidates any
    # cached capability set derived while the old status applied (design §7.8).
    org.authz_version += 1
    if rule.to == S.ACTIVE:
        org.activation_status, org.suspended_reason = "ACTIVE", None
    elif rule.to == S.SUSPENDED:
        org.activation_status, org.suspended_reason = "SUSPENDED", reason
    elif rule.to == S.TERMINATED:
        org.activation_status, org.terminated_at = "TERMINATED", now
    await audit.record(
        s,
        AuditEntry(
            "org.status_changed",
            action.value,
            Result.ALLOWED,
            ActorType.ADMIN if actor is Actor.ADMIN else ActorType.PARTNER_USER,
            actor_id=actor_id,
            org_id=org.id,
            object_type="organisation",
            object_id=org.id,
            reason_code=reason_code,
            details={"from": previous, "to": rule.to},
        ),
        meta,
    )
    await events.emit(
        s,
        rule.event,
        aggregate_type="organisation",
        aggregate_id=org.id,
        aggregate_version=org.authz_version,
        org_id=org.id,
        data={
            "org_id": str(org.id),
            "from_status": previous,
            "to_status": rule.to,
            "actor_type": actor.value,
            "reason_code": reason_code,
        },
    )
    return rule
