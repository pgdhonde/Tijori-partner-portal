"""M3 unit tests: link state machine, response allow-lists, checklist templates."""

from __future__ import annotations

import json
import pathlib
import re

import pytest
from pydantic import BaseModel

from app.core.errors import DomainError
from app.modules.checklists.models import ChecklistItem, ItemStatus
from app.modules.checklists.service import onboarding_stage, validate_template_items
from app.modules.families import schemas as sc
from app.modules.families.links import LinkAction, LinkActor, normalise_scope, rule_for
from app.modules.families.models import LinkStatus

SEEDS = pathlib.Path(__file__).resolve().parents[2] / "seeds"

EXPECTED = {
    ("PENDING_CUSTOMER_ACCEPTANCE", "accept", "CUSTOMER"): "ACTIVE",
    ("PENDING_CUSTOMER_ACCEPTANCE", "decline", "CUSTOMER"): "ENDED",
    ("PENDING_CUSTOMER_ACCEPTANCE", "cancel", "PARTNER"): "ENDED",
    ("PENDING_CUSTOMER_ACCEPTANCE", "expire", "SYSTEM"): "ENDED",
    ("ACTIVE", "pause", "CUSTOMER"): "PAUSED",
    ("PAUSED", "resume", "CUSTOMER"): "ACTIVE",
    ("ACTIVE", "end", "CUSTOMER"): "ENDED",
    ("ACTIVE", "end", "SYSTEM"): "ENDED",
    ("PAUSED", "end", "CUSTOMER"): "ENDED",
    ("PAUSED", "end", "SYSTEM"): "ENDED",
}
CASES = [(s, a, r) for s in LinkStatus.ALL for a in LinkAction for r in LinkActor]


@pytest.mark.parametrize(("status", "action", "actor"), CASES, ids=[f"{s}-{a}-{r}" for s, a, r in CASES])
def test_link_transition_table(status: str, action: LinkAction, actor: LinkActor) -> None:
    expected = EXPECTED.get((status, action.value, actor.value))
    if expected is None:
        with pytest.raises(DomainError):
            rule_for(status, action, actor)
    else:
        assert rule_for(status, action, actor).to == expected


def test_partners_can_only_withdraw_their_own_invitation() -> None:
    partner_actions = {a for (s, a, r) in EXPECTED if r == "PARTNER"}
    assert partner_actions == {"cancel"}  # a partner can never accept, resume or re-open a link


def test_scope_is_an_allow_list_of_booleans() -> None:
    assert normalise_scope({"readiness": True, "plan": "yes", "vault": True}) == {
        "primary_contact": False,
        "members_count": False,
        "plan": False,
        "city": False,
        "readiness": True,
    }


VAULT_LIKE = re.compile(
    r"(document_name|file_name|content|value|vault|asset_id|account_no|policy_no|aadhaar|pan\b)"
)


@pytest.mark.parametrize(
    "model",
    [sc.FamilyRow, sc.FamilySummary, sc.ReadinessOut, sc.CategoryOut, sc.MissingItemOut, sc.ChecklistItemOut],
)
def test_partner_family_responses_declare_no_vault_fields(model: type[BaseModel]) -> None:
    """REQ-FAM-005 / REQ-RDY-002: allow-list models, and nothing in them looks like vault data."""
    assert model.model_config.get("extra") == "forbid"
    assert [f for f in model.model_fields if VAULT_LIKE.search(f)] == []


def test_default_checklist_template_is_valid_and_has_ten_items() -> None:
    template = json.loads((SEEDS / "checklist-templates" / "default.v1.json").read_text(encoding="utf-8"))
    validate_template_items(template["items"])
    assert len(template["items"]) == 10
    system = [i for i in template["items"] if i["source"] == "SYSTEM_SIGNAL"]
    assert all(i["signal"].startswith("core.") for i in system)


def test_template_validation_rejects_partner_items_with_signals() -> None:
    with pytest.raises(ValueError, match="invalid checklist template"):
        validate_template_items(
            [{"code": "x.y", "label": "X", "source": "PARTNER_REVIEW", "signal": "core.a.b"}]
        )


def _item(code: str, status: str) -> ChecklistItem:
    return ChecklistItem(item_code=code, status=status)


def test_onboarding_stage_follows_the_furthest_customer_milestone() -> None:
    items = [_item("account.created", ItemStatus.DONE), _item("members.added", ItemStatus.PENDING)]
    assert onboarding_stage(items) == "ACCOUNT_CREATED"
    items[1].status = ItemStatus.DONE
    assert onboarding_stage(items) == "COMPLETE"
    assert onboarding_stage([_item("account.created", ItemStatus.PENDING)]) == "INVITED"
