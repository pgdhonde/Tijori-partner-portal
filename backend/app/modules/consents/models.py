"""Consent requests (T-089, REQ-CONS-001–009, design §9.1, §15.5)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import ForeignKey, Integer, LargeBinary, Text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.models_base import Base, OrgScoped, Timestamps, UUIDv7PK, Versioned


class ConsentStatus:
    DRAFT = "DRAFT"
    PENDING = "PENDING"
    APPROVED = "APPROVED"
    PARTIALLY_APPROVED = "PARTIALLY_APPROVED"
    DENIED = "DENIED"
    EXPIRED = "EXPIRED"
    CANCELLED = "CANCELLED"


class ScopeFields:
    """The scope path of a consent item or grant (design §9.1)."""

    scope_level: Mapped[str] = mapped_column(Text)
    category_code: Mapped[str | None] = mapped_column(Text)
    asset_ref: Mapped[str | None] = mapped_column(Text)
    section_code: Mapped[str | None] = mapped_column(Text)
    attribute_code: Mapped[str | None] = mapped_column(Text)
    document_ref: Mapped[str | None] = mapped_column(Text)


class ConsentRequest(UUIDv7PK, OrgScoped, Timestamps, Versioned, Base):
    __tablename__ = "partner_consent_requests"

    family_id: Mapped[uuid.UUID]
    family_link_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("partner_family_links.id"))
    requested_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("partner_users.id"))
    purpose_code: Mapped[str] = mapped_column(Text)
    purpose_detail: Mapped[str | None] = mapped_column(Text)
    duration_type: Mapped[str] = mapped_column(Text)
    requested_start_at: Mapped[datetime | None]
    requested_expires_at: Mapped[datetime]
    linked_request_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("partner_information_requests.id"))
    status: Mapped[str] = mapped_column(Text, default=ConsentStatus.PENDING)
    decided_at: Mapped[datetime | None]
    decided_by_customer_id: Mapped[uuid.UUID | None]
    decision_manifest_sha256: Mapped[bytes | None] = mapped_column(LargeBinary)
    approval_sig: Mapped[bytes | None] = mapped_column(LargeBinary)
    expires_at: Mapped[datetime]  # unanswered requests expire (REQ-CONS-003)


class ConsentItem(UUIDv7PK, OrgScoped, ScopeFields, Base):
    __tablename__ = "partner_consent_request_items"

    family_id: Mapped[uuid.UUID]
    consent_request_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("partner_consent_requests.id"))
    position: Mapped[int] = mapped_column(Integer)
    permission_types: Mapped[list[str]] = mapped_column(ARRAY(Text))
    decision: Mapped[str] = mapped_column(Text, default="PENDING")
    approved_subset: Mapped[dict[str, Any] | None] = mapped_column(JSONB)


class ConsentRecipient(Base):
    __tablename__ = "partner_consent_request_recipients"

    consent_request_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("partner_consent_requests.id"), primary_key=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("partner_users.id"), primary_key=True)
    org_id: Mapped[uuid.UUID] = mapped_column(index=True)
    family_id: Mapped[uuid.UUID]
