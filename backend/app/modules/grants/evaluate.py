"""Authoritative grant evaluation (T-092; REQ-AUTHZ-001, REQ-GRANT-004/005/013; design §9.1, §9.4).

* Always queried live with the database's ``now()``: never cached, never dependent on the
  expiry sweep having run (REQ-GRANT-004).
* Bound to the recipient user: another user of the same organisation never matches (REQ-GRANT-013).
* A grant covers the node it names and that node's descendants; it never covers a sibling or a
  parent (design §9.1). Content access additionally needs the share to list the grant
  (REQ-GRANT-007), which ``share_grants`` encodes.
* Any error while evaluating is a denial (REQ-AUTHZ-006).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import ColumnElement, and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import DomainError, ErrorCode
from app.core.logging import get_logger
from app.modules.grants.models import Grant

log = get_logger(__name__)
LEVELS = ("FAMILY", "CATEGORY", "ASSET", "SECTION", "ATTRIBUTE", "DOCUMENT")
LEVEL_RANK = {name: i for i, name in enumerate(LEVELS)}


@dataclass(frozen=True)
class Target:
    """A scope node an action is about (design §9.1)."""

    family_id: uuid.UUID
    level: str = "FAMILY"
    category_code: str | None = None
    asset_ref: str | None = None
    section_code: str | None = None
    attribute_code: str | None = None
    document_ref: str | None = None


def active_now() -> ColumnElement[bool]:
    return and_(Grant.revoked_at.is_(None), Grant.start_at <= func.now(), Grant.expires_at > func.now())


def covers(target: Target) -> ColumnElement[bool]:
    """``covers(g, t)``: the grant's node is the target or one of its ancestors."""

    def match(column: Any, value: str | None) -> ColumnElement[bool]:
        return or_(column.is_(None), column == value) if value is not None else column.is_(None)

    allowed_levels = [lvl for lvl in LEVELS if LEVEL_RANK[lvl] <= LEVEL_RANK[target.level]]
    return and_(
        Grant.family_id == target.family_id,
        Grant.scope_level.in_(allowed_levels),
        match(Grant.category_code, target.category_code),
        match(Grant.asset_ref, target.asset_ref),
        match(Grant.section_code, target.section_code),
        match(Grant.attribute_code, target.attribute_code),
        match(Grant.document_ref, target.document_ref),
    )


async def active_grants(
    s: AsyncSession,
    *,
    org_id: uuid.UUID,
    user_id: uuid.UUID,
    target: Target,
    types: tuple[str, ...],
) -> list[Grant]:
    try:
        rows = (
            await s.execute(
                select(Grant).where(
                    Grant.org_id == org_id,
                    Grant.recipient_user_id == user_id,
                    Grant.permission_type.in_(types),
                    active_now(),
                    covers(target),
                )
            )
        ).scalars()
        return list(rows)
    except Exception:
        log.exception("grant_evaluation_failed")
        raise DomainError(ErrorCode.SERVICE_UNAVAILABLE) from None


async def is_active(s: AsyncSession, grant_id: uuid.UUID) -> bool:
    """For one grant already identified by structure (share key release)."""
    row = (await s.execute(select(Grant.id).where(Grant.id == grant_id, active_now()))).first()
    return row is not None


def status_now(grant: Grant, now: object) -> str:
    """Display status computed from times; matches the access rule exactly."""
    if grant.revoked_at is not None:
        return "REVOKED"
    if grant.start_at > now:  # type: ignore[operator]
        return "SCHEDULED"
    if grant.expires_at <= now:  # type: ignore[operator]
        return "EXPIRED"
    return "ACTIVE"
