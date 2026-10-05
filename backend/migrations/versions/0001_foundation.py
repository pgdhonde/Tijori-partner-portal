"""Foundation: extensions, RLS helpers, default grants, partition helper (T-007).

Revision ID: 0001
Revises:
Create Date: 2026-10-04

Roles are cluster-level and created by infrastructure (infra/local/init.sql, Terraform):
partner_migrator, partner_app, customer_partner_app, admin_partner_app, partner_worker and the
NOLOGIN partner_rls_definer. None of the login roles has BYPASSRLS.
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP_ROLES = "partner_app, customer_partner_app, admin_partner_app, partner_worker"


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS citext")
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")

    # RLS context accessors. A missing or empty setting yields NULL, which matches no rows.
    op.execute("""
        CREATE FUNCTION tj_current_org() RETURNS uuid LANGUAGE sql STABLE PARALLEL SAFE AS
        $$ SELECT NULLIF(current_setting('app.org_id', true), '')::uuid $$
    """)
    op.execute("""
        CREATE FUNCTION tj_current_family() RETURNS uuid LANGUAGE sql STABLE PARALLEL SAFE AS
        $$ SELECT NULLIF(current_setting('app.family_id', true), '')::uuid $$
    """)
    op.execute("""
        CREATE FUNCTION tj_current_surface() RETURNS text LANGUAGE sql STABLE PARALLEL SAFE AS
        $$ SELECT NULLIF(current_setting('app.surface', true), '') $$
    """)

    # Objects created by the migrator are usable by the app roles; per-table migrations narrow
    # this further (e.g. audit is INSERT/SELECT only).
    op.execute(
        f"ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO {APP_ROLES}"
    )
    op.execute(f"ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT USAGE, SELECT ON SEQUENCES TO {APP_ROLES}")
    op.execute(
        f"GRANT EXECUTE ON FUNCTION tj_current_org(), tj_current_family(), tj_current_surface() TO {APP_ROLES}"
    )

    # Native monthly range partitions, created ahead of time by the scheduler (replaces pg_partman,
    # which is not available everywhere). Partition names: <parent>_pYYYYMM.
    op.execute("""
        CREATE FUNCTION tj_ensure_monthly_partitions(parent text, months_back int, months_ahead int)
        RETURNS int LANGUAGE plpgsql AS $$
        DECLARE
            first_month date := date_trunc('month', now() - make_interval(months => months_back))::date;
            m date;
            part text;
            created int := 0;
        BEGIN
            FOR i IN 0 .. (months_back + months_ahead) LOOP
                m := (first_month + make_interval(months => i))::date;
                part := format('%s_p%s', parent, to_char(m, 'YYYYMM'));
                IF to_regclass(part) IS NULL THEN
                    EXECUTE format(
                        'CREATE TABLE %I PARTITION OF %I FOR VALUES FROM (%L) TO (%L)',
                        part, parent, m, (m + interval '1 month')::date
                    );
                    -- RLS is enforced on the parent only; app roles must never read a partition
                    -- directly, so strip the default grants from every new partition.
                    EXECUTE format(
                        'REVOKE ALL ON %I FROM PUBLIC, partner_app, customer_partner_app, '
                        'admin_partner_app, partner_worker', part
                    );
                    created := created + 1;
                END IF;
            END LOOP;
            RETURN created;
        END $$
    """)


def downgrade() -> None:
    op.execute("DROP FUNCTION IF EXISTS tj_ensure_monthly_partitions(text, int, int)")
    op.execute(
        f"ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE USAGE, SELECT ON SEQUENCES FROM {APP_ROLES}"
    )
    op.execute(
        f"ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE SELECT, INSERT, UPDATE, DELETE ON TABLES FROM {APP_ROLES}"
    )
    op.execute("DROP FUNCTION IF EXISTS tj_current_surface()")
    op.execute("DROP FUNCTION IF EXISTS tj_current_family()")
    op.execute("DROP FUNCTION IF EXISTS tj_current_org()")
