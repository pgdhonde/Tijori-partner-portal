"""Audit event model (T-013, design §17.2). The table is range-partitioned by month in SQL."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import LargeBinary, SmallInteger, Text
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
