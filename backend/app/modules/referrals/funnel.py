"""Referral funnel stages (T-118; REQ-REF-002, REQ-REF-006, design §11.1).

Core events about an attributed customer move its referral along
``SIGNUP → ACTIVATION → SUBSCRIPTION → PAYMENT → RENEWAL``. The stage only ever moves forward
(events are not ordered), but every event is recorded, so the funnel counts what happened.

Payment, renewal and refund events are re-emitted as ``partner.referral.payment`` / ``.renewal``
/ ``.refund`` with the payment facts the commission engine needs. Doing it here, after the
referral is updated, means the engine always sees the referral's stage and first-payment date
for that payment.

Core payloads are checked before use: anything malformed is ignored and logged, never trusted.
"""

from __future__ import annotations

import re
import uuid
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import events
from app.core.consumer import Consumer
from app.core.db import use_org, use_system
from app.core.events import Event
from app.core.ids import uuid7
from app.core.logging import get_logger
from app.modules.referrals.models import EventType, Referral, ReferralCode, ReferralEvent, Stage

log = get_logger(__name__)

STAGE_OF = {
    "core.customer.email_verified": Stage.ACTIVATION,
    "core.subscription.activated": Stage.SUBSCRIPTION,
    "core.subscription.paid": Stage.PAYMENT,
    "core.subscription.renewed": Stage.RENEWAL,
}
REFUNDED = "core.subscription.refunded"  # recorded, but never moves the stage
PLAN_RE = re.compile(r"^[A-Z][A-Z0-9_]{1,40}$")
REF_RE = re.compile(r"^[A-Za-z0-9_-]{1,80}$")
MAX_MINOR = 10_000_000_000


class CoreEventError(ValueError):
    pass


def payment_facts(data: dict[str, Any]) -> dict[str, Any]:
    """The checked payment fields of a core subscription event (integers in paise)."""
    gross, tax = data.get("gross_minor"), data.get("tax_minor", 0)
    ref = data.get("payment_id")
    plan = data.get("plan_code")
    if type(gross) is not int or type(tax) is not int or not 0 <= tax <= gross <= MAX_MINOR:
        raise CoreEventError("amounts")
    if not isinstance(ref, str) or not REF_RE.match(ref):
        raise CoreEventError("payment_id")
    if plan is not None and (not isinstance(plan, str) or not PLAN_RE.match(plan)):
        raise CoreEventError("plan_code")
    if data.get("currency", "INR") != "INR":
        raise CoreEventError("currency")
    return {"gross_minor": gross, "tax_minor": tax, "source_ref": ref, "plan_code": plan, "currency": "INR"}


async def referral_of(s: AsyncSession, customer_id: uuid.UUID) -> Referral | None:
    """The customer's locked referral, from any organisation (system read), in its tenant."""
    await use_system(s)
    row = (
        await s.execute(
            select(Referral.id, Referral.org_id).where(Referral.customer_id == customer_id, Referral.locked)
        )
    ).first()
    if row is None:
        return None
    await use_org(s, row.org_id)
    return (
        await s.execute(select(Referral).where(Referral.id == row.id).with_for_update())
    ).scalar_one_or_none()


class FunnelService:
    async def on_core(self, s: AsyncSession, event: Event) -> None:
        refund = event.type == REFUNDED
        stage = STAGE_OF.get(event.type)
        if stage is None and not refund:
            return
        try:
            customer_id = uuid.UUID(str(event.data["customer_id"]))
            facts = payment_facts(event.data) if refund or stage in (Stage.PAYMENT, Stage.RENEWAL) else None
        except (KeyError, ValueError) as exc:
            log.warning("core_event_rejected", event_type=event.type, reason=str(exc))
            return
        referral = await referral_of(s, customer_id)
        if referral is None:
            return  # not a referred customer
        plan = event.data.get("plan_code")
        if stage is not None and Stage.rank(stage) > Stage.rank(referral.stage):
            referral.stage = stage
        if not refund and isinstance(plan, str) and PLAN_RE.match(plan):
            referral.plan_code = plan
        if stage == Stage.PAYMENT and referral.first_paid_at is None:
            referral.first_paid_at = event.occurred_at
        campaign = (
            await s.execute(select(ReferralCode.campaign_code).where(ReferralCode.id == referral.code_id))
        ).scalar_one() or referral.attribution_inputs.get("campaign_code")
        net = None
        if facts is not None:
            net = facts["gross_minor"] - facts["tax_minor"]
            net = -net if refund else net
        s.add(
            ReferralEvent(
                id=uuid7(),
                occurred_at=event.occurred_at,
                org_id=referral.org_id,
                code_id=referral.code_id,
                referral_id=referral.id,
                type=EventType.REFUND if refund else stage,
                campaign_code=campaign,
                source_event_id=event.id,
                net_minor=net,
            )
        )
        await s.flush()
        data: dict[str, Any] = {"referral_id": str(referral.id)}
        if stage == Stage.SUBSCRIPTION:
            data["plan_code"] = referral.plan_code
        elif facts is not None:
            data |= {
                "source_event_id": str(event.id),
                "occurred_at": event.occurred_at.isoformat(),
                "campaign_code": campaign,
                **facts,
            }
        await events.emit(
            s,
            "partner.referral.refund" if refund else f"partner.referral.{(stage or '').lower()}",
            aggregate_type="referral",
            aggregate_id=referral.id,
            org_id=referral.org_id,
            data=data,
        )

    def consumer(self) -> Consumer:
        async def handle(event: Event, s: AsyncSession) -> None:
            await self.on_core(s, event)

        # core.# rather than two patterns: one queue, and STAGE_OF filters the types.
        return Consumer("referrals.funnel", "core.#", handle)


async def funnel_counts(s: AsyncSession, org_id: uuid.UUID, where: list[Any]) -> dict[str, int]:
    """Event counts per type for the organisation (inside the caller's filters)."""
    rows = (
        await s.execute(
            select(
                ReferralEvent.type,
                func.count(func.distinct(func.coalesce(ReferralEvent.referral_id, ReferralEvent.id))),
            )
            .where(ReferralEvent.org_id == org_id, *where)
            .group_by(ReferralEvent.type)
        )
    ).tuples()
    return {t: int(n) for t, n in rows}
