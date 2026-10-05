"""Families: link invitations, snapshots, readiness history, checklists (T-070–T-079).

Revision ID: 0012
Revises: 0011
Create Date: 2026-10-05

Access model added here:

* ``customer_partner_app`` sees links of the family in ``app.family_id`` only, and the public
  identity columns of organisations linked to that family.
* ``partner_worker`` may read links across organisations when the transaction declares
  ``app.surface = 'system'``. Core events name a family, not an organisation, so the projection
  and checklist workers must find every organisation linked to it (design §7.7 SystemContext).
* Claiming an invitation sent to someone who was not yet a customer runs through one narrow
  SECURITY DEFINER function, because such a link has no family until it is claimed.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path

import sqlalchemy as sa
from alembic import op

from app.core.migration_helpers import tenant_rls

revision: str = "0012"
down_revision: str | None = "0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SEEDS = Path(__file__).resolve().parents[2] / "seeds"
DEFAULT_TEMPLATE_ID = "3f5d2c4e-9b1a-5c7d-8e2f-0a1b2c3d4e5f"
NEW_TABLES = (
    "partner_family_snapshots",
    "partner_readiness_history",
    "partner_family_checklists",
    "partner_family_checklist_items",
    "partner_checklist_comments",
)
ORG_PUBLIC_COLUMNS = "id, display_name, partner_type, status, verification_status, tier_id"


def upgrade() -> None:
    # ---------------------------------------------------------------- links: invitations and consent record
    op.execute("ALTER TABLE partner_family_links ALTER COLUMN family_id DROP NOT NULL")
    op.execute("""
        ALTER TABLE partner_family_links
            ADD COLUMN invitation_contact_enc bytea,
            ADD COLUMN invitation_contact_bidx bytea,
            ADD COLUMN invitation_message text CHECK (length(invitation_message) <= 500),
            ADD COLUMN purpose_code text,
            ADD COLUMN claim_token_hash bytea,
            ADD COLUMN invitation_expires_at timestamptz,
            ADD COLUMN accepted_by_customer_id uuid,
            ADD COLUMN approval_ref text,
            ADD COLUMN referral_id uuid,
            ADD COLUMN paused_at timestamptz
    """)
    # A link without a family is only ever a pending invitation.
    op.execute(
        "ALTER TABLE partner_family_links ADD CONSTRAINT ck_partner_family_links_family_when_linked "
        "CHECK (family_id IS NOT NULL OR status IN ('PENDING_CUSTOMER_ACCEPTANCE','ENDED'))"
    )
    op.execute(
        "CREATE UNIQUE INDEX uq_partner_family_links_open_invite ON partner_family_links "
        "(org_id, invitation_contact_bidx) WHERE status = 'PENDING_CUSTOMER_ACCEPTANCE'"
    )
    op.execute("CREATE INDEX ix_partner_family_links_family ON partner_family_links (family_id)")
    op.execute(
        "CREATE INDEX ix_partner_family_links_expiry ON partner_family_links (invitation_expires_at) "
        "WHERE status = 'PENDING_CUSTOMER_ACCEPTANCE'"
    )
    op.execute("""
        CREATE POLICY customer_family ON partner_family_links TO customer_partner_app
        USING (family_id = tj_current_family()) WITH CHECK (family_id = tj_current_family())
    """)
    op.execute("""
        CREATE POLICY worker_system_read ON partner_family_links FOR SELECT TO partner_worker
        USING (tj_current_surface() = 'system')
    """)
    # Customers decide on links; they never create, delete or re-point them.
    op.execute("REVOKE INSERT, UPDATE, DELETE ON partner_family_links FROM customer_partner_app")
    op.execute(
        "GRANT UPDATE (status, summary_scope, accepted_by_customer_id, accepted_at, approval_ref, "
        "paused_at, ended_at, ended_reason, updated_at, version) ON partner_family_links TO customer_partner_app"
    )
    # Customers see only the public identity of organisations linked to their family.
    op.execute("REVOKE ALL ON partner_organisations FROM customer_partner_app")
    op.execute(f"GRANT SELECT ({ORG_PUBLIC_COLUMNS}) ON partner_organisations TO customer_partner_app")
    op.execute("""
        CREATE POLICY customer_linked_orgs ON partner_organisations FOR SELECT TO customer_partner_app
        USING (EXISTS (SELECT 1 FROM partner_family_links l
                       WHERE l.org_id = partner_organisations.id AND l.family_id = tj_current_family()))
    """)

    op.execute("GRANT CREATE ON SCHEMA public TO partner_rls_definer")
    op.execute("GRANT SELECT, UPDATE (family_id) ON partner_family_links TO partner_rls_definer")
    op.execute("""
        CREATE FUNCTION tj_claim_family_link(p_link uuid, p_token_hash bytea, p_family uuid)
        RETURNS uuid LANGUAGE sql SECURITY DEFINER
        SET search_path = public, pg_temp
        AS $$
            UPDATE partner_family_links
               SET family_id = p_family
             WHERE id = p_link
               AND family_id IS NULL
               AND status = 'PENDING_CUSTOMER_ACCEPTANCE'
               AND invitation_expires_at > now()
               AND claim_token_hash = p_token_hash
               AND NOT EXISTS (SELECT 1 FROM partner_family_links o
                               WHERE o.org_id = partner_family_links.org_id
                                 AND o.family_id = p_family AND o.status <> 'ENDED')
            RETURNING org_id
        $$
    """)
    op.execute("ALTER FUNCTION tj_claim_family_link(uuid, bytea, uuid) OWNER TO partner_rls_definer")
    op.execute("REVOKE CREATE ON SCHEMA public FROM partner_rls_definer")
    op.execute("REVOKE ALL ON FUNCTION tj_claim_family_link(uuid, bytea, uuid) FROM PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION tj_claim_family_link(uuid, bytea, uuid) TO customer_partner_app")

    op.execute("""
        CREATE POLICY worker_system_read ON partner_family_assignments FOR SELECT TO partner_worker
        USING (tj_current_surface() = 'system')
    """)

    # ---------------------------------------------------------------- snapshot projection (T-072)
    op.execute("""
        CREATE TABLE partner_family_snapshots (
            family_link_id uuid PRIMARY KEY REFERENCES partner_family_links(id),
            org_id uuid NOT NULL REFERENCES partner_organisations(id),
            display_name text NOT NULL,
            primary_contact_name text,
            plan_code text,
            city text,
            members_count integer,
            readiness_overall integer CHECK (readiness_overall BETWEEN 0 AND 100),
            readiness_sort integer NOT NULL DEFAULT -1,
            categories_completed text[],
            onboarding_stage text,
            open_tasks integer NOT NULL DEFAULT 0,
            missing_info_count integer NOT NULL DEFAULT 0,
            open_requests integer NOT NULL DEFAULT 0,
            active_grants integer NOT NULL DEFAULT 0,
            expiring_grants integer NOT NULL DEFAULT 0,
            last_interaction_at timestamptz NOT NULL,
            next_action_code text,
            next_action_due timestamptz,
            permission_status text NOT NULL DEFAULT 'NONE'
                CHECK (permission_status IN ('NONE','PENDING','ACTIVE','ACTIVE_EXPIRING')),
            referral_source text,
            profile_version bigint NOT NULL DEFAULT 0,
            readiness_computed_at timestamptz,
            updated_at timestamptz NOT NULL
        )
    """)
    op.execute("CREATE INDEX ix_partner_family_snapshots_org_id ON partner_family_snapshots (org_id)")
    op.execute(
        "CREATE INDEX ix_pfs_org_readiness ON partner_family_snapshots (org_id, readiness_sort, family_link_id)"
    )
    op.execute(
        "CREATE INDEX ix_pfs_org_interaction ON partner_family_snapshots "
        "(org_id, last_interaction_at DESC, family_link_id)"
    )
    op.execute(
        "CREATE INDEX ix_pfs_name_trgm ON partner_family_snapshots USING gin (display_name gin_trgm_ops)"
    )
    op.execute(
        "CREATE INDEX ix_pfs_contact_trgm ON partner_family_snapshots USING gin (primary_contact_name gin_trgm_ops)"
    )

    # ---------------------------------------------------------------- readiness history (T-076)
    op.execute("""
        CREATE TABLE partner_readiness_history (
            id uuid PRIMARY KEY,
            org_id uuid NOT NULL REFERENCES partner_organisations(id),
            family_id uuid NOT NULL,
            computed_at timestamptz NOT NULL,
            overall integer NOT NULL CHECK (overall BETWEEN 0 AND 100),
            scores jsonb NOT NULL,
            CONSTRAINT uq_partner_readiness_history_point UNIQUE (org_id, family_id, computed_at)
        )
    """)
    op.execute(
        "CREATE INDEX ix_partner_readiness_history_family ON partner_readiness_history "
        "(org_id, family_id, computed_at DESC)"
    )

    # ---------------------------------------------------------------- checklists (T-077, T-078)
    op.execute("""
        CREATE TABLE partner_onboarding_templates (
            id uuid PRIMARY KEY,
            org_id uuid REFERENCES partner_organisations(id),
            code text NOT NULL,
            version integer NOT NULL CHECK (version > 0),
            items jsonb NOT NULL,
            status text NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE','RETIRED')),
            created_at timestamptz NOT NULL DEFAULT now()
        )
    """)
    op.execute(
        "CREATE UNIQUE INDEX uq_partner_onboarding_templates_version ON partner_onboarding_templates "
        "(coalesce(org_id, '00000000-0000-0000-0000-000000000000'::uuid), code, version)"
    )
    template = json.loads((SEEDS / "checklist-templates" / "default.v1.json").read_text(encoding="utf-8"))
    op.get_bind().execute(
        sa.text(
            "INSERT INTO partner_onboarding_templates (id, org_id, code, version, items) "
            "VALUES (CAST(:id AS uuid), NULL, :code, :version, CAST(:items AS jsonb))"
        ),
        {
            "id": DEFAULT_TEMPLATE_ID,
            "code": template["code"],
            "version": template["version"],
            "items": json.dumps(template["items"]),
        },
    )
    # RLS after seeding: FORCE applies to the table owner too.
    op.execute("ALTER TABLE partner_onboarding_templates ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE partner_onboarding_templates FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY templates_visible ON partner_onboarding_templates FOR SELECT "
        "USING (org_id IS NULL OR org_id = tj_current_org())"
    )
    op.execute(
        "REVOKE INSERT, UPDATE, DELETE ON partner_onboarding_templates "
        "FROM partner_app, customer_partner_app, admin_partner_app, partner_worker"
    )
    op.execute("""
        CREATE TABLE partner_family_checklists (
            id uuid PRIMARY KEY,
            org_id uuid NOT NULL REFERENCES partner_organisations(id),
            family_link_id uuid NOT NULL REFERENCES partner_family_links(id),
            template_id uuid NOT NULL REFERENCES partner_onboarding_templates(id),
            template_version integer NOT NULL,
            created_at timestamptz NOT NULL,
            CONSTRAINT uq_partner_family_checklists_link UNIQUE (family_link_id)
        )
    """)
    op.execute("""
        CREATE TABLE partner_family_checklist_items (
            id uuid PRIMARY KEY,
            org_id uuid NOT NULL REFERENCES partner_organisations(id),
            checklist_id uuid NOT NULL REFERENCES partner_family_checklists(id),
            item_code text NOT NULL,
            position integer NOT NULL,
            label text NOT NULL,
            source text NOT NULL CHECK (source IN ('SYSTEM_SIGNAL','PARTNER_REVIEW')),
            signal text,
            status text NOT NULL DEFAULT 'PENDING' CHECK (status IN ('PENDING','DONE','REVIEWED')),
            due_at timestamptz,
            assigned_to uuid REFERENCES partner_users(id),
            completed_at timestamptz,
            reviewed_by uuid REFERENCES partner_users(id),
            reviewed_at timestamptz,
            last_reminder_at timestamptz,
            version integer NOT NULL DEFAULT 1,
            CONSTRAINT uq_partner_family_checklist_items_code UNIQUE (checklist_id, item_code),
            CHECK ((source = 'SYSTEM_SIGNAL') = (signal IS NOT NULL))
        )
    """)
    op.execute("""
        CREATE TABLE partner_checklist_comments (
            id uuid PRIMARY KEY,
            org_id uuid NOT NULL REFERENCES partner_organisations(id),
            item_id uuid NOT NULL REFERENCES partner_family_checklist_items(id),
            author_id uuid NOT NULL REFERENCES partner_users(id),
            body text NOT NULL CHECK (length(body) BETWEEN 1 AND 2000),
            created_at timestamptz NOT NULL
        )
    """)
    for table in NEW_TABLES:
        if table != "partner_family_snapshots":
            op.execute(f"CREATE INDEX ix_{table}_org_id ON {table} (org_id)")
        for sql in tenant_rls(table):
            op.execute(sql)
        op.execute(f"REVOKE ALL ON {table} FROM customer_partner_app, admin_partner_app")
    op.execute("REVOKE UPDATE, DELETE ON partner_checklist_comments FROM partner_app")


def downgrade() -> None:
    for table in (
        "partner_checklist_comments",
        "partner_family_checklist_items",
        "partner_family_checklists",
        "partner_onboarding_templates",
        "partner_readiness_history",
        "partner_family_snapshots",
    ):
        op.execute(f"DROP TABLE IF EXISTS {table}")
    op.execute("DROP POLICY IF EXISTS worker_system_read ON partner_family_assignments")
    op.execute("DROP FUNCTION IF EXISTS tj_claim_family_link(uuid, bytea, uuid)")
    op.execute("DROP POLICY IF EXISTS customer_linked_orgs ON partner_organisations")
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON partner_organisations TO customer_partner_app")
    op.execute("DROP POLICY IF EXISTS worker_system_read ON partner_family_links")
    op.execute("DROP POLICY IF EXISTS customer_family ON partner_family_links")
    op.execute("DROP INDEX IF EXISTS ix_partner_family_links_expiry")
    op.execute("DROP INDEX IF EXISTS ix_partner_family_links_family")
    op.execute("DROP INDEX IF EXISTS uq_partner_family_links_open_invite")
    op.execute(
        "ALTER TABLE partner_family_links DROP CONSTRAINT IF EXISTS ck_partner_family_links_family_when_linked"
    )
    op.execute("""
        ALTER TABLE partner_family_links
            DROP COLUMN IF EXISTS invitation_contact_enc, DROP COLUMN IF EXISTS invitation_contact_bidx,
            DROP COLUMN IF EXISTS invitation_message, DROP COLUMN IF EXISTS purpose_code,
            DROP COLUMN IF EXISTS claim_token_hash, DROP COLUMN IF EXISTS invitation_expires_at,
            DROP COLUMN IF EXISTS accepted_by_customer_id, DROP COLUMN IF EXISTS approval_ref,
            DROP COLUMN IF EXISTS referral_id, DROP COLUMN IF EXISTS paused_at
    """)
