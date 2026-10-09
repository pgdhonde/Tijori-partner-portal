"""Partner organisation, branch and team models (T-030, design §12.5)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, ForeignKey, Integer, LargeBinary, Text
from sqlalchemy.dialects.postgresql import ARRAY, CITEXT, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.models_base import Base, OrgScoped, Timestamps, UUIDv7PK, Versioned
from app.modules.tiers import models as _tiers  # noqa: F401 - registers partner_tiers for the tier_id FK


class OrgStatus:
    """Organisation lifecycle (REQ-ONB-002, design §15.1)."""

    DRAFT = "DRAFT"
    SUBMITTED = "SUBMITTED"
    UNDER_REVIEW = "UNDER_REVIEW"
    ADDITIONAL_INFO_REQUIRED = "ADDITIONAL_INFO_REQUIRED"
    APPROVED = "APPROVED"
    ACTIVE = "ACTIVE"
    SUSPENDED = "SUSPENDED"
    REJECTED = "REJECTED"
    TERMINATED = "TERMINATED"
    ALL = (
        DRAFT,
        SUBMITTED,
        UNDER_REVIEW,
        ADDITIONAL_INFO_REQUIRED,
        APPROVED,
        ACTIVE,
        SUSPENDED,
        REJECTED,
        TERMINATED,
    )
    ONBOARDING = (DRAFT, SUBMITTED, UNDER_REVIEW, ADDITIONAL_INFO_REQUIRED, APPROVED)


class PartnerType(Base):
    """Configurable partner types (REQ-ORG-005)."""

    __tablename__ = "partner_types"

    code: Mapped[str] = mapped_column(Text, primary_key=True)
    label: Mapped[str] = mapped_column(Text)
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class Organisation(UUIDv7PK, Timestamps, Versioned, Base):
    __tablename__ = "partner_organisations"

    legal_name: Mapped[str] = mapped_column(Text)
    display_name: Mapped[str] = mapped_column(Text)
    partner_type: Mapped[str] = mapped_column(ForeignKey("partner_types.code"))
    status: Mapped[str] = mapped_column(Text, default=OrgStatus.DRAFT)
    verification_status: Mapped[str] = mapped_column(Text, default="PENDING")
    activation_status: Mapped[str] = mapped_column(Text, default="INACTIVE")
    tier_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("partner_tiers.id"))
    authz_version: Mapped[int] = mapped_column(Integer, default=1)
    # C3 fields: encrypted at the application layer, with HMAC blind indexes for uniqueness.
    pan_enc: Mapped[bytes | None] = mapped_column(LargeBinary)
    pan_bidx: Mapped[bytes | None] = mapped_column(LargeBinary)
    gstin_enc: Mapped[bytes | None] = mapped_column(LargeBinary)
    gstin_bidx: Mapped[bytes | None] = mapped_column(LargeBinary)
    cin_llpin: Mapped[str | None] = mapped_column(Text)
    registration_no: Mapped[str | None] = mapped_column(Text)
    registered_address: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    office_locations: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB)
    website: Mapped[str | None] = mapped_column(Text)
    primary_contact: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    phone: Mapped[str | None] = mapped_column(Text)
    email: Mapped[str | None] = mapped_column(CITEXT)
    professional_registrations: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB)
    expertise: Mapped[list[str] | None] = mapped_column(ARRAY(Text))
    cities_served: Mapped[list[str] | None] = mapped_column(ARRAY(Text))
    languages: Mapped[list[str] | None] = mapped_column(ARRAY(Text))
    years_experience: Mapped[int | None] = mapped_column(Integer)
    client_base_desc: Mapped[str | None] = mapped_column(Text)
    suspended_reason: Mapped[str | None] = mapped_column(Text)
    terminated_at: Mapped[datetime | None]


class Branch(UUIDv7PK, OrgScoped, Timestamps, Versioned, Base):
    __tablename__ = "partner_branches"

    name: Mapped[str] = mapped_column(Text)
    city: Mapped[str | None] = mapped_column(Text)
    address: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    archived_at: Mapped[datetime | None]


class Team(UUIDv7PK, OrgScoped, Timestamps, Versioned, Base):
    __tablename__ = "partner_teams"

    branch_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("partner_branches.id"))
    name: Mapped[str] = mapped_column(Text)
    archived_at: Mapped[datetime | None]


class TeamMember(UUIDv7PK, OrgScoped, Base):
    __tablename__ = "partner_team_members"

    team_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("partner_teams.id"))
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("partner_users.id"))
    added_at: Mapped[datetime]
    removed_at: Mapped[datetime | None]


class OrgTermination(Base):
    """The termination report and data-return attestation checklist (T-126, REQ-OFF-005)."""

    __tablename__ = "partner_org_terminations"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    org_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("partner_organisations.id"), unique=True)
    terminated_at: Mapped[datetime]
    report: Mapped[dict[str, Any]] = mapped_column(JSONB)
    checklist: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    completed_at: Mapped[datetime | None]
    updated_at: Mapped[datetime | None]
