"""Purpose taxonomy (T-085, REQ-PRIV-004, design §9.3)."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import Integer, Text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from app.core.models_base import Base, UUIDv7PK


class Purpose(UUIDv7PK, Base):
    """A published purpose version. Changes are new versions, never in-place edits."""

    __tablename__ = "partner_purposes"

    code: Mapped[str] = mapped_column(Text)
    version: Mapped[int] = mapped_column(Integer)
    label: Mapped[str] = mapped_column(Text)
    description: Mapped[str] = mapped_column(Text)
    allowed_partner_types: Mapped[list[str] | None] = mapped_column(ARRAY(Text))  # None: every type
    max_duration_days: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(Text, default="ACTIVE")
    created_at: Mapped[datetime]
    created_by_admin: Mapped[uuid.UUID | None]
