"""Onboarding application, verifications and agreements (T-050–T-055, design §12.5)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, ForeignKey, Integer, LargeBinary, Text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.models_base import Base, OrgScoped, Timestamps, UUIDv7PK, Versioned


class OnboardingApplication(UUIDv7PK, OrgScoped, Timestamps, Versioned, Base):
    __tablename__ = "partner_onboarding_applications"

    # Non-sensitive section data that has no organisation column (e.g. commercial answers).
    sections: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    section_status: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    submitted_at: Mapped[datetime | None]
    review_questions: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB)
    decision: Mapped[str | None] = mapped_column(Text)
    decision_reason: Mapped[str | None] = mapped_column(Text)
    decided_by_admin: Mapped[uuid.UUID | None]
    decided_at: Mapped[datetime | None]
    training_attested_at: Mapped[datetime | None]
    training_attested_by_admin: Mapped[uuid.UUID | None]


class VerificationType:
    PAN = "PAN"
    GSTIN = "GSTIN"
    CIN_LLPIN = "CIN_LLPIN"
    PROFESSIONAL_REGISTRATION = "PROFESSIONAL_REGISTRATION"
    BANK_ACCOUNT = "BANK_ACCOUNT"
    ALL = (PAN, GSTIN, CIN_LLPIN, PROFESSIONAL_REGISTRATION, BANK_ACCOUNT)


class VerificationStatus:
    """Design §15.2: PENDING -> IN_REVIEW -> VERIFIED | REJECTED; VERIFIED -> EXPIRED -> PENDING."""

    PENDING = "PENDING"
    IN_REVIEW = "IN_REVIEW"
    VERIFIED = "VERIFIED"
    REJECTED = "REJECTED"
    EXPIRED = "EXPIRED"
    ALL = (PENDING, IN_REVIEW, VERIFIED, REJECTED, EXPIRED)


class Verification(UUIDv7PK, OrgScoped, Timestamps, Versioned, Base):
    __tablename__ = "partner_verifications"

    type: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, default=VerificationStatus.PENDING)
    method: Mapped[str] = mapped_column(Text, default="PROVIDER")
    # Keyed hash of the value being verified, so a later change to it is detected (REQ-ORG-006)
    # without storing the value a second time.
    subject_hash: Mapped[bytes] = mapped_column(LargeBinary)
    provider: Mapped[str | None] = mapped_column(Text)
    provider_ref: Mapped[str | None] = mapped_column(Text)
    evidence_file_ids: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(PG_UUID(as_uuid=True)), default=list)
    reviewer_admin_id: Mapped[uuid.UUID | None]
    notes: Mapped[str | None] = mapped_column(Text)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    verified_at: Mapped[datetime | None]
    expires_at: Mapped[datetime | None]


class AgreementKind:
    PARTNER_AGREEMENT = "PARTNER_AGREEMENT"
    DPA = "DPA"
    CODE_OF_CONDUCT = "CODE_OF_CONDUCT"
    ALL = (PARTNER_AGREEMENT, DPA, CODE_OF_CONDUCT)
    REQUIRED_FOR_APPROVAL = (PARTNER_AGREEMENT, DPA)


class AgreementTemplate(UUIDv7PK, Base):
    __tablename__ = "partner_agreement_templates"

    kind: Mapped[str] = mapped_column(Text)
    version: Mapped[int] = mapped_column(Integer)
    title: Mapped[str] = mapped_column(Text)
    document_body: Mapped[str] = mapped_column(Text)
    document_sha256: Mapped[bytes] = mapped_column(LargeBinary)
    effective_at: Mapped[datetime]
    requires_reacceptance: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(Text, default="DRAFT")
    created_at: Mapped[datetime]
    created_by_admin: Mapped[uuid.UUID | None]


class Agreement(UUIDv7PK, OrgScoped, Base):
    __tablename__ = "partner_agreements"

    template_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("partner_agreement_templates.id"))
    accepted_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("partner_users.id"))
    accepted_at: Mapped[datetime]
    ip_prefix: Mapped[str | None] = mapped_column(Text)
    document_sha256: Mapped[bytes] = mapped_column(LargeBinary)
