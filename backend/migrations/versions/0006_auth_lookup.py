"""Login lookup across organisations (T-033).

Revision ID: 0006
Revises: 0005
Create Date: 2026-10-04

At login the organisation is not yet known, but ``partner_users`` is isolated by RLS. This single
SECURITY DEFINER function, owned by the NOLOGIN ``partner_rls_definer`` role, returns exactly
one user's login record by email, and nothing else. Every other auth lookup carries its
organisation inside a signed or opaque token, so it runs under normal RLS.
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        "GRANT SELECT (id, org_id, email, password_hash, status, email_verified_at, failed_login_count, "
        "locked_until) ON partner_users TO partner_rls_definer"
    )
    op.execute("GRANT SELECT (id, status) ON partner_organisations TO partner_rls_definer")
    op.execute("GRANT CREATE ON SCHEMA public TO partner_rls_definer")
    op.execute("""
        CREATE FUNCTION auth_find_login(p_email citext)
        RETURNS TABLE (
            user_id uuid, org_id uuid, password_hash text, user_status text,
            email_verified_at timestamptz, failed_login_count integer, locked_until timestamptz, org_status text
        )
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = public, pg_temp
        AS $$
            SELECT u.id, u.org_id, u.password_hash, u.status, u.email_verified_at,
                   u.failed_login_count, u.locked_until, o.status
            FROM partner_users u JOIN partner_organisations o ON o.id = u.org_id
            WHERE u.email = p_email
        $$
    """)
    op.execute("ALTER FUNCTION auth_find_login(citext) OWNER TO partner_rls_definer")
    op.execute("REVOKE CREATE ON SCHEMA public FROM partner_rls_definer")
    op.execute("REVOKE ALL ON FUNCTION auth_find_login(citext) FROM PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION auth_find_login(citext) TO partner_app")


def downgrade() -> None:
    op.execute("DROP FUNCTION IF EXISTS auth_find_login(citext)")
    op.execute("REVOKE SELECT ON partner_users, partner_organisations FROM partner_rls_definer")
