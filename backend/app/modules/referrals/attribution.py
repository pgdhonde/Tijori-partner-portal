"""Signup attribution (T-117; REQ-REF-003, REQ-REF-005, PRIN-09, design §11.1).

``core.customer.signed_up`` carries the ``tj_ref`` attribution token (if the visitor had one),
and SHA-256 hashes of the customer's normalised email and phone. Never the email or phone itself:
self-referral is checked by hashing the organisation's partner users the same way.

The rule in force at signup decides; the default is the last valid touch within 90 days. A
touch is valid when the token verifies, the click is inside the window, and the code and its
organisation are active. The attribution is then locked for that customer across every
organisation: the partial unique index makes a second lock impossible, whichever worker wins.
Every decision stores its inputs, so it can be explained and replayed from the row alone.

Suspicious patterns are flagged, not dropped: the attribution stands, and its commissions start
ON_HOLD for Tijori finance to review (REQ-REF-005).
"""

from __future__ import annotations

import hashlib
import re
import uuid
from datetime import datetime, timedelta
from typing import Any

from jsonschema import Draft202012Validator
from jsonschema.exceptions import ValidationError
from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit.writer import ActorType, AuditEntry, AuditWriter, RequestMeta, Result
from app.core import events
from app.core.consumer import Consumer
from app.core.db import use_org
from app.core.events import Event
from app.core.ids import uuid7
from app.core.logging import get_logger
from app.modules.organisations.models import Organisation, OrgStatus
from app.modules.referrals.clicks import AttributionTokens, Touch
from app.modules.referrals.models import AttributionRule, Referral, ReferralCode, ReferralEvent, Stage
from app.modules.team.models import PartnerUser

log = get_logger(__name__)
CLOCK_SKEW = timedelta(minutes=5)  # a click may be stamped slightly after the core's signup time
HASH_RE = re.compile(r"^[0-9a-f]{64}$")

RULE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["model", "window_days", "require_active_org", "max_signups_per_click", "velocity"],
    "properties": {
        "model": {"const": "LAST_VALID_TOUCH"},
        "window_days": {"type": "integer", "minimum": 1, "maximum": 365},
        "require_active_org": {"type": "boolean"},
        "max_signups_per_click": {"type": "integer", "minimum": 1, "maximum": 100},
        "velocity": {
            "type": "object",
            "additionalProperties": False,
            "required": ["window_hours", "max_signups_per_code"],
            "properties": {
                "window_hours": {"type": "integer", "minimum": 1, "maximum": 720},
                "max_signups_per_code": {"type": "integer", "minimum": 1, "maximum": 100_000},
            },
        },
    },
}


class RuleError(ValueError):
    pass


def validate_rule(rule: dict[str, Any]) -> None:
    try:
        Draft202012Validator(RULE_SCHEMA).validate(rule)
    except ValidationError as exc:
        raise RuleError(exc.message) from None


def identifier_hash(value: str | None, *, phone: bool = False) -> str | None:
    """SHA-256 of a normalised email (trimmed, lower case) or phone (its last 10 digits)."""
    if not value:
        return None
    norm = re.sub(r"\D", "", value)[-10:] if phone else value.strip().lower()
    return hashlib.sha256(norm.encode()).hexdigest() if norm else None


