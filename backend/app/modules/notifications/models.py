"""Notifications, preferences and email deliveries (T-106, REQ-NOTIF-001–005)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import ForeignKey, Integer, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.ids import uuid7
from app.core.models_base import Base, OrgScoped, UUIDv7PK


class Notification(OrgScoped, Base):
    """Monthly partitioned on ``created_at``; the primary key includes it."""

    __tablename__ = "partner_notifications"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid7)
    created_at: Mapped[datetime] = mapped_column(primary_key=True)
    user_id: Mapped[uuid.UUID]
    event_type: Mapped[str] = mapped_column(Text)
    title: Mapped[str] = mapped_column(Text)
    body_safe: Mapped[str] = mapped_column(Text)
    deep_link: Mapped[str] = mapped_column(Text)
    read_at: Mapped[datetime | None]


class Preference(OrgScoped, Base):
    __tablename__ = "partner_notification_preferences"

    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("partner_users.id"), primary_key=True)
    event_type: Mapped[str] = mapped_column(Text, primary_key=True)
    in_app: Mapped[bool]
    email: Mapped[bool]
    updated_at: Mapped[datetime]


class Delivery(UUIDv7PK, OrgScoped, Base):
    __tablename__ = "partner_notification_deliveries"

    notification_id: Mapped[uuid.UUID]
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("partner_users.id"))
    channel: Mapped[str] = mapped_column(Text)
    template: Mapped[str] = mapped_column(Text)
    params: Mapped[dict[str, Any]] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(Text)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    next_attempt_at: Mapped[datetime | None]
    last_error: Mapped[str | None] = mapped_column(Text)
    sent_at: Mapped[datetime | None]
    created_at: Mapped[datetime]
