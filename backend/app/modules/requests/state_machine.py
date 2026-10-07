"""Information / document request transitions (T-087; REQ-IREQ-002, design §15.4).

Only the transitions listed here are possible; anything else is ``409 CONFLICT_STATE``.
"""

from __future__ import annotations

from app.core.errors import DomainError, ErrorCode
from app.modules.requests.models import RequestStatus as S

TRANSITIONS: dict[str, frozenset[str]] = {
    S.DRAFT: frozenset({S.SENT, S.CANCELLED}),
    S.SENT: frozenset({S.VIEWED, S.CANCELLED}),
    S.VIEWED: frozenset({S.PARTIALLY_COMPLETED, S.SUBMITTED, S.CANCELLED}),
    S.PARTIALLY_COMPLETED: frozenset({S.SUBMITTED, S.CANCELLED}),
    S.SUBMITTED: frozenset({S.REVIEWED, S.ACCEPTED, S.NEEDS_CLARIFICATION}),
    S.REVIEWED: frozenset({S.NEEDS_CLARIFICATION, S.ACCEPTED, S.CLOSED}),
    S.NEEDS_CLARIFICATION: frozenset({S.SUBMITTED}),
    S.ACCEPTED: frozenset({S.CLOSED}),
    S.CLOSED: frozenset(),
    S.CANCELLED: frozenset(),
}

EVENTS = {
    S.SENT: "partner.request.sent",
    S.VIEWED: "partner.request.viewed",
    S.PARTIALLY_COMPLETED: "partner.request.responded",
    S.SUBMITTED: "partner.request.responded",
    S.REVIEWED: "partner.request.reviewed",
    S.ACCEPTED: "partner.request.reviewed",
    S.NEEDS_CLARIFICATION: "partner.request.reviewed",
    S.CLOSED: "partner.request.closed",
    S.CANCELLED: "partner.request.cancelled",
}


def can(current: str, target: str) -> bool:
    return target in TRANSITIONS.get(current, frozenset())


def check(current: str, target: str) -> None:
    if not can(current, target):
        raise DomainError(ErrorCode.CONFLICT_STATE)
