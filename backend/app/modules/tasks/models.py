"""Partner tasks and their history (T-105, REQ-TASK-001–004, design §15.7)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import ForeignKey, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.models_base import Base, OrgScoped, Timestamps, UUIDv7PK, Versioned


class TaskStatus:
    OPEN = "OPEN"
    IN_PROGRESS = "IN_PROGRESS"
    WAITING = "WAITING"
    COMPLETED = "COMPLETED"
    CANCELLED = "CANCELLED"
    ACTIVE = (OPEN, IN_PROGRESS, WAITING)


class OwnerType:
    PARTNER_USER = "PARTNER_USER"
    P1 = (PARTNER_USER,)  # customers, family members, coordinators and external parties are P2


class Task(UUIDv7PK, OrgScoped, Timestamps, Versioned, Base):
    __tablename__ = "partner_tasks"

    family_link_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("partner_family_links.id"))
    title: Mapped[str] = mapped_column(Text)
    description: Mapped[str | None] = mapped_column(Text)
    owner_type: Mapped[str] = mapped_column(Text)
    owner_ref: Mapped[uuid.UUID]
    asset_ref: Mapped[str | None] = mapped_column(Text)
    case_id: Mapped[uuid.UUID | None]
    request_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("partner_information_requests.id"))
    due_at: Mapped[datetime]
    priority: Mapped[str] = mapped_column(Text, default="NORMAL")
    status: Mapped[str] = mapped_column(Text, default=TaskStatus.OPEN)
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("partner_users.id"))
    completed_at: Mapped[datetime | None]
    due_notified_at: Mapped[datetime | None]
    overdue_notified_at: Mapped[datetime | None]


class TaskHistory(UUIDv7PK, OrgScoped, Base):
    """Append-only: one row per change, listing each field's old and new value (REQ-TASK-004)."""

    __tablename__ = "partner_task_history"

    task_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("partner_tasks.id"))
    actor_id: Mapped[uuid.UUID | None]
    at: Mapped[datetime]
    changes: Mapped[dict[str, Any]] = mapped_column(JSONB)
