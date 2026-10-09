"""The commission ledger: accrual, reversal, approval and holds (T-120, T-121; REQ-COMM-002–004,
REQ-COMM-006, REQ-ONB-009, design §11.2, §15.10).

* Accrual consumes ``partner.referral.payment`` / ``.renewal`` (emitted by the funnel after it has
  updated the referral). Organisations that are not ACTIVE accrue nothing (REQ-ONB-009). Every
  entry is inserted with ``ON CONFLICT DO NOTHING`` on (source event, plan, version, line, type),
  so redelivering or replaying an event never creates a second row.
* A refund reverses each entry of that payment: a PENDING, APPROVED or ON_HOLD entry becomes
  REVERSED and gains a negative REVERSAL entry; a PAID entry is left alone and gains a negative
  ADJUSTMENT, netted from the next payout (P2). Amounts are never edited.
* Entries of a flagged referral start ON_HOLD for review (REQ-REF-005).
* A daily job approves PENDING entries whose hold has passed. Finance can hold, release or
  approve one entry through the admin API; every transition is audited.
"""

from __future__ import annotations

import hashlib
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit.writer import ActorType, AuditEntry, AuditWriter, RequestMeta, Result
from app.core import events, telemetry
from app.core.clock import utcnow
from app.core.consumer import Consumer
from app.core.db import use_org, use_system
from app.core.errors import DomainError, ErrorCode
from app.core.events import Event
from app.core.ids import uuid7
from app.core.logging import get_logger
from app.modules.commissions import engine
from app.modules.commissions.models import (
    Commission,
    CommissionPlan,
    EntryStatus,
    EntryType,
    Source,
)
from app.modules.commissions.plans import resolve_plan
from app.modules.organisations.models import Organisation, OrgStatus
from app.modules.referrals.models import Referral

log = get_logger(__name__)
APPROVE_JOB = "commissions.approve_due"
TIER_BASES = ("PAID_REFERRALS_CALENDAR_QUARTER", "PAID_REFERRALS_CALENDAR_MONTH")
S = EntryStatus

# Allowed status moves (design §15.10). REVERSED and PAID entries never move again here.
HOLDABLE = (S.PENDING, S.APPROVED)
APPROVABLE = (S.PENDING, S.ON_HOLD)


def _facts(event: Event, source_type: str) -> engine.PaymentFacts:
    d = event.data
    return engine.PaymentFacts(
        source_type=source_type,
        source_ref=d["source_ref"],
        occurred_at=datetime.fromisoformat(d["occurred_at"]),
        plan_code=d.get("plan_code"),
        campaign_code=d.get("campaign_code"),
        gross_minor=int(d["gross_minor"]),
        tax_minor=int(d["tax_minor"]),
    )


async def _paid_counts(s: AsyncSession, org_id: uuid.UUID, at: datetime) -> dict[str, int]:
    out: dict[str, int] = {}
    for basis in TIER_BASES:
        out[basis] = int(
            (
                await s.execute(
                    select(func.count())
                    .select_from(Referral)
                    .where(
                        Referral.org_id == org_id,
                        Referral.first_paid_at >= engine.period_start(at, basis),
                        Referral.first_paid_at <= at,
                    )
                )
            ).scalar_one()
        )
    return out


