"""Purpose rules (T-085, REQ-PRIV-004, design §9.2, §9.3).

Every consent and information request names one purpose. A purpose is allowed only for the
partner types it lists, and caps how long a grant made for it may last.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import DomainError, ErrorCode, FieldError
from app.modules.privacy.models import Purpose

DURATIONS = {
    "24H": timedelta(hours=24),
    "7D": timedelta(days=7),
    "30D": timedelta(days=30),
    "90D": timedelta(days=90),
}
MAX_CUSTOM = timedelta(days=365)


async def current(s: AsyncSession, code: str) -> Purpose | None:
    return (
        await s.execute(
            select(Purpose)
            .where(Purpose.code == code, Purpose.status == "ACTIVE")
            .order_by(Purpose.version.desc())
            .limit(1)
        )
    ).scalar_one_or_none()


async def list_for(s: AsyncSession, partner_type: str) -> list[Purpose]:
    rows = (
        await s.execute(
            select(Purpose).where(Purpose.status == "ACTIVE").order_by(Purpose.code, Purpose.version.desc())
        )
    ).scalars()
    latest: dict[str, Purpose] = {}
    for row in rows:
        latest.setdefault(row.code, row)
    return [p for p in latest.values() if purpose_allowed(p, partner_type)]


def purpose_allowed(purpose: Purpose, partner_type: str) -> bool:
    return purpose.allowed_partner_types is None or partner_type in purpose.allowed_partner_types


async def require(s: AsyncSession, code: str, partner_type: str, field: str = "purpose_code") -> Purpose:
    purpose = await current(s, code)
    if purpose is None or not purpose_allowed(purpose, partner_type):
        raise DomainError(
            ErrorCode.PURPOSE_NOT_ALLOWED,
            [FieldError(field, "not_allowed", "This purpose is not available to your organisation.")],
        )
    return purpose


def expiry_for(
    purpose: Purpose, duration_type: str, start: datetime, custom_expires_at: datetime | None
) -> datetime:
    """Requested expiry, capped by the purpose maximum (REQ-GRANT-003, REQ-PRIV-004)."""
    if duration_type == "UNTIL_CASE_COMPLETION":
        # REQ-GRANT-009: unavailable until cases exist (P2).
        raise DomainError(
            ErrorCode.VALIDATION_FAILED,
            [FieldError("duration_type", "unavailable", "Case-linked access is not available yet.")],
        )
    if duration_type == "CUSTOM":
        if custom_expires_at is None or custom_expires_at <= start:
            raise DomainError(
                ErrorCode.VALIDATION_FAILED,
                [FieldError("expires_at", "invalid", "Choose an end date in the future.")],
            )
        expires = custom_expires_at
        if expires - start > MAX_CUSTOM:
            raise DomainError(ErrorCode.DURATION_EXCEEDS_PURPOSE_MAX)
    else:
        delta = DURATIONS.get(duration_type)
        if delta is None:
            raise DomainError(
                ErrorCode.VALIDATION_FAILED, [FieldError("duration_type", "invalid", "Unknown duration.")]
            )
        expires = start + delta
    if expires - start > timedelta(days=purpose.max_duration_days):
        raise DomainError(
            ErrorCode.DURATION_EXCEEDS_PURPOSE_MAX,
            [
                FieldError(
                    "duration_type",
                    "too_long",
                    f"{purpose.label} access can last at most {purpose.max_duration_days} days.",
                )
            ],
        )
    return expires
