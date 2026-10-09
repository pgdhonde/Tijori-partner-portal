"""Commission plans, assignments and the ledger (T-119 – T-121, design §11.2, §15.10)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, ForeignKey, Integer, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.models_base import Base, Timestamps, UUIDv7PK


class PlanStatus:
    DRAFT = "DRAFT"
    PUBLISHED = "PUBLISHED"
    RETIRED = "RETIRED"


class EntryType:
    ACCRUAL = "ACCRUAL"
    REVERSAL = "REVERSAL"
    ADJUSTMENT = "ADJUSTMENT"


class EntryStatus:
    PENDING = "PENDING"
    APPROVED = "APPROVED"
    ON_HOLD = "ON_HOLD"
    REVERSED = "REVERSED"
    PAID = "PAID"
    REVERSIBLE = (PENDING, APPROVED, ON_HOLD)


class Source:
    PAID = "SUBSCRIPTION_PAID"
    RENEWED = "SUBSCRIPTION_RENEWED"
    REFUNDED = "SUBSCRIPTION_REFUNDED"


class CommissionPlan(Base):
    """A plan version. Published rules never change (a database trigger refuses it)."""

    __tablename__ = "partner_commission_plans"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(Text)
    version: Mapped[int] = mapped_column(Integer)
    name: Mapped[str] = mapped_column(Text)
    rules: Mapped[dict[str, Any]] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(Text, default=PlanStatus.DRAFT)
    published_at: Mapped[datetime | None]
    created_at: Mapped[datetime]
    created_by_admin: Mapped[uuid.UUID | None]


class PlanAssignment(Base):
    """Which plan applies, by organisation, tier or campaign, over a period (precedence in plans.py)."""

    __tablename__ = "partner_commission_plan_assignments"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    plan_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("partner_commission_plans.id"))
    org_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("partner_organisations.id"))
    tier_code: Mapped[str | None] = mapped_column(Text)
    campaign_code: Mapped[str | None] = mapped_column(Text)
    effective_from: Mapped[datetime]
    effective_to: Mapped[datetime | None]
    created_at: Mapped[datetime]
    created_by_admin: Mapped[uuid.UUID | None]


class Commission(UUIDv7PK, Timestamps, Base):
    """A ledger entry. Amounts are integer paise and never change; only status columns move."""

    __tablename__ = "partner_commissions"

    org_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("partner_organisations.id"))
    referral_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("partner_referrals.id"))
    source_event_id: Mapped[uuid.UUID]
    source_type: Mapped[str] = mapped_column(Text)
    source_ref: Mapped[str] = mapped_column(Text)
    occurred_at: Mapped[datetime]
    plan_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("partner_commission_plans.id"))
    plan_version: Mapped[int] = mapped_column(Integer)
    line_id: Mapped[str] = mapped_column(Text)
    entry_type: Mapped[str] = mapped_column(Text)
    amount_minor: Mapped[int] = mapped_column(BigInteger)
    basis_minor: Mapped[int] = mapped_column(BigInteger)
    currency: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text)
    hold_until: Mapped[datetime]
    held_from: Mapped[str | None] = mapped_column(Text)
    hold_reason: Mapped[str | None] = mapped_column(Text)
    approved_at: Mapped[datetime | None]
    reverses_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("partner_commissions.id"))
    payout_item_id: Mapped[uuid.UUID | None]
    inputs_hash: Mapped[str] = mapped_column(Text)
