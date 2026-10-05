"""Onboarding checklist templates and per-family instances (T-077, REQ-CHK-001)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import ForeignKey, Integer, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.models_base import Base, OrgScoped, UUIDv7PK


class ItemSource:
    SYSTEM_SIGNAL = "SYSTEM_SIGNAL"  # completed only by customer-side core events (REQ-CHK-003)
    PARTNER_REVIEW = "PARTNER_REVIEW"  # partner work, marked done by the partner


class ItemStatus:
    PENDING = "PENDING"
    DONE = "DONE"
    REVIEWED = "REVIEWED"


class OnboardingTemplate(UUIDv7PK, Base):
    __tablename__ = "partner_onboarding_templates"

    org_id: Mapped[uuid.UUID | None]  # NULL: Tijori default
    code: Mapped[str] = mapped_column(Text)
    version: Mapped[int] = mapped_column(Integer)
    items: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(Text, default="ACTIVE")
    created_at: Mapped[datetime]


class FamilyChecklist(UUIDv7PK, OrgScoped, Base):
    __tablename__ = "partner_family_checklists"

    family_link_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("partner_family_links.id"), unique=True)
    template_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("partner_onboarding_templates.id"))
    template_version: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime]


class ChecklistItem(UUIDv7PK, OrgScoped, Base):
    __tablename__ = "partner_family_checklist_items"

    checklist_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("partner_family_checklists.id"))
    item_code: Mapped[str] = mapped_column(Text)
    position: Mapped[int] = mapped_column(Integer)
    label: Mapped[str] = mapped_column(Text)
    source: Mapped[str] = mapped_column(Text)
    signal: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, default=ItemStatus.PENDING)
    due_at: Mapped[datetime | None]
    assigned_to: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("partner_users.id"))
    completed_at: Mapped[datetime | None]
    reviewed_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("partner_users.id"))
    reviewed_at: Mapped[datetime | None]
    last_reminder_at: Mapped[datetime | None]
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)

    __mapper_args__ = {"version_id_col": version}  # noqa: RUF012 - SQLAlchemy mapper config


class ChecklistComment(UUIDv7PK, OrgScoped, Base):
    __tablename__ = "partner_checklist_comments"

    item_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("partner_family_checklist_items.id"))
    author_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("partner_users.id"))
    body: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime]
