"""Data grants and their history (T-091–T-093, REQ-GRANT-001–013)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import ForeignKey, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.models_base import Base, OrgScoped, Timestamps, UUIDv7PK, Versioned
from app.modules.consents.models import ScopeFields


class GrantStatus:
    SCHEDULED = "SCHEDULED"
    ACTIVE = "ACTIVE"
    EXPIRED = "EXPIRED"
    REVOKED = "REVOKED"


class PermissionType:
    VIEW = "VIEW"
    DOWNLOAD = "DOWNLOAD"
    COMMENT = "COMMENT"
    UPLOAD = "UPLOAD"
    REQUEST = "REQUEST"
    EDIT = "EDIT"  # a proposed edit the customer must accept; never a direct vault write
    ALL = (VIEW, DOWNLOAD, COMMENT, UPLOAD, REQUEST, EDIT)
    CONTENT = (VIEW, DOWNLOAD)


class Grant(UUIDv7PK, OrgScoped, ScopeFields, Timestamps, Versioned, Base):
    """One (scope, permission type, recipient user) approved by the family."""

    __tablename__ = "partner_permissions"

    family_id: Mapped[uuid.UUID]
    recipient_user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("partner_users.id"))
    consent_request_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("partner_consent_requests.id"))
    consent_item_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("partner_consent_request_items.id"))
    permission_type: Mapped[str] = mapped_column(Text)
    purpose_code: Mapped[str] = mapped_column(Text)
    duration_type: Mapped[str] = mapped_column(Text)
    start_at: Mapped[datetime]
    expires_at: Mapped[datetime]
    status: Mapped[str] = mapped_column(Text)  # for display; access never relies on it (REQ-GRANT-004)
    revoked_at: Mapped[datetime | None]
    revoked_by_type: Mapped[str | None] = mapped_column(Text)
    revoked_by_id: Mapped[uuid.UUID | None]
    revoked_reason: Mapped[str | None] = mapped_column(Text)
    approval_ref: Mapped[str] = mapped_column(Text)
    linked_case_id: Mapped[uuid.UUID | None]


class GrantEvent(UUIDv7PK, OrgScoped, Base):
    """Append-only grant history (REQ-GRANT-012). Never holds plaintext."""

    __tablename__ = "partner_permission_events"

    family_id: Mapped[uuid.UUID]
    permission_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("partner_permissions.id"))
    event: Mapped[str] = mapped_column(Text)
    actor_type: Mapped[str] = mapped_column(Text)
    actor_id: Mapped[uuid.UUID | None]
    at: Mapped[datetime]
    details: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
