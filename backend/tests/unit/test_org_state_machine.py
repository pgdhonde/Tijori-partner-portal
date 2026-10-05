"""T-055: the organisation state machine table, and that nothing else writes org status."""

from __future__ import annotations

import pathlib
import re

import pytest

from app.core.errors import DomainError
from app.modules.organisations.models import OrgStatus
from app.modules.organisations.state_machine import EVENT_TYPES, TRANSITIONS, Action, Actor, rule_for

# Design §15.1, written out independently of the implementation.
EXPECTED = {
    ("DRAFT", "submit", "PARTNER"): "SUBMITTED",
    ("ADDITIONAL_INFO_REQUIRED", "submit", "PARTNER"): "SUBMITTED",
    ("SUBMITTED", "start_review", "ADMIN"): "UNDER_REVIEW",
    ("UNDER_REVIEW", "request_info", "ADMIN"): "ADDITIONAL_INFO_REQUIRED",
    ("UNDER_REVIEW", "approve", "ADMIN"): "APPROVED",
    ("UNDER_REVIEW", "reject", "ADMIN"): "REJECTED",
    ("APPROVED", "activate", "ADMIN"): "ACTIVE",
    ("ACTIVE", "suspend", "ADMIN"): "SUSPENDED",
    ("SUSPENDED", "reinstate", "ADMIN"): "ACTIVE",
    ("ACTIVE", "terminate", "ADMIN"): "TERMINATED",
    ("SUSPENDED", "terminate", "ADMIN"): "TERMINATED",
    ("REJECTED", "reopen", "ADMIN"): "DRAFT",
}
ALL_CASES = [(s, a, actor) for s in OrgStatus.ALL for a in Action for actor in Actor]


@pytest.mark.parametrize(
    ("status", "action", "actor"), ALL_CASES, ids=[f"{s}-{a}-{r}" for s, a, r in ALL_CASES]
)
def test_transition_table(status: str, action: Action, actor: Actor) -> None:
    expected = EXPECTED.get((status, action.value, actor.value))
    if expected is None:
        with pytest.raises(DomainError) as exc:
            rule_for(status, action, actor)
        assert exc.value.code.name == "CONFLICT_STATE"
    else:
        assert rule_for(status, action, actor).to == expected


def test_partner_can_only_submit() -> None:
    assert {a for (_, a), rule in TRANSITIONS.items() if rule.actor is Actor.PARTNER} == {Action.SUBMIT}


def test_terminated_is_final() -> None:
    assert not [k for k in TRANSITIONS if k[0] == OrgStatus.TERMINATED]


def test_every_transition_event_has_a_schema() -> None:
    from app.core.events import SCHEMA_DIR  # noqa: PLC0415

    assert all((SCHEMA_DIR / f"{event}.v1.json").exists() for event in EVENT_TYPES)


def test_only_the_state_machine_writes_org_status() -> None:
    """Lint rule (T-055): organisation status changes go through state_machine.transition."""
    app_dir = pathlib.Path(__file__).resolve().parents[2] / "app"
    pattern = re.compile(
        r"\borg\w*\.status\s*=[^=]|Organisation\.status\s*[:=][^=]|status\s*=\s*OrgStatus\.\w+"
    )
    allowed = {"state_machine.py"}
    offenders = []
    for path in app_dir.rglob("*.py"):
        if path.name in allowed:
            continue
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if pattern.search(line) and "where(" not in line and "==" not in line:
                offenders.append(f"{path.relative_to(app_dir)}:{number}: {line.strip()}")
    # Creating a new organisation in DRAFT is the one other place a status is set.
    offenders = [
        o for o in offenders if "onboarding/service.py" not in o.replace("\\", "/") or "DRAFT" not in o
    ]
    assert offenders == []
