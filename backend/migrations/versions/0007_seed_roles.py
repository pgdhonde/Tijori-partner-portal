"""Seed the capability catalogue and built-in roles v1 (T-031).

Revision ID: 0007
Revises: 0006
Create Date: 2026-10-04

Data comes from ``app.authz.capabilities`` and ``seeds/roles.v1.json``, copied into this
migration's execution so later edits to those files require a *new* seed migration.
"""

from __future__ import annotations

import json
import pathlib
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from app.authz.capabilities import CATALOGUE
from app.authz.roles import builtin_role_id

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SEED = pathlib.Path(__file__).resolve().parents[2] / "seeds" / "roles.v1.json"


def upgrade() -> None:
    bind = op.get_bind()
    # partner_roles forces RLS even for its owner; lift it only inside this migration's transaction.
    op.execute("ALTER TABLE partner_roles NO FORCE ROW LEVEL SECURITY")
    for cap, info in CATALOGUE.items():
        bind.execute(
            sa.text(
                "INSERT INTO partner_capabilities (code, description, phase, compliance_allowed, reserved_owner, "
                "requires_step_up) VALUES (:c, :d, :p, :ca, :ro, :su)"
            ),
            {
                "c": cap.value,
                "d": info.description,
                "p": info.phase,
                "ca": info.compliance_allowed,
                "ro": info.reserved_owner,
                "su": info.requires_step_up,
            },
        )
    seed = json.loads(SEED.read_text(encoding="utf-8"))
    for role in seed["roles"]:
        role_id = builtin_role_id(role["code"])
        bind.execute(
            sa.text(
                "INSERT INTO partner_roles (id, org_id, code, name, is_builtin, definition_version, default_scope_type)"
                " VALUES (:id, NULL, :code, :name, true, :v, :scope)"
            ),
            {
                "id": role_id,
                "code": role["code"],
                "name": role["name"],
                "v": seed["version"],
                "scope": role["default_scope_type"],
            },
        )
        for cap in role["capabilities"]:
            bind.execute(
                sa.text("INSERT INTO partner_role_capabilities (role_id, capability_code) VALUES (:r, :c)"),
                {"r": role_id, "c": cap},
            )
    op.execute("ALTER TABLE partner_roles FORCE ROW LEVEL SECURITY")


def downgrade() -> None:
    op.execute("ALTER TABLE partner_roles NO FORCE ROW LEVEL SECURITY")
    op.execute("DELETE FROM partner_role_capabilities")
    op.execute("DELETE FROM partner_roles WHERE is_builtin")
    op.execute("DELETE FROM partner_capabilities")
    op.execute("ALTER TABLE partner_roles FORCE ROW LEVEL SECURITY")
