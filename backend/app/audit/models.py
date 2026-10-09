"""Audit event model (T-013, design §17.2). The table is range-partitioned by month in SQL."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, Integer, LargeBinary, SmallInteger, Text
from sqlalchemy.dialects.postgresql import ARRAY, INET, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.models_base import Base


class AuditEvent(Base):
    __tablename__ = "partner_audit_events"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    occurred_at: Mapped[datetime] = mapped_column(primary_key=True)
    event_type: Mapped[str] = mapped_column(Text)
    actor_type: Mapped[str] = mapped_column(Text)
    actor_id: Mapped[uuid.UUID | None]
    org_id: Mapped[uuid.UUID | None]
    actor_roles: Mapped[list[str] | None] = mapped_column(ARRAY(Text))
    family_id: Mapped[uuid.UUID | None]
    object_type: Mapped[str | None] = mapped_column(Text)
    object_id: Mapped[uuid.UUID | None]
    action: Mapped[str] = mapped_column(Text)
    purpose_code: Mapped[str | None] = mapped_column(Text)
    permission_id: Mapped[uuid.UUID | None]
    session_id: Mapped[uuid.UUID | None]
    device_id: Mapped[uuid.UUID | None]
    ip_prefix: Mapped[str | None] = mapped_column(INET)
    ip_enc: Mapped[bytes | None] = mapped_column(LargeBinary)
    ua_hash: Mapped[bytes | None] = mapped_column(LargeBinary)
    risk_score: Mapped[int | None] = mapped_column(SmallInteger)
    result: Mapped[str] = mapped_column(Text)
    reason_code: Mapped[str | None] = mapped_column(Text)
    request_id: Mapped[str | None] = mapped_column(Text)
    details: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    row_hash: Mapped[bytes] = mapped_column(LargeBinary)


class AuditSeal(Base):
    """One sealed window of the audit trail (T-127, REQ-AUD-005): a Merkle root over the window's
    row hashes, chained to the previous seal. Every seal is also written to WORM storage."""

    __tablename__ = "partner_audit_seals"

    seq: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    window_start: Mapped[datetime]
    window_end: Mapped[datetime]
    row_count: Mapped[int] = mapped_column(Integer)
    merkle_root: Mapped[bytes] = mapped_column(LargeBinary)
    prev_hash: Mapped[bytes] = mapped_column(LargeBinary)
    seal_hash: Mapped[bytes] = mapped_column(LargeBinary)
    worm_key: Mapped[str | None] = mapped_column(Text)
    verified_at: Mapped[datetime | None]
    created_at: Mapped[datetime]


class AuditExport(Base):
    """A requested audit export (T-127, REQ-AUD-006). The file is built by the worker."""

    __tablename__ = "partner_audit_exports"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    org_id: Mapped[uuid.UUID] = mapped_column(index=True)
    requested_by: Mapped[uuid.UUID]
    filters: Mapped[dict[str, Any]] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(Text)
    storage_key: Mapped[str | None] = mapped_column(Text)
    row_count: Mapped[int | None] = mapped_column(Integer)
    sha256: Mapped[str | None] = mapped_column(Text)
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime]
    completed_at: Mapped[datetime | None]
