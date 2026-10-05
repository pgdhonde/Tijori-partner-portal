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
)


def import_all_models() -> None:
    for name in MODEL_MODULES:
        importlib.import_module(name)
