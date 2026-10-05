"""Family links and assignments (T-070, pulled forward for visibility scopes T-046).

Revision ID: 0005
Revises: 0004
Create Date: 2026-10-04
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

from app.core.migration_helpers import tenant_rls

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE partner_family_links (
            id uuid PRIMARY KEY,
            org_id uuid NOT NULL REFERENCES partner_organisations(id),
            family_id uuid NOT NULL,
            origin text NOT NULL CHECK (origin IN ('REFERRAL','CUSTOMER_INVITED','TIJORI_ASSIGNED','SERVICE_ENGAGEMENT')),
            status text NOT NULL DEFAULT 'PENDING_CUSTOMER_ACCEPTANCE'
                CHECK (status IN ('PENDING_CUSTOMER_ACCEPTANCE','ACTIVE','PAUSED','ENDED')),
            branch_id uuid REFERENCES partner_branches(id),
            invited_by uuid,
            invitation_display_name text,
            summary_scope jsonb,
            accepted_at timestamptz,
            ended_at timestamptz,
            ended_reason text,
            created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz,
            version integer NOT NULL DEFAULT 1
        )
    """)
    op.execute("CREATE INDEX ix_partner_family_links_org_id ON partner_family_links (org_id)")
    op.execute(
        "CREATE INDEX ix_partner_family_links_org_status_branch ON partner_family_links (org_id, status, branch_id)"
    )
    op.execute(
        "CREATE UNIQUE INDEX uq_partner_family_links_open ON partner_family_links (org_id, family_id) WHERE status <> 'ENDED'"
    )

    op.execute("""
        CREATE TABLE partner_family_assignments (
            id uuid PRIMARY KEY,
            org_id uuid NOT NULL REFERENCES partner_organisations(id),
            family_link_id uuid NOT NULL REFERENCES partner_family_links(id),
            user_id uuid REFERENCES partner_users(id),
            team_id uuid REFERENCES partner_teams(id),
            role text NOT NULL DEFAULT 'PRIMARY_ADVISOR' CHECK (role IN ('PRIMARY_ADVISOR','SUPPORT')),
            started_at timestamptz NOT NULL,
            ended_at timestamptz,
            assigned_by uuid,
            CHECK ((user_id IS NULL) <> (team_id IS NULL))
        )
    """)
    op.execute("CREATE INDEX ix_partner_family_assignments_org_id ON partner_family_assignments (org_id)")
    op.execute(
        "CREATE INDEX ix_pfa_user_active ON partner_family_assignments (user_id, family_link_id) WHERE ended_at IS NULL"
    )
    op.execute(
        "CREATE INDEX ix_pfa_team_active ON partner_family_assignments (team_id, family_link_id) WHERE ended_at IS NULL"
    )

    for table in ("partner_family_links", "partner_family_assignments"):
        for sql in tenant_rls(table):
            op.execute(sql)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS partner_family_assignments")
    op.execute("DROP TABLE IF EXISTS partner_family_links")
