"""Tier entitlements (T-057, REQ-TIER-001, REQ-TIER-002).

Entitlements are read from the organisation's tier row in PostgreSQL on every check; nothing the
client sends is ever consulted. An organisation without a tier gets the default tier's limits, so
a missing assignment can never mean "unlimited".
"""

from __future__ import annotations

import functools
import json
import pathlib
import uuid
from typing import Any

from jsonschema import Draft202012Validator
from jsonschema.exceptions import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import DomainError, ErrorCode, FieldError
from app.modules.organisations.models import Organisation
from app.modules.tiers.models import Tier

SCHEMA_PATH = pathlib.Path(__file__).with_name("entitlements.schema.json")
DEFAULT_TIER_CODE = "STARTER"
LIMIT_KEYS = frozenset({"max_team_users", "max_branches", "max_referral_links", "max_active_families"})


@functools.cache
def _validator() -> Draft202012Validator:
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema)


def validate_entitlements(entitlements: dict[str, Any]) -> None:
    try:
        _validator().validate(entitlements)
    except ValidationError as exc:
        path = ".".join(str(p) for p in exc.absolute_path) or "entitlements"
        raise DomainError(
            ErrorCode.VALIDATION_FAILED, [FieldError(f"entitlements.{path}", "invalid", exc.message)]
        ) from None


async def default_tier(s: AsyncSession) -> Tier:
    tier = (
        await s.execute(
            select(Tier)
            .where(Tier.code == DEFAULT_TIER_CODE, Tier.status == "ACTIVE")
            .order_by(Tier.version.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if tier is None:  # seeded by migration 0010; missing means a broken deployment
        raise DomainError(ErrorCode.SERVICE_UNAVAILABLE)
    return tier


async def tier_of(s: AsyncSession, org_id: uuid.UUID) -> Tier:
    tier_id = (await s.execute(select(Organisation.tier_id).where(Organisation.id == org_id))).scalar_one()
    if tier_id is None:
        return await default_tier(s)
    return (await s.execute(select(Tier).where(Tier.id == tier_id))).scalar_one()


async def require(s: AsyncSession, org_id: uuid.UUID, limit: str, needed: int) -> None:
    """Raise 403 TIER_LIMIT_REACHED unless ``needed`` fits within the tier's ``limit``."""
    if limit not in LIMIT_KEYS:
        raise ValueError(f"unknown tier limit {limit!r}")
    tier = await tier_of(s, org_id)
    allowed = tier.entitlements.get(limit)
    if not isinstance(allowed, int) or needed > allowed:
        raise DomainError(ErrorCode.TIER_LIMIT_REACHED)


async def has_feature(s: AsyncSession, org_id: uuid.UUID, feature: str) -> bool:
    tier = await tier_of(s, org_id)
    return feature in tier.entitlements.get("features", [])
