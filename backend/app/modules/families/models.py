"""Partner–family links and assignments (T-070, pulled into M1 for visibility scopes, design §7.4)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import ForeignKey, Text
from sqlalchemy.dialects.postgresql import JSONB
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

    family_id: Mapped[uuid.UUID]
    origin: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, default=LinkStatus.PENDING_CUSTOMER_ACCEPTANCE)
    branch_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("partner_branches.id"))
    invited_by: Mapped[uuid.UUID | None]
    invitation_display_name: Mapped[str | None] = mapped_column(Text)
    summary_scope: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    accepted_at: Mapped[datetime | None]
    ended_at: Mapped[datetime | None]
    ended_reason: Mapped[str | None] = mapped_column(Text)


class FamilyAssignment(UUIDv7PK, OrgScoped, Base):
    __tablename__ = "partner_family_assignments"

    family_link_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("partner_family_links.id"))
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("partner_users.id"))
    team_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("partner_teams.id"))
    role: Mapped[str] = mapped_column(Text, default="PRIMARY_ADVISOR")
    started_at: Mapped[datetime]
    ended_at: Mapped[datetime | None]
    assigned_by: Mapped[uuid.UUID | None]
