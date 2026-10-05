"""Idempotency keys for critical POSTs (T-010, REQ-SEC-016).

The key row is inserted in the *same transaction* as the business change. A concurrent request
with the same key blocks on the primary key until the first one commits or rolls back, then
either replays the stored response or proceeds. That gives exactly-once effects without a
separate lock service, and fails closed: nothing is replayed unless the body hash matches.
"""

from __future__ import annotations

import hashlib
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta

import orjson
from sqlalchemy import LargeBinary, Text, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from app.core.clock import utcnow
from app.core.errors import DomainError, ErrorCode
from app.core.kms import FieldCipher
from app.core.models_base import Base

KEY_TTL = timedelta(hours=24)
HEADER = "Idempotency-Key"


class IdempotencyKey(Base):
    __tablename__ = "idempotency_keys"

    user_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(Text, primary_key=True)
    org_id: Mapped[uuid.UUID]
    route: Mapped[str] = mapped_column(Text)
    request_sha256: Mapped[bytes] = mapped_column(LargeBinary)
    status: Mapped[str] = mapped_column(Text)
    response_status: Mapped[int | None]
    response_body_enc: Mapped[bytes | None] = mapped_column(LargeBinary)
    created_at: Mapped[datetime]
    expires_at: Mapped[datetime]


@dataclass(frozen=True)
class StoredResponse:
    status: int
    body: object


def _validate_key(key: str | None) -> str:
    if key is None:
        raise DomainError(ErrorCode.PRECONDITION_REQUIRED)
    if not 8 <= len(key) <= 128 or not key.isascii() or not key.isprintable():
        raise DomainError(ErrorCode.PRECONDITION_REQUIRED)
    return key


class IdempotencyGuard:
    def __init__(self, cipher: FieldCipher) -> None:
        self._cipher = cipher

    async def begin(
        self,
        session: AsyncSession,
        *,
        org_id: uuid.UUID,
        user_id: uuid.UUID,
        key: str | None,
        route: str,
        body: bytes,
    ) -> StoredResponse | None:
        """Claim the key. Returns a stored response to replay, or ``None`` to proceed."""
        key = _validate_key(key)
        digest = hashlib.sha256(route.encode() + b"\x00" + body).digest()
        now = utcnow()
        claimed = await session.execute(
            insert(IdempotencyKey)
            .values(
                user_id=user_id,
                key=key,
                org_id=org_id,
                route=route,
                request_sha256=digest,
                status="IN_PROGRESS",
                created_at=now,
                expires_at=now + KEY_TTL,
            )
            .on_conflict_do_nothing()
            .returning(IdempotencyKey.key)
        )
        if claimed.scalar_one_or_none() is not None:
            return None
        existing = (
            await session.execute(
                select(IdempotencyKey).where(IdempotencyKey.user_id == user_id, IdempotencyKey.key == key)
            )
        ).scalar_one()
        if existing.expires_at <= now:
            # Expired keys behave as new: replace the row.
            existing.request_sha256, existing.route, existing.status = digest, route, "IN_PROGRESS"
            existing.response_status = existing.response_body_enc = None
            existing.created_at, existing.expires_at = now, now + KEY_TTL
            return None
        if existing.request_sha256 != digest:
            raise DomainError(ErrorCode.IDEMPOTENCY_KEY_REUSED)
        if existing.status != "COMPLETE" or existing.response_body_enc is None:
            raise DomainError(ErrorCode.CONFLICT_STATE)
        plaintext = self._cipher.decrypt(existing.response_body_enc, context=self._context(user_id, key))
        return StoredResponse(existing.response_status or 200, orjson.loads(plaintext))

    async def complete(
        self, session: AsyncSession, *, user_id: uuid.UUID, key: str, status: int, body: object
    ) -> None:
        row = (
            await session.execute(
                select(IdempotencyKey).where(IdempotencyKey.user_id == user_id, IdempotencyKey.key == key)
            )
        ).scalar_one()
        row.status = "COMPLETE"
        row.response_status = status
        row.response_body_enc = self._cipher.encrypt(orjson.dumps(body), context=self._context(user_id, key))

    @staticmethod
    def _context(user_id: uuid.UUID, key: str) -> bytes:
        return f"idempotency:{user_id}:{key}".encode()
