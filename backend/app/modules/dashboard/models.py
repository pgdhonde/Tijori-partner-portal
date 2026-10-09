"""Versioned next-best-action rule sets (T-109). Platform-wide, edited by Tijori admins only."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import Integer, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.models_base import Base


class NbaRuleset(Base):
    __tablename__ = "partner_nba_rulesets"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    version: Mapped[int] = mapped_column(Integer, unique=True)
    rules: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(Text, default="ACTIVE")
    created_at: Mapped[datetime]
    created_by_admin: Mapped[uuid.UUID | None]
