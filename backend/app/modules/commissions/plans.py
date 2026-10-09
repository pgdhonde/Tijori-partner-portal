"""Commission plan validation and resolution (T-119; REQ-COMM-001, PRIN-09, ADR-09).

A plan is data: ``rules`` must pass the ``commission-plan.v1`` JSON Schema plus the checks below
that a schema cannot express (unique line IDs, ordered tiers, compilable CUSTOM expressions).

Which plan applies to an event is decided by the assignments in force on the **event's** date,
in this order of precedence: the referral's campaign, then the organisation, then its tier.
Recomputing an old event therefore uses the plan that applied then, not today's.
"""

from __future__ import annotations

import functools
import json
import pathlib
import uuid
from datetime import datetime
from typing import Any

from jsonschema import Draft202012Validator
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.commissions.cel_eval import CelError, Node, compile_cel
from app.modules.commissions.models import CommissionPlan, PlanAssignment, PlanStatus
from app.modules.tiers import service as tiers

SCHEMA_PATH = (
    pathlib.Path(__file__).resolve().parents[2] / "core" / "rules" / "schemas" / "commission-plan.v1.json"
)


class PlanError(ValueError):
    def __init__(self, path: str, message: str) -> None:
        super().__init__(message)
        self.path = path


@functools.cache
def _validator() -> Draft202012Validator:
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema)


def validate_plan(rules: dict[str, Any]) -> None:
    """Raise ``PlanError`` naming the first problem's location."""
    errors = sorted(_validator().iter_errors(rules), key=lambda e: list(e.absolute_path))
    if errors:
        err = errors[0]
        raise PlanError(".".join(str(p) for p in err.absolute_path) or "rules", err.message)
    seen: set[str] = set()
    for i, line in enumerate(rules["lines"]):
        at = f"lines.{i}"
        if line["id"] in seen:
            raise PlanError(f"{at}.id", "line IDs must be unique")
        seen.add(line["id"])
        if line["model"] == "CUSTOM":
            try:
                compile_cel(line["cel"])
            except CelError as exc:
                raise PlanError(f"{at}.cel", str(exc)) from None
        previous_to: int | None = 0
        for j, tier in enumerate(line.get("tiers", [])):
            if previous_to is None:
                raise PlanError(f"{at}.tiers.{j}", "only the last tier may be open-ended")
            if tier["from"] <= previous_to or (tier["to"] is not None and tier["to"] < tier["from"]):
                raise PlanError(f"{at}.tiers.{j}", "tiers must be in order and must not overlap")
            previous_to = tier["to"]


@functools.lru_cache(maxsize=256)
def compiled(source: str) -> Node:
    """CUSTOM expressions are compiled once per process; published rules never change."""
    return compile_cel(source)


async def resolve_plan(
    s: AsyncSession, org_id: uuid.UUID, campaign_code: str | None, at: datetime
) -> CommissionPlan | None:
    tier = await tiers.tier_of(s, org_id)
    targets = [PlanAssignment.org_id == org_id, PlanAssignment.tier_code == tier.code]
    if campaign_code:
        targets.append(PlanAssignment.campaign_code == campaign_code)
    rows = (
        await s.execute(
            select(PlanAssignment, CommissionPlan)
            .join(CommissionPlan, CommissionPlan.id == PlanAssignment.plan_id)
            .where(
                or_(*targets),
                PlanAssignment.effective_from <= at,
                or_(PlanAssignment.effective_to.is_(None), PlanAssignment.effective_to > at),
                CommissionPlan.status != PlanStatus.DRAFT,
            )
            .order_by(PlanAssignment.effective_from.desc(), PlanAssignment.id.desc())
        )
    ).tuples()

    def rank(a: PlanAssignment) -> int:
        return 0 if a.campaign_code else 1 if a.org_id else 2

    best: tuple[int, CommissionPlan] | None = None
    for assignment, plan in rows:  # newest first, so the first of each rank wins
        r = rank(assignment)
        if best is None or r < best[0]:
            best = (r, plan)
    return best[1] if best else None
