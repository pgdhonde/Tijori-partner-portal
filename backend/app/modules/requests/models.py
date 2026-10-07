"""Information and document requests (T-086–T-088, T-097; design §12.5)."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import Date, ForeignKey, Integer, Text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.models_base import Base, OrgScoped, Timestamps, UUIDv7PK, Versioned


class RequestStatus:
    DRAFT = "DRAFT"
    SENT = "SENT"
    VIEWED = "VIEWED"
    PARTIALLY_COMPLETED = "PARTIALLY_COMPLETED"
    SUBMITTED = "SUBMITTED"
    REVIEWED = "REVIEWED"
    ACCEPTED = "ACCEPTED"
    NEEDS_CLARIFICATION = "NEEDS_CLARIFICATION"
    CLOSED = "CLOSED"
    CANCELLED = "CANCELLED"
    ALL = (
        DRAFT,
        SENT,
        VIEWED,
        PARTIALLY_COMPLETED,
        SUBMITTED,
        REVIEWED,
        ACCEPTED,
        NEEDS_CLARIFICATION,
        CLOSED,
        CANCELLED,
    )
    TERMINAL = (CLOSED, CANCELLED)


class ItemStatus:
    PENDING = "PENDING"
    RESPONDED = "RESPONDED"
    ACCEPTED = "ACCEPTED"
    NEEDS_CLARIFICATION = "NEEDS_CLARIFICATION"
    WAIVED = "WAIVED"


class RequestCounter(Base):
    """Per-organisation request numbers (REQ-1, REQ-2...)."""

    __tablename__ = "partner_request_counters"

    org_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("partner_organisations.id"), primary_key=True)
    last_no: Mapped[int] = mapped_column(Integer, default=0)


class InformationRequest(UUIDv7PK, OrgScoped, Timestamps, Versioned, Base):
    __tablename__ = "partner_information_requests"

    family_id: Mapped[uuid.UUID]
    family_link_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("partner_family_links.id"))
    request_no: Mapped[int] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(Text)
    category_code: Mapped[str] = mapped_column(Text)
    asset_ref: Mapped[str | None] = mapped_column(Text)
    purpose_code: Mapped[str] = mapped_column(Text)
    purpose_detail: Mapped[str | None] = mapped_column(Text)
    due_at: Mapped[datetime]
    priority: Mapped[str] = mapped_column(Text, default="NORMAL")
    message: Mapped[str | None] = mapped_column(Text)
    linked_case_id: Mapped[uuid.UUID | None]
    status: Mapped[str] = mapped_column(Text, default=RequestStatus.DRAFT)
    # Mutual reference with partner_consent_requests.linked_request_id: added after both tables.
    consent_request_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("partner_consent_requests.id", use_alter=True, name="fk_pir_consent")
    )
    consent_options: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    sent_at: Mapped[datetime | None]
    viewed_at: Mapped[datetime | None]
    closed_at: Mapped[datetime | None]
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("partner_users.id"))
    assigned_to: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("partner_users.id"))


class RequestItem(UUIDv7PK, OrgScoped, Base):
    __tablename__ = "partner_request_items"

    family_id: Mapped[uuid.UUID]
    request_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("partner_information_requests.id"))
    position: Mapped[int] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(Text)
    field_code: Mapped[str | None] = mapped_column(Text)
    section_code: Mapped[str | None] = mapped_column(Text)
    label: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, default=ItemStatus.PENDING)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)

    __mapper_args__ = {"version_id_col": version}  # noqa: RUF012 - SQLAlchemy mapper config


class DocumentRequest(Base):
    """Document details of a DOCUMENT request item (REQ-DREQ-001)."""

    __tablename__ = "partner_document_requests"

    request_item_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("partner_request_items.id"), primary_key=True
    )
    org_id: Mapped[uuid.UUID] = mapped_column(index=True)
    family_id: Mapped[uuid.UUID]
    document_type_code: Mapped[str] = mapped_column(Text)
    period_from: Mapped[date | None] = mapped_column(Date)
    period_to: Mapped[date | None] = mapped_column(Date)
    accepted_formats: Mapped[list[str]] = mapped_column(ARRAY(Text))
    notes: Mapped[str | None] = mapped_column(Text)


class RequestComment(UUIDv7PK, OrgScoped, Base):
    __tablename__ = "partner_request_comments"

    family_id: Mapped[uuid.UUID]
    request_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("partner_information_requests.id"))
    item_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("partner_request_items.id"))
    author_type: Mapped[str] = mapped_column(Text)
    author_id: Mapped[uuid.UUID]
    body: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime]


class RequestResponse(UUIDv7PK, OrgScoped, Base):
    """An item answered by a share (REQ-IREQ-004): the partner reads it only through the grant."""

    __tablename__ = "partner_request_responses"

    family_id: Mapped[uuid.UUID]
    request_item_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("partner_request_items.id"))
    share_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("partner_share_envelopes.id"))
    responded_by_customer_id: Mapped[uuid.UUID]
    responded_at: Mapped[datetime]
