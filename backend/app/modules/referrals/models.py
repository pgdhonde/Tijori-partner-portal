"""Referral codes, events, attributions and attribution rules (T-115 – T-118, design §12.5)."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import BigInteger, Boolean, Date, ForeignKey, Integer, SmallInteger, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.models_base import Base, OrgScoped, Timestamps, UUIDv7PK, Versioned


class CodeKind:
    DEFAULT = "DEFAULT"
    CAMPAIGN = "CAMPAIGN"
    USER = "USER"


class Stage:
    """Funnel stages a referral moves through, in order; a referral never moves back."""

    SIGNUP = "SIGNUP"
    ACTIVATION = "ACTIVATION"
    SUBSCRIPTION = "SUBSCRIPTION"
    PAYMENT = "PAYMENT"
    RENEWAL = "RENEWAL"
    ORDER = (SIGNUP, ACTIVATION, SUBSCRIPTION, PAYMENT, RENEWAL)

    @classmethod
    def rank(cls, stage: str) -> int:
        return cls.ORDER.index(stage)


class EventType:
    CLICK = "CLICK"
    LEAD = "LEAD"
    REFUND = "REFUND"
    COMMISSION = "COMMISSION"


class ReferralCode(UUIDv7PK, OrgScoped, Timestamps, Versioned, Base):
    __tablename__ = "partner_referral_codes"

    code: Mapped[str] = mapped_column(Text, unique=True)
    kind: Mapped[str] = mapped_column(Text)
    campaign_code: Mapped[str | None] = mapped_column(Text)
    owner_user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("partner_users.id"))
    label: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, default="ACTIVE")
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("partner_users.id"))


class ReferralEvent(Base):
    """Append-only, monthly partitioned. Clicks carry the edge's salted visitor hash only."""

    __tablename__ = "partner_referral_events"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    occurred_at: Mapped[datetime] = mapped_column(primary_key=True)
    org_id: Mapped[uuid.UUID]
    code_id: Mapped[uuid.UUID]
    referral_id: Mapped[uuid.UUID | None]
    type: Mapped[str] = mapped_column(Text)
    visitor_hash: Mapped[str | None] = mapped_column(Text)
    bot_score: Mapped[int | None] = mapped_column(SmallInteger)
    campaign_code: Mapped[str | None] = mapped_column(Text)
    source_event_id: Mapped[uuid.UUID | None]
    net_minor: Mapped[int | None] = mapped_column(BigInteger)


class AttributionRule(Base):
    __tablename__ = "partner_attribution_rules"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    version: Mapped[int] = mapped_column(Integer, unique=True)
    rule: Mapped[dict[str, Any]] = mapped_column(JSONB)
    effective_from: Mapped[datetime]
    status: Mapped[str] = mapped_column(Text, default="ACTIVE")
    created_at: Mapped[datetime]
    created_by_admin: Mapped[uuid.UUID | None]


class Referral(UUIDv7PK, OrgScoped, Timestamps, Versioned, Base):
    """One customer's locked attribution to one organisation's code (REQ-REF-003)."""

    __tablename__ = "partner_referrals"

    code_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("partner_referral_codes.id"))
    click_id: Mapped[uuid.UUID | None]
    customer_id: Mapped[uuid.UUID]
    family_id: Mapped[uuid.UUID | None]
    stage: Mapped[str] = mapped_column(Text)
    attribution_rule_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("partner_attribution_rules.id"))
    attribution_rule_version: Mapped[int] = mapped_column(Integer)
    attribution_inputs: Mapped[dict[str, Any]] = mapped_column(JSONB)
    attributed_at: Mapped[datetime]
    locked: Mapped[bool] = mapped_column(Boolean, default=True)
    flagged_reason: Mapped[str | None] = mapped_column(Text)
    plan_code: Mapped[str | None] = mapped_column(Text)
    first_paid_at: Mapped[datetime | None]


class ReferralClickDaily(Base):
    """Daily click counts per code, kept after raw clicks are purged (T-129, design §18.4)."""

    __tablename__ = "partner_referral_click_daily"

    code_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("partner_referral_codes.id"), primary_key=True)
    day: Mapped[date] = mapped_column(Date, primary_key=True)
    org_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("partner_organisations.id"))
    clicks: Mapped[int] = mapped_column(Integer)
