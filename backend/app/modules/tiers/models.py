"""Partner tiers (T-057, REQ-TIER-001)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import Integer, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.models_base import Base, UUIDv7PK


class Tier(UUIDv7PK, Base):
    """A published tier version. Never edited in place; a change is a new version."""

    __tablename__ = "partner_tiers"

    code: Mapped[str] = mapped_column(Text)
    name: Mapped[str] = mapped_column(Text)
    version: Mapped[int] = mapped_column(Integer)
    entitlements: Mapped[dict[str, Any]] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(Text, default="ACTIVE")
    created_at: Mapped[datetime]
    created_by_admin: Mapped[uuid.UUID | None]
