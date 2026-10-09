"""Next-best-action rules (T-109; REQ-DASH-004, PRIN-09, PRIN-11).

A rule is a condition over a family's *snapshot* fields, which hold only safe metadata (no vault
field exists to reference), mapped to an action code, label and portal route, with a priority.
The first matching rule by priority wins and is stored as ``next_action_code`` on the snapshot.

Deviation from T-109 (CEL): conditions use a small JSON form, ``{"all"|"any": [{field, op,
value}]}``, over an allow-listed field set. It is bounded by construction (at most
``MAX_RULES`` rules of ``MAX_CONDITIONS`` conditions, no nesting, no functions), which gives the
cost limit CEL needed a budget for, and needs no new dependency.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.dashboard.models import NbaRuleset

FIELDS: dict[str, type | tuple[type, ...]] = {
    "readiness_overall": int,
    "missing_info_count": int,
    "onboarding_stage": str,
    "open_requests": int,
    "open_tasks": int,
    "active_grants": int,
    "expiring_grants": int,
    "permission_status": str,
    "days_since_interaction": int,
}
OPS = frozenset({"eq", "ne", "lt", "lte", "gt", "gte", "in", "is_null", "not_null"})
NO_VALUE = frozenset({"is_null", "not_null"})
MAX_RULES = 50
MAX_CONDITIONS = 10
ROUTE_PARAMS = frozenset({"family_id"})


@dataclass(frozen=True)
class Action:
    code: str
    label: str
    route: str


class RuleError(ValueError):
    """An invalid rule set; the message names the offending rule."""


def validate(rules: list[dict[str, Any]]) -> None:  # noqa: PLR0912 - one branch per rule constraint
    if not isinstance(rules, list) or not rules or len(rules) > MAX_RULES:
        raise RuleError(f"between 1 and {MAX_RULES} rules are required")
    codes: set[str] = set()
    for n, rule in enumerate(rules):
        where = f"rules[{n}]"
        if set(rule) != {"code", "label", "priority", "when", "route"}:
            raise RuleError(f"{where}: needs exactly code, label, priority, when, route")
        code = rule["code"]
        if (
            not isinstance(code, str)
            or not code.replace("_", "").isalnum()
            or not code.isupper()
            or code in codes
        ):
            raise RuleError(f"{where}: code must be unique UPPER_SNAKE_CASE")
        codes.add(code)
        if not isinstance(rule["label"], str) or not 1 <= len(rule["label"]) <= 80:
            raise RuleError(f"{where}: label must be 1-80 characters")
        if not isinstance(rule["priority"], int):
            raise RuleError(f"{where}: priority must be an integer")
        route = rule["route"]
        if not isinstance(route, str) or not route.startswith("/") or len(route) > 120:
            raise RuleError(f"{where}: route must be a portal path")
        if set(_placeholders(route)) - ROUTE_PARAMS:
            raise RuleError(f"{where}: route may only use {{family_id}}")
        when = rule["when"]
        if not isinstance(when, dict) or len(when) != 1 or next(iter(when)) not in ("all", "any"):
            raise RuleError(f"{where}: when must be {{all: [...]}} or {{any: [...]}}")
        conditions = next(iter(when.values()))
        if not isinstance(conditions, list) or not 1 <= len(conditions) <= MAX_CONDITIONS:
            raise RuleError(f"{where}: 1-{MAX_CONDITIONS} conditions")
        for c in conditions:
            if not isinstance(c, dict) or c.get("field") not in FIELDS or c.get("op") not in OPS:
                raise RuleError(f"{where}: unknown field or operator in {c!r}")
            if (c["op"] in NO_VALUE) != ("value" not in c) or set(c) - {"field", "op", "value"}:
                raise RuleError(f"{where}: bad operands in {c!r}")


def _placeholders(route: str) -> list[str]:
    import string  # noqa: PLC0415

    return [name for _, name, _, _ in string.Formatter().parse(route) if name]


def _holds(c: dict[str, Any], facts: dict[str, Any]) -> bool:  # noqa: PLR0911 - one return per operator
    value = facts.get(c["field"])
    op = c["op"]
    if op == "is_null":
        return value is None
    if op == "not_null":
        return value is not None
    if value is None:
        return False
    target = c["value"]
    try:
        if op == "eq":
            return bool(value == target)
        if op == "ne":
            return bool(value != target)
        if op == "lt":
            return bool(value < target)
        if op == "lte":
            return bool(value <= target)
        if op == "gt":
            return bool(value > target)
        if op == "gte":
            return bool(value >= target)
        return bool(value in target)  # "in"
    except TypeError:
        return False  # type mismatch never matches


def evaluate(rules: list[dict[str, Any]], facts: dict[str, Any]) -> dict[str, Any] | None:
    for rule in sorted(rules, key=lambda r: r["priority"]):
        ((mode, conditions),) = rule["when"].items()
        results = (_holds(c, facts) for c in conditions)
        if all(results) if mode == "all" else any(results):
            return rule
    return None


async def active_rules(s: AsyncSession) -> list[dict[str, Any]]:
    row = (
        await s.execute(
            select(NbaRuleset.rules)
            .where(NbaRuleset.status == "ACTIVE")
            .order_by(NbaRuleset.version.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    return list(row or [])


def action_for(rules: list[dict[str, Any]], code: str | None, family_id: str) -> Action | None:
    for rule in rules:
        if code is not None and rule["code"] == code:
            return Action(code, rule["label"], rule["route"].format(family_id=family_id))
    return None
