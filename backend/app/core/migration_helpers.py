"""SQL helpers shared by Alembic migrations (T-047)."""

from __future__ import annotations

APP_ROLES = "partner_app, customer_partner_app, admin_partner_app, partner_worker"


def tenant_rls(table: str, column: str = "org_id") -> list[str]:
    """Enable and force RLS, isolating rows to the transaction's organisation (design §7.7)."""
    return [
        f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY",
        f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY",
        f"CREATE POLICY tenant_isolation ON {table} "
        f"USING ({column} = tj_current_org()) WITH CHECK ({column} = tj_current_org())",
    ]
