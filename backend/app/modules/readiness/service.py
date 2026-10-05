"""Readiness for a linked family (T-076; REQ-RDY-001–003, REQ-RDY-005, REQ-RDY-006).

Readiness is safe metadata computed by the customer's client and held by the core platform:
percentages, and missing items as *codes* with labels from Tijori's category schema. No value,
document name or customer-written text is ever part of it (REQ-RDY-002/003).

Reads go through a short Redis cache that the projection consumer clears on
``core.readiness.updated``. If Redis is down the core port is asked directly; if the core port is
down the answer is 503, never stale data (design §20).
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from typing import Any

import orjson
from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import utcnow
from app.core.errors import DomainError, ErrorCode
from app.core.logging import get_logger
from app.modules.families.models import FamilyLink, ReadinessHistory
from app.modules.families.projections import readiness_cache_key
from app.ports.core_platform import CorePlatformPort, CoreUnavailable

log = get_logger(__name__)
CACHE_TTL_S = 300
DIMENSIONS = (
    "information",
    "document",
    "continuity",
    "nomination_succession",
    "emergency",
    "review_currency",
)


class ReadinessService:
    def __init__(self, core: CorePlatformPort, redis: Redis | None) -> None:
        self.core = core
        self.redis = redis

    @staticmethod
    def shared(link: FamilyLink) -> bool:
        return bool((link.summary_scope or {}).get("readiness"))

    async def _cached(self, family_id: uuid.UUID) -> dict[str, Any] | None:
        if self.redis is None:
            return None
        try:
            raw = await self.redis.get(readiness_cache_key(family_id))
        except (RedisError, OSError):
            log.warning("readiness_cache_unavailable")
            return None
        return orjson.loads(raw) if raw else None

    async def _store(self, family_id: uuid.UUID, body: dict[str, Any]) -> None:
        if self.redis is None:
            return
        try:
            await self.redis.set(readiness_cache_key(family_id), orjson.dumps(body), ex=CACHE_TTL_S)
        except (RedisError, OSError):
            log.warning("readiness_cache_unavailable")

    async def current(self, link: FamilyLink) -> dict[str, Any] | None:
        """Readiness body (without the partner-facing ID), or None when core has none yet."""
        if link.family_id is None:
            return None
        cached = await self._cached(link.family_id)
        if cached is not None:
            return cached
        try:
            snapshot = await self.core.get_readiness(link.family_id)
            if snapshot is None:
                return None
            schema = await self.core.get_category_schema()
        except CoreUnavailable:
            raise DomainError(ErrorCode.SERVICE_UNAVAILABLE) from None
        body = {
            "computed_at": snapshot.computed_at.isoformat(),
            "overall": snapshot.overall,
            "dimensions": {d: snapshot.dimensions.get(d) for d in DIMENSIONS},
            "categories": [
                {
                    "code": c.code,
                    "label": schema.category_labels.get(c.code, c.code),
                    "score": c.score,
                    "missing": [
                        {
                            "item_code": m.item_code,
                            # Labels from Tijori's schema only; unknown codes show the code itself.
                            "label": schema.item_labels.get(m.item_code, m.item_code),
                            "kind": m.kind,
                        }
                        for m in c.missing
                    ],
                }
                for c in snapshot.categories
            ],
        }
        await self._store(link.family_id, body)
        return body

    async def history(self, s: AsyncSession, link: FamilyLink, *, days: int) -> list[tuple[datetime, int]]:
        if link.family_id is None:
            return []
        since = utcnow() - timedelta(days=days)
        rows = (
            await s.execute(
                select(ReadinessHistory.computed_at, ReadinessHistory.overall)
                .where(ReadinessHistory.family_id == link.family_id, ReadinessHistory.computed_at >= since)
                .order_by(ReadinessHistory.computed_at)
                .limit(500)
            )
        ).all()
        return [(at, overall) for at, overall in rows]
