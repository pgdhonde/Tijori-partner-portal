"""M5 pure logic: rule expressions, plan validation, the commission engine and tokens."""

from __future__ import annotations

import copy
import json
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from app.modules.commissions import engine
from app.modules.commissions.cel_eval import CelError, compile_cel, evaluate
from app.modules.commissions.plans import PlanError, validate_plan
from app.modules.referrals.attribution import RuleError, identifier_hash, validate_rule
from app.modules.referrals.clicks import AttributionTokens, Touch
from app.modules.referrals.codes import ALPHABET, new_code, render_qr

SEEDS = Path(__file__).resolve().parents[2] / "seeds"
STANDARD = json.loads((SEEDS / "commission-plans.v1.json").read_text(encoding="utf-8"))["rules"]
T0 = datetime(2026, 4, 10, 6, 0, tzinfo=UTC)

# ================================================================ rule expressions (T-119)


@pytest.mark.parametrize(
    ("source", "event", "expected"),
    [
        ("event.plan_code == 'FAMILY_PREMIUM' ? event.net_minor * 15 / 100 : 0", {"plan_code": "FAMILY_PREMIUM", "net_minor": 100001}, 15000),
        ("event.plan_code == 'FAMILY_PREMIUM' ? event.net_minor * 15 / 100 : 0", {"plan_code": "BASIC", "net_minor": 100001}, 0),
        ("min(event.net_minor, 500) + max(1, 2)", {"net_minor": 900}, 502),
        ("-7 / 2 * -1", {}, 3),  # division truncates toward zero, as in CEL
        ("7 % -3", {}, 1),
        ("event.campaign_code in ['DIWALI', 'HOLI'] && !(event.net_minor < 10) ? 1 : 2", {"campaign_code": "HOLI", "net_minor": 10}, 1),
        ("event.paid_referrals_quarter >= 11 || false ? 25000 : 0", {"paid_referrals_quarter": 11}, 25000),
    ],
)  # fmt: skip
def test_cel_subset_evaluates(source: str, event: dict[str, Any], expected: int) -> None:
    assert evaluate(compile_cel(source), event) == expected


@pytest.mark.parametrize(
    ("source", "message"),
    [
        ("os.system('x')", "unknown name"),
        ("event.vault_secret", "unknown field"),
        ("event.net_minor.bits", "only event.<field>"),
        ("1 +", "unexpected"),
        ("'a' $ 1", "unexpected character"),
        ("(" * 40 + "1" + ")" * 40, "nested too deeply"),
        ("1" + " + 1" * 150, "too long"),
    ],
)
def test_cel_rejects_programs_at_compile_time(source: str, message: str) -> None:
    with pytest.raises(CelError, match=message):
        compile_cel(source)


@pytest.mark.parametrize(
    ("source", "event", "message"),
    [
        ("'a' + 1", {}, "integers"),
        ("9223372036854775807 + 1", {}, "overflow"),
        ("1 / 0", {}, "division by zero"),
        ("true", {}, "integer amount"),
        ("0 - 5", {}, "negative"),
        ("event.net_minor", {"net_minor": "100"}, "not available"),  # wrong type is never coerced
        ("1 == 'a' ? 1 : 0", {}, "same type"),
    ],
)
def test_cel_runtime_errors(source: str, event: dict[str, Any], message: str) -> None:
    with pytest.raises(CelError, match=message):
        evaluate(compile_cel(source), event)


def test_cel_cost_limit() -> None:
    program = compile_cel("event.net_minor * 2 + event.net_minor * 3 + 1")
    assert evaluate(program, {"net_minor": 1}) == 6
    with pytest.raises(CelError, match="cost limit"):
        evaluate(program, {"net_minor": 1}, max_steps=5)


# ================================================================ plan validation (T-119)


def test_the_seed_plan_is_valid() -> None:
    validate_plan(STANDARD)


def _with_line(**line: Any) -> dict[str, Any]:
    return {**STANDARD, "lines": [{"id": "x", "trigger": ["SUBSCRIPTION_PAID"], **line}]}


