"""Partner–family links and assignments (T-070, pulled into M1 for visibility scopes, design §7.4)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, ForeignKey, Integer, LargeBinary, Text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.models_base import Base, OrgScoped, Timestamps, UUIDv7PK, Versioned


class LinkStatus:
    PENDING_CUSTOMER_ACCEPTANCE = "PENDING_CUSTOMER_ACCEPTANCE"
    ACTIVE = "ACTIVE"
    PAUSED = "PAUSED"
    ENDED = "ENDED"
    ALL = (PENDING_CUSTOMER_ACCEPTANCE, ACTIVE, PAUSED, ENDED)


class LinkOrigin:
    REFERRAL = "REFERRAL"
    CUSTOMER_INVITED = "CUSTOMER_INVITED"
    TIJORI_ASSIGNED = "TIJORI_ASSIGNED"
    SERVICE_ENGAGEMENT = "SERVICE_ENGAGEMENT"
    ALL = (REFERRAL, CUSTOMER_INVITED, TIJORI_ASSIGNED, SERVICE_ENGAGEMENT)


class FamilyLink(UUIDv7PK, OrgScoped, Timestamps, Versioned, Base):
    __tablename__ = "partner_family_links"

    # Null only for an invitation to someone who is not a customer yet, until they claim it.
    family_id: Mapped[uuid.UUID | None]
    origin: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, default=LinkStatus.PENDING_CUSTOMER_ACCEPTANCE)
    branch_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("partner_branches.id"))
    invited_by: Mapped[uuid.UUID | None]
    invitation_display_name: Mapped[str | None] = mapped_column(Text)
    summary_scope: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    accepted_at: Mapped[datetime | None]
    ended_at: Mapped[datetime | None]
    ended_reason: Mapped[str | None] = mapped_column(Text)
    # Invitation (C3: the contact is encrypted, with a blind index for de-duplication).
    invitation_contact_enc: Mapped[bytes | None] = mapped_column(LargeBinary)
    invitation_contact_bidx: Mapped[bytes | None] = mapped_column(LargeBinary)
    invitation_message: Mapped[str | None] = mapped_column(Text)
    purpose_code: Mapped[str | None] = mapped_column(Text)
    claim_token_hash: Mapped[bytes | None] = mapped_column(LargeBinary)
    invitation_expires_at: Mapped[datetime | None]
    # Consent record for the safe summary (REQ-LINK-003).
    accepted_by_customer_id: Mapped[uuid.UUID | None]
    approval_ref: Mapped[str | None] = mapped_column(Text)
    referral_id: Mapped[uuid.UUID | None]
    paused_at: Mapped[datetime | None]


class FamilyAssignment(UUIDv7PK, OrgScoped, Base):
    __tablename__ = "partner_family_assignments"

    family_link_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("partner_family_links.id"))
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("partner_users.id"))
    team_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("partner_teams.id"))
    role: Mapped[str] = mapped_column(Text, default="PRIMARY_ADVISOR")
    started_at: Mapped[datetime]
    ended_at: Mapped[datetime | None]
    assigned_by: Mapped[uuid.UUID | None]


class FamilySnapshot(Base):
    """List-performance projection of safe core metadata (T-072). Fields outside the family's
    accepted summary scope are stored as NULL, so they cannot leak from a list query."""

    __tablename__ = "partner_family_snapshots"

    family_link_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("partner_family_links.id"), primary_key=True)
    org_id: Mapped[uuid.UUID] = mapped_column(index=True)
    display_name: Mapped[str] = mapped_column(Text)
    primary_contact_name: Mapped[str | None] = mapped_column(Text)
    plan_code: Mapped[str | None] = mapped_column(Text)
    city: Mapped[str | None] = mapped_column(Text)
    members_count: Mapped[int | None] = mapped_column(Integer)
    readiness_overall: Mapped[int | None] = mapped_column(Integer)
    readiness_sort: Mapped[int] = mapped_column(Integer, default=-1)
    categories_completed: Mapped[list[str] | None] = mapped_column(ARRAY(Text))
    onboarding_stage: Mapped[str | None] = mapped_column(Text)
    open_tasks: Mapped[int] = mapped_column(Integer, default=0)
    missing_info_count: Mapped[int] = mapped_column(Integer, default=0)
    open_requests: Mapped[int] = mapped_column(Integer, default=0)
    active_grants: Mapped[int] = mapped_column(Integer, default=0)
    expiring_grants: Mapped[int] = mapped_column(Integer, default=0)
    last_interaction_at: Mapped[datetime]
    next_action_code: Mapped[str | None] = mapped_column(Text)
    next_action_due: Mapped[datetime | None]
    permission_status: Mapped[str] = mapped_column(Text, default="NONE")
    referral_source: Mapped[str | None] = mapped_column(Text)
    profile_version: Mapped[int] = mapped_column(BigInteger, default=0)
    readiness_computed_at: Mapped[datetime | None]
    updated_at: Mapped[datetime]


class ReadinessHistory(Base):
    """One readiness point per family per computation (REQ-RDY-005)."""

    __tablename__ = "partner_readiness_history"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    org_id: Mapped[uuid.UUID] = mapped_column(index=True)
    family_id: Mapped[uuid.UUID]
    computed_at: Mapped[datetime]
    overall: Mapped[int] = mapped_column(Integer)
    scores: Mapped[dict[str, Any]] = mapped_column(JSONB)
