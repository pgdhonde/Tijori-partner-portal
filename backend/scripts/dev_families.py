"""Demo families for the local dev stack (M3). Development only.

The dev stack has no core platform and no worker process, so this module:

* fills the in-memory fake core with three families (same IDs every run, because the fake core
  forgets everything on restart), and
* the first time only, links them to the demo organisation as if each family had accepted, then
  builds their snapshot and checklist in-process (normally the worker's job).
"""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

from sqlalchemy import select, text

from app.core.clock import utcnow
from app.core.config import Surface
from app.core.db import RlsContext
from app.modules.families.links import DEFAULT_SCOPE
from app.modules.families.models import FamilyLink, LinkOrigin, LinkStatus
from app.ports.core_platform import CategoryReadiness, FamilyProfile, MissingItem, ReadinessSnapshot

NAMESPACE = uuid.UUID("0b8f5c3e-6a1d-4e2f-9c7b-5d4e3f2a1b0c")
DEMO = [
    ("Mehta Family", "Rohan Mehta", 4, "FAMILY_PLUS", "Pune", 54),
    ("Iyer Family", "Lakshmi Iyer", 3, "FAMILY", "Chennai", 72),
    ("Kapoor Family", "Vikram Kapoor", 6, "FAMILY_PLUS", "Mumbai", 38),
]


def _readiness(family_id: uuid.UUID, overall: int) -> ReadinessSnapshot:
    return ReadinessSnapshot(
        family_id,
        utcnow() - timedelta(hours=2),
        overall,
        {
            "information": min(100, overall + 10),
            "document": max(0, overall - 5),
            "continuity": overall,
            "nomination_succession": max(0, overall - 20),
            "emergency": min(100, overall + 15),
            "review_currency": overall,
        },
        (
            CategoryReadiness("IDENTITY", 100),
            CategoryReadiness(
                "PROPERTY",
                max(0, overall - 10),
                (
                    MissingItem("property.insurance_policy", "DOCUMENT"),
                    MissingItem("property.valuation", "DOCUMENT"),
                    MissingItem("property.lawyer_contact", "FIELD"),
                ),
            ),
            CategoryReadiness(
                "SUCCESSION", max(0, overall - 25), (MissingItem("succession.will", "DOCUMENT"),)
            ),
        ),
    )


async def seed_families(services: Any, demo_email: str) -> None:
    core = services.core
    family_ids = []
    for name, contact, members, plan, city, overall in DEMO:
        family_id = uuid.uuid5(NAMESPACE, name)
        family_ids.append(family_id)
        core.families[family_id] = FamilyProfile(family_id, name, contact, members, plan, city, version=1)
        core.readiness[family_id] = _readiness(family_id, overall)

    async with services.db.transaction(RlsContext(Surface.PARTNER, None)) as s:
        row = (await s.execute(text("SELECT org_id FROM auth_find_login(:e)"), {"e": demo_email})).first()
    if row is None:
        return
    org_id = row[0]
    async with services.db.transaction(RlsContext(Surface.PARTNER, org_id)) as s:
        existing = set((await s.execute(select(FamilyLink.family_id))).scalars())
        now = utcnow()
        for family_id in family_ids:
            if family_id in existing:
                continue
            link = FamilyLink(
                org_id=org_id,
                family_id=family_id,
                origin=LinkOrigin.TIJORI_ASSIGNED,
                status=LinkStatus.ACTIVE,
                summary_scope={**DEFAULT_SCOPE, "plan": True},
                accepted_at=now,
            )
            s.add(link)
            await s.flush()
            await services.checklists.instantiate(s, link)
            await services.projector.refresh_link(s, link)