@pytest.mark.parametrize(
    ("rules", "path"),
    [
        ({**STANDARD, "currency": "USD"}, "currency"),
        ({**STANDARD, "lines": [*STANDARD["lines"], STANDARD["lines"][0]]}, "lines.3.id"),
        (_with_line(model="PERCENTAGE", basis="GROSS", rate_bps=20000), "lines.0.rate_bps"),
        (_with_line(model="PERCENTAGE", basis="GROSS"), "lines.0"),  # no rate and no fixed amount
        (_with_line(model="FIXED", fixed_minor=100, rate_bps=10), "lines.0"),
        (_with_line(model="CUSTOM", cel="event.secret"), "lines.0.cel"),
        (
            _with_line(
                model="TIERED",
                tier_basis="PAID_REFERRALS_CALENDAR_QUARTER",
                tiers=[{"from": 1, "to": 10, "fixed_minor": 0}, {"from": 5, "to": None, "fixed_minor": 1}],
            ),
            "lines.0.tiers.1",
        ),
        (
            _with_line(
                model="TIERED",
                tier_basis="PAID_REFERRALS_CALENDAR_QUARTER",
                tiers=[{"from": 1, "to": None, "fixed_minor": 0}, {"from": 11, "to": 20, "fixed_minor": 1}],
            ),
            "lines.0.tiers.1",
        ),
        (_with_line(model="PERCENTAGE", basis="GROSS", rate_bps=10, window={"type": "MONTHS_FROM_SIGNUP"}), "lines.0.window"),
    ],
)  # fmt: skip
def test_invalid_plans_are_refused(rules: dict[str, Any], path: str) -> None:
    with pytest.raises(PlanError) as err:
        validate_plan(rules)
    assert err.value.path == path


# ================================================================ engine (T-120)


def facts(**over: Any) -> engine.PaymentFacts:
    base: dict[str, Any] = {
        "source_type": "SUBSCRIPTION_PAID",
        "source_ref": "pay_1",
        "occurred_at": T0,
        "plan_code": "FAMILY_PLUS",
        "campaign_code": None,
        "gross_minor": 118_000,
        "tax_minor": 18_000,
    }
    return engine.PaymentFacts(**{**base, **over})


def run(
    rules: dict[str, Any], f: engine.PaymentFacts, *, attributed: datetime = T0, count: int = 1
) -> list[engine.LineResult]:
    return engine.compute(
        plan_id="p1",
        plan_version=1,
        rules=rules,
        facts=f,
        attributed_at=attributed,
        paid_referrals_in_period={
            "PAID_REFERRALS_CALENDAR_QUARTER": count,
            "PAID_REFERRALS_CALENDAR_MONTH": count,
        },
    )


@pytest.mark.parametrize(
    ("basis", "rate", "expected"),
    [(5000, 1, 0), (15000, 1, 2), (25000, 1, 2), (35000, 1, 4), (100_000, 2000, 20_000), (3, 3333, 1)],
)
def test_rates_round_half_even(basis: int, rate: int, expected: int) -> None:
    assert engine.apply_rate(basis, rate) == expected


def test_golden_standard_plan_first_payment() -> None:
    [line] = run(STANDARD, facts())
    assert (line.line_id, line.amount_minor, line.basis_minor) == ("first_year", 20_000, 100_000)


def test_golden_first_year_window_and_renewals() -> None:
    late = facts(occurred_at=T0 + timedelta(days=366))
    assert run(STANDARD, late, attributed=T0) == []  # first-year line no longer applies
    [renewal] = run(STANDARD, facts(source_type="SUBSCRIPTION_RENEWED", occurred_at=T0 + timedelta(days=800)))
    assert (renewal.line_id, renewal.amount_minor) == ("renewals", 10_000)


def test_golden_tiered_volume_bonus() -> None:
    lines = {r.line_id: r.amount_minor for r in run(STANDARD, facts(), count=11)}
    assert lines == {"first_year": 20_000, "volume_bonus": 25_000}
    assert {r.line_id for r in run(STANDARD, facts(), count=10)} == {"first_year"}


