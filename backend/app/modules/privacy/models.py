"""Purpose taxonomy (T-085, REQ-PRIV-004, design §9.3)."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import ForeignKey, Integer, Text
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


class RetentionPolicy(Base):
    """How long one data class is kept, and what happens then (T-129, design §18.4)."""

    __tablename__ = "partner_retention_policies"

    data_class: Mapped[str] = mapped_column(Text, primary_key=True)
    retention_days: Mapped[int] = mapped_column(Integer)
    action: Mapped[str] = mapped_column(Text)  # DELETE | ANONYMISE | DROP_PARTITION
    description: Mapped[str] = mapped_column(Text)
    updated_at: Mapped[datetime]
    updated_by_admin: Mapped[uuid.UUID | None]


class DsrRequest(UUIDv7PK, Base):
    """A correction or deletion request about partner-held metadata (T-129, REQ-PRIV-008)."""

    __tablename__ = "partner_dsr_requests"

    org_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("partner_organisations.id"), index=True)
    family_link_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("partner_family_links.id"))
    kind: Mapped[str] = mapped_column(Text)  # CORRECTION | DELETION
    subject: Mapped[str] = mapped_column(Text)  # INVITATION_CONTACT | INVITATION_NAME
    status: Mapped[str] = mapped_column(Text)  # RECEIVED | COMPLETED | REJECTED
    received_at: Mapped[datetime]
    due_at: Mapped[datetime]
    completed_at: Mapped[datetime | None]
    resolution: Mapped[str | None] = mapped_column(Text)
    created_by_admin: Mapped[uuid.UUID]
    completed_by_admin: Mapped[uuid.UUID | None]