class CommissionService:
    def __init__(self, audit: AuditWriter) -> None:
        self.audit = audit

    # ---------------------------------------------------------------- accrual (T-120)

    async def accrue(self, s: AsyncSession, event: Event) -> list[Commission]:
        source_type = Source.PAID if event.type.endswith(".payment") else Source.RENEWED
        org_id = event.org_id
        if org_id is None:
            return []
        status = (await s.execute(select(Organisation.status).where(Organisation.id == org_id))).scalar_one()
        if status != OrgStatus.ACTIVE:
            await self._audit(s, org_id, "commission.skipped", None, reason="ORG_NOT_ACTIVE")
            return []
        referral = (
            await s.execute(select(Referral).where(Referral.id == uuid.UUID(event.data["referral_id"])))
        ).scalar_one()
        facts = _facts(event, source_type)
        plan = await resolve_plan(s, org_id, facts.campaign_code, facts.occurred_at)
        if plan is None:
            log.warning("commission_no_plan", org_id=str(org_id))
            return []
        lines = engine.compute(
            plan_id=str(plan.id),
            plan_version=plan.version,
            rules=plan.rules,
            facts=facts,
            attributed_at=referral.attributed_at,
            paid_referrals_in_period=await _paid_counts(s, org_id, facts.occurred_at),
        )
        held = referral.flagged_reason is not None
        created: list[Commission] = []
        for line in lines:
            entry_id = await self._insert(
                s,
                org_id=org_id,
                referral_id=referral.id,
                source_event_id=uuid.UUID(event.data["source_event_id"]),
                source_type=source_type,
                source_ref=facts.source_ref,
                occurred_at=facts.occurred_at,
                plan_id=plan.id,
                plan_version=plan.version,
                line_id=line.line_id,
                entry_type=EntryType.ACCRUAL,
                amount_minor=line.amount_minor,
                basis_minor=line.basis_minor,
                status=S.ON_HOLD if held else S.PENDING,
                held_from=S.PENDING if held else None,
                hold_reason=referral.flagged_reason if held else None,
                hold_until=engine.hold_until(facts.occurred_at, plan.rules),
                inputs_hash=line.inputs_hash,
            )
            if entry_id is not None:
                created.append(await self._accrued(s, entry_id))
        return created

    async def _insert(self, s: AsyncSession, **values: Any) -> uuid.UUID | None:
        return (
            await s.execute(
                insert(Commission)
                .values(id=uuid7(), currency="INR", **values)
                .on_conflict_do_nothing(constraint="uq_pc_idempotency")
                .returning(Commission.id)
            )
        ).scalar_one_or_none()

    async def _accrued(self, s: AsyncSession, entry_id: uuid.UUID) -> Commission:
        entry = (await s.execute(select(Commission).where(Commission.id == entry_id))).scalar_one()
        await self._audit(
            s,
            entry.org_id,
            "commission.accrued",
            entry.id,
            entry_type=entry.entry_type,
            amount_minor=entry.amount_minor,
            plan_version=entry.plan_version,
            line_id=entry.line_id,
        )
        await events.emit(
            s,
            "partner.commission.accrued",
            aggregate_type="commission",
            aggregate_id=entry.id,
            org_id=entry.org_id,
            data={
                "commission_id": str(entry.id),
                "referral_id": str(entry.referral_id),
                "entry_type": entry.entry_type,
                "status": entry.status,
                "amount_minor": entry.amount_minor,
            },
        )
        return entry

    # ---------------------------------------------------------------- refunds (T-121)

    async def reverse(self, s: AsyncSession, event: Event) -> list[Commission]:
        org_id = event.org_id
        if org_id is None:
            return []
        referral_id = uuid.UUID(event.data["referral_id"])
        originals = (
            await s.execute(
                select(Commission)
                .where(
                    Commission.referral_id == referral_id,
                    Commission.source_ref == event.data["source_ref"],
                    Commission.entry_type == EntryType.ACCRUAL,
                )
                .order_by(Commission.id)
                .with_for_update()
            )
        ).scalars()
        refund_id = uuid.UUID(event.data["source_event_id"])
        now = utcnow()
        out: list[Commission] = []
        for original in originals:
            paid = original.status == S.PAID
            if not paid and original.status not in S.REVERSIBLE:
                continue  # already reversed
            entry_id = await self._insert(
                s,
                org_id=org_id,
                referral_id=referral_id,
                source_event_id=refund_id,
                source_type=Source.REFUNDED,
                source_ref=original.source_ref,
                occurred_at=datetime.fromisoformat(event.data["occurred_at"]),
                plan_id=original.plan_id,
                plan_version=original.plan_version,
                line_id=original.line_id,
                entry_type=EntryType.ADJUSTMENT if paid else EntryType.REVERSAL,
                amount_minor=-original.amount_minor,
                basis_minor=original.basis_minor,
                status=S.PENDING if paid else S.REVERSED,
                hold_until=now,
                reverses_id=original.id,
                inputs_hash=hashlib.sha256(f"{original.inputs_hash}:{refund_id}".encode()).hexdigest(),
            )
            if entry_id is None:
                continue  # this refund was already applied
            if not paid:
                original.status = S.REVERSED
                original.held_from = None
                original.hold_reason = None
                original.updated_at = now
                await s.flush()
            out.append(await self._accrued(s, entry_id))
            await events.emit(
                s,
                "partner.commission.reversed",
                aggregate_type="commission",
                aggregate_id=original.id,
                org_id=org_id,
                data={"commission_id": str(original.id), "reversal_id": str(entry_id)},
            )
        return out

    # ---------------------------------------------------------------- approval (T-121)

    async def approve_due(self, s: AsyncSession, now: datetime | None = None) -> int:
        now = now or utcnow()
        await use_system(s)
        due = list(
            (
                await s.execute(
                    select(Commission.id, Commission.org_id)
                    .where(Commission.status == S.PENDING, Commission.hold_until <= now)
                    .order_by(Commission.org_id, Commission.id)
                    .limit(5000)
                )
            ).tuples()
        )
        current: uuid.UUID | None = None
        for entry_id, org_id in due:
            if org_id != current:
                await use_org(s, org_id)
                current = org_id
            entry = (
                await s.execute(select(Commission).where(Commission.id == entry_id).with_for_update())
            ).scalar_one()
            if entry.status == S.PENDING:  # re-checked under the lock
                await self._approve(s, entry, ActorType.SYSTEM, None, RequestMeta(), now=now)
        return len(due)

    async def _approve(
        self,
        s: AsyncSession,
        entry: Commission,
        actor_type: str,
        actor: Any,
        meta: RequestMeta,
        *,
        now: datetime | None = None,
    ) -> None:
        entry.status = S.APPROVED
        entry.approved_at = now or utcnow()
        entry.held_from = None
        entry.hold_reason = None
        entry.updated_at = entry.approved_at
        await s.flush()
        await self._audit(s, entry.org_id, "commission.approved", entry.id, actor=actor, meta=meta)
        await events.emit(
            s,
            "partner.commission.approved",
            aggregate_type="commission",
            aggregate_id=entry.id,
            org_id=entry.org_id,
            data={"commission_id": str(entry.id), "actor_type": actor_type},
        )

    # ---------------------------------------------------------------- admin actions (T-121)

    async def admin_transition(
        self, s: AsyncSession, entry: Commission, action: str, admin: Any, reason: str | None
    ) -> Commission:
        """``admin`` is the AdminContext; ``action`` is hold | release | approve."""
        if action == "hold":
            if entry.status not in HOLDABLE:
                raise DomainError(ErrorCode.CONFLICT_STATE)
            entry.held_from, entry.status = entry.status, S.ON_HOLD
            entry.hold_reason = reason or "FINANCE_REVIEW"
            entry.updated_at = utcnow()
            await s.flush()
            await self._audit(
                s, entry.org_id, "commission.held", entry.id, actor=admin, reason=entry.hold_reason
            )
            await events.emit(
                s,
                "partner.commission.held",
                aggregate_type="commission",
                aggregate_id=entry.id,
                org_id=entry.org_id,
                data={"commission_id": str(entry.id), "reason_code": entry.hold_reason},
            )
        elif action == "release":
            if entry.status != S.ON_HOLD or entry.held_from is None:
                raise DomainError(ErrorCode.CONFLICT_STATE)
            entry.status, entry.held_from, entry.hold_reason = entry.held_from, None, None
            entry.updated_at = utcnow()
            await s.flush()
            await self._audit(s, entry.org_id, "commission.released", entry.id, actor=admin)
            await events.emit(
                s,
                "partner.commission.released",
                aggregate_type="commission",
                aggregate_id=entry.id,
                org_id=entry.org_id,
                data={"commission_id": str(entry.id), "status": entry.status},
            )
        elif action == "approve":
            if entry.status not in APPROVABLE:
                raise DomainError(ErrorCode.CONFLICT_STATE)
            await self._approve(s, entry, ActorType.ADMIN, admin, admin.meta)
        else:  # pragma: no cover - the router only routes the three actions
            raise ValueError(action)
        return entry

    async def _audit(
        self,
        s: AsyncSession,
        org_id: uuid.UUID,
        event: str,
        entry_id: uuid.UUID | None,
        *,
        actor: Any = None,
        meta: RequestMeta | None = None,
        reason: str | None = None,
        **details: Any,
    ) -> None:
        is_admin = actor is not None and hasattr(actor, "admin_id")
        await self.audit.record(
            s,
            AuditEntry(
                event,
                event.split(".", 1)[1],
                Result.ALLOWED,
                ActorType.ADMIN if is_admin else ActorType.SYSTEM,
                actor_id=actor.admin_id if is_admin else None,
                actor_roles=actor.roles if is_admin else None,
                org_id=org_id,
                object_type="commission",
                object_id=entry_id,
                reason_code=reason,
                details=details,
            ),
            (actor.meta if is_admin else meta) or RequestMeta(),
        )

    # ---------------------------------------------------------------- consumers

    def consumers(self) -> list[Consumer]:
        async def on_referral(event: Event, s: AsyncSession) -> None:
            if event.type not in (
                "partner.referral.payment",
                "partner.referral.renewal",
                "partner.referral.refund",
            ):
                return
            try:
                if event.type == "partner.referral.refund":
                    await self.reverse(s, event)
                else:
                    await self.accrue(s, event)
            except Exception:
                telemetry.instruments.commission_failures.add(1, {"event_type": event.type})
                raise

        async def on_job(event: Event, s: AsyncSession) -> None:
            if event.data.get("job") == APPROVE_JOB:
                await self.approve_due(s)

        return [
            Consumer("commissions.ledger", "partner.referral.*", on_referral),
            Consumer("commissions.approve_job", "system.job.due", on_job),
        ]


async def plan_labels(s: AsyncSession, plan_ids: set[uuid.UUID]) -> dict[uuid.UUID, str]:
    if not plan_ids:
        return {}
    return dict(
        (
            await s.execute(
                select(CommissionPlan.id, CommissionPlan.code).where(CommissionPlan.id.in_(plan_ids))
            )
        )
        .tuples()
        .all()
    )