def test_golden_fixed_gross_filters_and_custom() -> None:
    rules = copy.deepcopy(STANDARD)
    rules["lines"] = [
        {"id": "flat", "model": "FIXED", "trigger": ["SUBSCRIPTION_PAID"], "fixed_minor": 5_000,
         "filters": {"campaign_codes": ["DIWALI"]}},
        {"id": "gross", "model": "PERCENTAGE", "trigger": ["SUBSCRIPTION_PAID"], "basis": "GROSS", "rate_bps": 100,
         "filters": {"plan_codes": ["FAMILY_PLUS"]}},
        {"id": "months", "model": "RECURRING", "trigger": ["SUBSCRIPTION_RENEWED"], "basis": "NET_OF_TAX",
         "fixed_minor": 700, "window": {"type": "MONTHS_FROM_SIGNUP", "months": 6}},
        {"id": "custom", "model": "CUSTOM", "trigger": ["SUBSCRIPTION_PAID"],
         "cel": "event.months_since_signup >= 1 ? event.net_minor / 10 : 0"},
    ]  # fmt: skip
    validate_plan(rules)
    got = {
        r.line_id: r.amount_minor
        for r in run(rules, facts(campaign_code="DIWALI"), attributed=T0 - timedelta(days=40))
    }
    assert got == {"flat": 5_000, "gross": 1_180, "custom": 10_000}
    assert {r.line_id for r in run(rules, facts(plan_code="BASIC"))} == set()  # no campaign, no plan, month 0
    renewed = facts(source_type="SUBSCRIPTION_RENEWED", occurred_at=T0 + timedelta(days=150))
    assert [r.line_id for r in run(rules, renewed)] == ["months"]
    assert run(rules, facts(source_type="SUBSCRIPTION_RENEWED", occurred_at=T0 + timedelta(days=190))) == []


def test_compute_is_deterministic() -> None:
    first, again = run(STANDARD, facts(), count=12), run(STANDARD, facts(), count=12)
    assert first == again
    assert len({r.inputs_hash for r in first}) == len(first)  # each line hashes its own inputs
    assert run(STANDARD, facts(gross_minor=118_001))[0].inputs_hash != first[0].inputs_hash


def test_calendar_periods_follow_indian_dates() -> None:
    # 31 March 20:00 UTC is already 1 April in India: a new quarter there.
    at = datetime(2026, 3, 31, 20, 0, tzinfo=UTC)
    assert (
        engine.period_start(at, "PAID_REFERRALS_CALENDAR_QUARTER").isoformat() == "2026-04-01T00:00:00+05:30"
    )
    assert engine.add_months(datetime(2026, 1, 31, tzinfo=UTC), 1).day == 28
    assert engine.months_between(T0, T0 + timedelta(days=31)) == 1


# ================================================================ referrals (T-115 to T-117)


def test_codes_are_crockford_base32() -> None:
    codes = {new_code() for _ in range(500)}
    assert len(codes) == 500
    assert all(len(c) == 8 and set(c) <= set(ALPHABET) for c in codes)
    assert not set("ILOU") & set(ALPHABET)


def test_qr_renders_svg_and_png() -> None:
    svg, media = render_qr("https://tijori.ai/r/ABCD2345", "svg")
    assert media == "image/svg+xml"
    assert svg.startswith(b"<svg")
    png, media = render_qr("https://tijori.ai/r/ABCD2345", "png")
    assert media == "image/png"
    assert png.startswith(b"\x89PNG")


def test_tokens_verify_and_refuse_tampering() -> None:
    tokens = AttributionTokens(b"k" * 32)
    touch = Touch(uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), T0, "DIWALI")
    token = tokens.issue(touch)
    assert tokens.verify(token) == touch
    body, mac = token.split(".")
    assert tokens.verify(f"{body}x.{mac}") is None
    assert tokens.verify(f"{body}.{mac[:-1]}A") is None
    assert AttributionTokens(b"j" * 32).verify(token) is None  # another key
    assert tokens.verify("garbage") is None
    with pytest.raises(ValueError, match="32 bytes"):
        AttributionTokens(b"short")


def test_identifier_hashes_normalise() -> None:
    assert identifier_hash(" Asha@Example.IN ") == identifier_hash("asha@example.in")
    assert identifier_hash("+91 98200 12345", phone=True) == identifier_hash("9820012345", phone=True)
    assert identifier_hash(None) is None


def test_attribution_rule_validation() -> None:
    seed = json.loads((SEEDS / "attribution.v1.json").read_text(encoding="utf-8"))["rule"]
    validate_rule(seed)
    with pytest.raises(RuleError):
        validate_rule({**seed, "window_days": 0})
    with pytest.raises(RuleError):
        validate_rule({**seed, "model": "FIRST_TOUCH"})
