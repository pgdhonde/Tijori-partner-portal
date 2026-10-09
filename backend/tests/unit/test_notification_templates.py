"""Template lint and rule-engine unit tests (T-106, T-109)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.modules.dashboard import nba
from app.modules.notifications.templates import SAFE_PARAMS, TEMPLATES

# REQ-NOTIF-001 P1 events, plus the non-optional security notifications of REQ-NOTIF-004.
REQUIRED = {
    "FAMILY_ASSIGNED",
    "CONSENT_APPROVED",
    "CONSENT_DENIED",
    "DOCUMENT_RECEIVED",
    "REQUEST_COMPLETED",
    "TASK_DUE",
    "ACCESS_EXPIRING",
    "ACCESS_REVOKED",
    "COMMISSION_APPROVED",
    "NEW_DEVICE",
    "SESSION_REVOKED",
}


def test_every_required_event_has_a_template() -> None:
    assert set(TEMPLATES) >= REQUIRED


def test_templates_use_only_safe_parameters() -> None:
    for t in TEMPLATES.values():
        assert t.params() <= SAFE_PARAMS, t.event_type
        assert t.link.startswith("/"), t.event_type
        assert "token" not in t.link


def test_security_templates_are_locked() -> None:
    assert {t.event_type for t in TEMPLATES.values() if t.security} == {
        "ACCESS_REVOKED",
        "NEW_DEVICE",
        "SESSION_REVOKED",
    }


def test_render_refuses_unsafe_parameters() -> None:
    with pytest.raises(ValueError, match="unsafe"):
        TEMPLATES["CONSENT_APPROVED"].render({"family_name": "Mehta", "family_id": "lnk_1", "balance": "9"})


SEED = json.loads(
    (Path(__file__).resolve().parents[2] / "seeds" / "nba-rules.v1.json").read_text(encoding="utf-8")
)


def test_seed_rules_are_valid() -> None:
    nba.validate(SEED["rules"])


@pytest.mark.parametrize(
    ("facts", "code"),
    [
        (
            {"expiring_grants": 2, "readiness_overall": 30, "missing_info_count": 3, "open_requests": 0},
            "REVIEW_EXPIRING_ACCESS",
        ),
        (
            {"expiring_grants": 0, "readiness_overall": 30, "missing_info_count": 3, "open_requests": 0},
            "REQUEST_MISSING_INFORMATION",
        ),
        (
            {"readiness_overall": 90, "onboarding_stage": "MEMBERS_ADDED", "days_since_interaction": 20},
            "FOLLOW_UP_ONBOARDING",
        ),
        ({"readiness_overall": None, "open_requests": 1, "days_since_interaction": 8}, "FOLLOW_UP_REQUEST"),
        ({"readiness_overall": 95, "open_requests": 0, "days_since_interaction": 1}, None),
    ],
)
def test_first_matching_rule_by_priority(facts: dict[str, object], code: str | None) -> None:
    rule = nba.evaluate(SEED["rules"], facts)
    assert (rule["code"] if rule else None) == code


@pytest.mark.parametrize(
    "mutate",
    [
        lambda r: r.update(when={"all": [{"field": "vault_value", "op": "eq", "value": 1}]}),
        lambda r: r.update(when={"all": [{"field": "open_tasks", "op": "regex", "value": ".*"}]}),
        lambda r: r.update(when={"all": [{"field": "open_tasks", "op": "is_null", "value": 1}]}),
        lambda r: r.update(when={"all": [{"field": "open_tasks", "op": "gt", "value": 1}] * 11}),
        lambda r: r.update(route="https://evil.example/{family_id}"),
        lambda r: r.update(route="/families/{family_id}/{secret}"),
        lambda r: r.update(code="lower-case"),
        lambda r: r.update(extra=1),
    ],
)
def test_invalid_rules_are_refused(mutate: object) -> None:
    rule = json.loads(json.dumps(SEED["rules"][0]))
    mutate(rule)  # type: ignore[operator]
    with pytest.raises(nba.RuleError):
        nba.validate([rule])


def test_type_mismatch_never_matches() -> None:
    rule = {
        "code": "X",
        "label": "x",
        "priority": 1,
        "route": "/",
        "when": {"all": [{"field": "open_tasks", "op": "gt", "value": "a"}]},
    }
    assert nba.evaluate([rule], {"open_tasks": 3}) is None
