"""Imports every module's models so ``Base.metadata`` is complete (Alembic, drift test)."""

from __future__ import annotations

import importlib

MODEL_MODULES: tuple[str, ...] = (
    "app.audit.models",
    "app.core.idempotency",
    "app.core.events",
    "app.core.consumer",
    "app.modules.organisations.models",
    "app.modules.team.models",
    "app.modules.identity.models",
    "app.modules.families.models",
    "app.modules.files.models",
    "app.modules.onboarding.models",
    "app.modules.tiers.models",
    "app.modules.organisations.bank",
    "app.modules.keys.models",
    "app.modules.checklists.models",
    "app.modules.privacy.models",
    "app.modules.requests.models",
    "app.modules.consents.models",
    "app.modules.grants.models",
    "app.modules.shares.models",
    "app.modules.tasks.models",
    "app.modules.notifications.models",
    "app.modules.dashboard.models",
    "app.modules.referrals.models",
    "app.modules.commissions.models",
)


def import_all_models() -> None:
    for name in MODEL_MODULES:
        importlib.import_module(name)
