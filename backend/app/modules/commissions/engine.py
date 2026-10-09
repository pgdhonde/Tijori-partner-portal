"""Commission computation (T-120; REQ-COMM-002, REQ-COMM-003, REQ-COMM-006, design §11.2).

``compute`` is a pure function of the event's payment facts, the referral, the plan and one
count read from the ledger's own history (paid referrals in the period up to the event). The
same inputs always give the same lines, and each line's inputs are hashed into the entry so a
recomputation can be checked against it.

Arithmetic is integer paise throughout. A rate is applied as ``basis × rate_bps / 10 000``,
rounded half-even to the paisa. Lines whose amount is zero create no entry.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from app.modules.commissions import cel_eval
from app.modules.commissions.plans import compiled

# Calendar periods follow Indian dates. India has had no daylight saving since 1945, so a fixed
# offset is exact and needs no time-zone database.
IST = timezone(timedelta(hours=5, minutes=30), "IST")


@dataclass(frozen=True)
class PaymentFacts:
    source_type: str  # SUBSCRIPTION_PAID | SUBSCRIPTION_RENEWED
    source_ref: str
    occurred_at: datetime
    plan_code: str | None
    campaign_code: str | None
    gross_minor: int
    tax_minor: int

    @property
    def net_minor(self) -> int:
        return self.gross_minor - self.tax_minor


@dataclass(frozen=True)
class LineResult:
    line_id: str
    amount_minor: int
    basis_minor: int
    inputs_hash: str


def apply_rate(basis: int, rate_bps: int) -> int:
    """``basis × rate / 10 000``, rounded half-even, in integers only."""
    q, r = divmod(basis * rate_bps, 10_000)
    if 2 * r > 10_000 or (2 * r == 10_000 and q % 2 == 1):
        q += 1
    return q


def add_months(at: datetime, months: int) -> datetime:
    month = at.month - 1 + months
    year, month = at.year + month // 12, month % 12 + 1
    days = [31, 29 if year % 4 == 0 and (year % 100 != 0 or year % 400 == 0) else 28, 31, 30, 31, 30,
            31, 31, 30, 31, 30, 31]  # fmt: skip
    return at.replace(year=year, month=month, day=min(at.day, days[month - 1]))


def months_between(start: datetime, end: datetime) -> int:
    months = (end.year - start.year) * 12 + (end.month - start.month)
    if add_months(start, months) > end:
        months -= 1
    return max(0, months)


def period_start(at: datetime, basis: str) -> datetime:
    local = at.astimezone(IST)
    month = local.month if basis.endswith("MONTH") else 3 * ((local.month - 1) // 3) + 1
    return local.replace(month=month, day=1, hour=0, minute=0, second=0, microsecond=0)


def in_window(line: dict[str, Any], attributed_at: datetime, at: datetime) -> bool:
    window = line.get("window") or {"type": "LIFETIME"}
    if window["type"] == "FIRST_YEAR_FROM_SIGNUP":
        return at < add_months(attributed_at, 12)
    if window["type"] == "MONTHS_FROM_SIGNUP":
        return at < add_months(attributed_at, int(window["months"]))
    return True


def _passes(line: dict[str, Any], facts: PaymentFacts) -> bool:
    filters = line.get("filters") or {}
    if "campaign_codes" in filters and facts.campaign_code not in filters["campaign_codes"]:
        return False
    return not ("plan_codes" in filters and facts.plan_code not in filters["plan_codes"])


def _hash(payload: dict[str, Any]) -> str:
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str).encode()
    ).hexdigest()


def compute(
    *,
    plan_id: str,
    plan_version: int,
    rules: dict[str, Any],
    facts: PaymentFacts,
    attributed_at: datetime,
    paid_referrals_in_period: dict[str, int],
) -> list[LineResult]:
    """One result per line that applies and pays more than zero.

    ``paid_referrals_in_period`` maps a tier basis to the number of the organisation's referrals
    first paid in that calendar period up to and including this event.
    """
    out: list[LineResult] = []
    for line in rules["lines"]:
        if facts.source_type not in line["trigger"] or not _passes(line, facts):
            continue
        if not in_window(line, attributed_at, facts.occurred_at):
            continue
        basis = facts.net_minor if line.get("basis", "NET_OF_TAX") == "NET_OF_TAX" else facts.gross_minor
        inputs: dict[str, Any] = {
            "plan_id": plan_id,
            "plan_version": plan_version,
            "line": line,
            "facts": facts.__dict__,
            "attributed_at": attributed_at.isoformat(),
        }
        model = line["model"]
        if model in ("PERCENTAGE", "RECURRING"):
            amount = apply_rate(basis, line["rate_bps"]) if "rate_bps" in line else int(line["fixed_minor"])
        elif model == "FIXED":
            amount = int(line["fixed_minor"])
        elif model == "TIERED":
            count = paid_referrals_in_period[line["tier_basis"]]
            inputs["count"] = count
            tier = next(
                (t for t in line["tiers"] if t["from"] <= count and (t["to"] is None or count <= t["to"])),
                None,
            )
            if tier is None:
                amount = 0
            elif "rate_bps" in tier:
                amount = apply_rate(basis, tier["rate_bps"])
            else:
                amount = int(tier["fixed_minor"])
        else:  # CUSTOM
            context = {
                "type": facts.source_type,
                "plan_code": facts.plan_code or "",
                "campaign_code": facts.campaign_code or "",
                "gross_minor": facts.gross_minor,
                "tax_minor": facts.tax_minor,
                "net_minor": facts.net_minor,
                "months_since_signup": months_between(attributed_at, facts.occurred_at),
                "paid_referrals_quarter": paid_referrals_in_period["PAID_REFERRALS_CALENDAR_QUARTER"],
            }
            inputs["context"] = context
            amount = cel_eval.evaluate(compiled(line["cel"]), context)
        if amount > 0:
            out.append(LineResult(line["id"], amount, basis, _hash(inputs)))
    return out


def hold_until(at: datetime, rules: dict[str, Any]) -> datetime:
    return at + timedelta(days=int(rules["hold_days"]))