async def rule_at(s: AsyncSession, at: datetime) -> AttributionRule:
    rule = (
        await s.execute(
            select(AttributionRule)
            .where(AttributionRule.status == "ACTIVE", AttributionRule.effective_from <= at)
            .order_by(AttributionRule.version.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if rule is None:  # seeded by migration 0015
        raise RuntimeError("no attribution rule in force")
    return rule


class AttributionService:
    def __init__(self, tokens: AttributionTokens | None, audit: AuditWriter) -> None:
        self.tokens = tokens
        self.audit = audit

    async def _self_referral(self, s: AsyncSession, org_id: uuid.UUID, data: dict[str, Any]) -> bool:
        email_hash, phone_hash = data.get("email_hash"), data.get("phone_hash")
        wanted = {h for h in (email_hash, phone_hash) if isinstance(h, str) and HASH_RE.match(h)}
        if not wanted:
            return False
        for email, phone in (
            await s.execute(select(PartnerUser.email, PartnerUser.phone).where(PartnerUser.org_id == org_id))
        ).tuples():
            if wanted & {identifier_hash(email), identifier_hash(phone, phone=True)}:
                return True
        return False

    async def _validity(
        self, s: AsyncSession, touch: Touch, signup_at: datetime, rule: dict[str, Any]
    ) -> str | None:
        """None if the touch is valid under the rule, else why not."""
        if touch.clicked_at > signup_at + CLOCK_SKEW:
            return "CLICK_AFTER_SIGNUP"
        if signup_at - touch.clicked_at > timedelta(days=int(rule["window_days"])):
            return "OUTSIDE_WINDOW"
        code = (
            await s.execute(select(ReferralCode.status).where(ReferralCode.id == touch.code_id))
        ).scalar_one_or_none()
        if code != "ACTIVE":
            return "CODE_INACTIVE"
        if rule["require_active_org"]:
            status = (
                await s.execute(select(Organisation.status).where(Organisation.id == touch.org_id))
            ).scalar_one_or_none()
            if status != OrgStatus.ACTIVE:
                return "ORG_INACTIVE"
        return None

    async def _flags(
        self, s: AsyncSession, touch: Touch, signup_at: datetime, rule: dict[str, Any]
    ) -> list[str]:
        flags: list[str] = []
        per_click = (
            await s.execute(
                select(func.count()).select_from(Referral).where(Referral.click_id == touch.click_id)
            )
        ).scalar_one()
        if per_click >= int(rule["max_signups_per_click"]):
            flags.append("TOKEN_REUSE")
        velocity = rule["velocity"]
        recent = (
            await s.execute(
                select(func.count())
                .select_from(Referral)
                .where(
                    Referral.code_id == touch.code_id,
                    Referral.attributed_at > signup_at - timedelta(hours=int(velocity["window_hours"])),
                )
            )
        ).scalar_one()
        if recent >= int(velocity["max_signups_per_code"]):
            flags.append("VELOCITY")
        return flags

    async def on_signup(self, s: AsyncSession, event: Event) -> Referral | None:
        data = event.data
        token = data.get("ref_token")
        if not token or self.tokens is None:
            return None
        touch = self.tokens.verify(str(token))
        if touch is None:
            log.warning("referral_token_invalid", event_id=str(event.id))
            return None
        customer_id = uuid.UUID(str(data["customer_id"]))
        family_id = uuid.UUID(str(data["family_id"])) if data.get("family_id") else None
        signup_at = event.occurred_at
        await use_org(s, touch.org_id)
        rule_row = await rule_at(s, signup_at)
        rule = rule_row.rule
        inputs: dict[str, Any] = {
            "rule_version": rule_row.version,
            "click_id": str(touch.click_id),
            "clicked_at": touch.clicked_at.isoformat(),
            "signup_at": signup_at.isoformat(),
            "window_days": rule["window_days"],
            "campaign_code": touch.campaign_code,
        }
        invalid = await self._validity(s, touch, signup_at, rule)
        if invalid is None and await self._self_referral(s, touch.org_id, data):
            invalid = "SELF_REFERRAL"
        if invalid is not None:
            await self._audit(
                s, touch.org_id, "referral.attribution_rejected", None, reason=invalid, inputs=inputs
            )
            return None
        flags = await self._flags(s, touch, signup_at, rule)
        inputs["flags"] = flags
        referral_id = uuid7()
        inserted = (
            await s.execute(
                insert(Referral)
                .values(
                    id=referral_id,
                    org_id=touch.org_id,
                    code_id=touch.code_id,
                    click_id=touch.click_id,
                    customer_id=customer_id,
                    family_id=family_id,
                    stage=Stage.SIGNUP,
                    attribution_rule_id=rule_row.id,
                    attribution_rule_version=rule_row.version,
                    attribution_inputs=inputs,
                    attributed_at=signup_at,
                    locked=True,
                    flagged_reason=flags[0] if flags else None,
                    version=1,
                )
                .on_conflict_do_nothing(index_elements=["customer_id"], index_where=text("locked"))
                .returning(Referral.id)
            )
        ).scalar_one_or_none()
        if inserted is None:
            return None  # already attributed (to this or another organisation): the lock holds
        s.add(
            ReferralEvent(
                id=uuid7(),
                occurred_at=signup_at,
                org_id=touch.org_id,
                code_id=touch.code_id,
                referral_id=referral_id,
                type=Stage.SIGNUP,
                campaign_code=touch.campaign_code,
                source_event_id=event.id,
            )
        )
        await s.flush()
        await self._audit(s, touch.org_id, "referral.attributed", referral_id, inputs=inputs)
        await events.emit(
            s,
            "partner.referral.signup",
            aggregate_type="referral",
            aggregate_id=referral_id,
            org_id=touch.org_id,
            data={"referral_id": str(referral_id), "code_id": str(touch.code_id), "flagged": bool(flags)},
        )
        return (await s.execute(select(Referral).where(Referral.id == referral_id))).scalar_one()

    async def _audit(
        self, s: AsyncSession, org_id: uuid.UUID, event: str, referral_id: uuid.UUID | None, **details: Any
    ) -> None:
        await self.audit.record(
            s,
            AuditEntry(
                event,
                "attribute",
                Result.ALLOWED if referral_id else Result.DENIED,
                ActorType.SYSTEM,
                org_id=org_id,
                object_type="referral",
                object_id=referral_id,
                reason_code=details.get("reason"),
                details=details,
            ),
            RequestMeta(),
        )

    def consumer(self) -> Consumer:
        async def handle(event: Event, s: AsyncSession) -> None:
            if event.type == "core.customer.signed_up":
                await self.on_signup(s, event)

        return Consumer("referrals.attribution", "core.customer.signed_up", handle)
