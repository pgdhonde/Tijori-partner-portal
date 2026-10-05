"""Organisations, branches, teams, users, roles and capabilities (T-030, T-031, T-047).

Revision ID: 0003
Revises: 0002
Create Date: 2026-10-04
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from app.core.migration_helpers import APP_ROLES, tenant_rls

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ORG_STATUSES = "'DRAFT','SUBMITTED','UNDER_REVIEW','ADDITIONAL_INFO_REQUIRED','APPROVED','ACTIVE','SUSPENDED','REJECTED','TERMINATED'"
USER_STATUSES = "'INVITED','ACTIVE','LOCKED','DISABLED','OFFBOARDED'"
SCOPES = "'ORG','BRANCH','TEAM','ASSIGNED','NONE'"

PARTNER_TYPES = [
    ("CHARTERED_ACCOUNTANT", "Chartered Accountant"),
    ("LAWYER", "Lawyer"),
    ("WEALTH_MANAGER", "Wealth Manager"),
    ("INVESTMENT_ADVISOR", "Investment Advisor"),
    ("INSURANCE_ADVISOR", "Insurance Advisor"),
    ("FAMILY_OFFICE", "Family Office"),
    ("BANK", "Bank"),
    ("NBFC", "NBFC"),
    ("ESTATE_AGENT", "Estate Agent"),
    ("PROPERTY_CONSULTANT", "Builder / Property Consultant"),
    ("PROFESSIONAL_SERVICES", "Professional Service Provider"),
    ("CORPORATE_HR", "Corporate / HR Distribution"),
    ("RESIDENTIAL_SOCIETY", "Residential Society"),
    ("REFERRAL_PARTNER", "Referral Partner"),
    ("AFFINITY_PARTNER", "Affinity / Community Partner"),
]


def upgrade() -> None:
    op.execute(
        "CREATE TABLE partner_types (code text PRIMARY KEY, label text NOT NULL, active boolean NOT NULL DEFAULT true)"
    )
    op.execute(f"REVOKE INSERT, UPDATE, DELETE ON partner_types FROM {APP_ROLES}")
    insert = sa.text("INSERT INTO partner_types (code, label) VALUES (:code, :label)")
    for code, label in PARTNER_TYPES:
        op.get_bind().execute(insert, {"code": code, "label": label})

    op.execute(f"""
        CREATE TABLE partner_organisations (
            id uuid PRIMARY KEY,
            legal_name text NOT NULL CHECK (length(legal_name) BETWEEN 1 AND 200),
            display_name text NOT NULL CHECK (length(display_name) BETWEEN 1 AND 120),
            partner_type text NOT NULL REFERENCES partner_types(code),
            status text NOT NULL DEFAULT 'DRAFT' CHECK (status IN ({ORG_STATUSES})),
            verification_status text NOT NULL DEFAULT 'PENDING',
            activation_status text NOT NULL DEFAULT 'INACTIVE',
            tier_id uuid,
            authz_version integer NOT NULL DEFAULT 1,
            pan_enc bytea, pan_bidx bytea, gstin_enc bytea, gstin_bidx bytea,
            cin_llpin text, registration_no text,
            registered_address jsonb, office_locations jsonb, website text, primary_contact jsonb,
            phone text, email citext, professional_registrations jsonb,
            expertise text[], cities_served text[], languages text[],
            years_experience integer CHECK (years_experience BETWEEN 0 AND 150),
            client_base_desc text, suspended_reason text, terminated_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz,
            version integer NOT NULL DEFAULT 1
        )
    """)
    op.execute(
        "CREATE UNIQUE INDEX uq_partner_organisations_pan_bidx ON partner_organisations (pan_bidx) WHERE pan_bidx IS NOT NULL"
    )
    op.execute("CREATE INDEX ix_partner_organisations_status ON partner_organisations (status)")
    for sql in tenant_rls("partner_organisations", column="id"):
        op.execute(sql)

    op.execute("""
        CREATE TABLE partner_branches (
            id uuid PRIMARY KEY,
            org_id uuid NOT NULL REFERENCES partner_organisations(id),
            name text NOT NULL CHECK (length(name) BETWEEN 1 AND 120),
            city text, address jsonb, archived_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz,
            version integer NOT NULL DEFAULT 1,
            CONSTRAINT uq_partner_branches_org_name UNIQUE (org_id, name)
        )
    """)
    op.execute("CREATE INDEX ix_partner_branches_org_id ON partner_branches (org_id)")
    op.execute("""
        CREATE TABLE partner_teams (
            id uuid PRIMARY KEY,
            org_id uuid NOT NULL REFERENCES partner_organisations(id),
            branch_id uuid REFERENCES partner_branches(id),
            name text NOT NULL CHECK (length(name) BETWEEN 1 AND 120),
            archived_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz,
            version integer NOT NULL DEFAULT 1,
            CONSTRAINT uq_partner_teams_org_name UNIQUE (org_id, name)
        )
    """)
    op.execute("CREATE INDEX ix_partner_teams_org_id ON partner_teams (org_id)")

    op.execute(f"""
        CREATE TABLE partner_users (
            id uuid PRIMARY KEY,
            org_id uuid NOT NULL REFERENCES partner_organisations(id),
            email citext NOT NULL CHECK (length(email) BETWEEN 3 AND 254),
            email_verified_at timestamptz,
            full_name text NOT NULL CHECK (length(full_name) BETWEEN 1 AND 120),
            phone text,
            status text NOT NULL DEFAULT 'INVITED' CHECK (status IN ({USER_STATUSES})),
            password_hash text,
            failed_login_count integer NOT NULL DEFAULT 0,
            last_failed_login_at timestamptz,
            locked_until timestamptz,
            primary_branch_id uuid REFERENCES partner_branches(id),
            authz_version integer NOT NULL DEFAULT 1,
            offboarded_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz,
            version integer NOT NULL DEFAULT 1,
            CONSTRAINT uq_partner_users_email UNIQUE (email)
        )
    """)
    op.execute("CREATE INDEX ix_partner_users_org_id ON partner_users (org_id)")
    op.execute("CREATE INDEX ix_partner_users_org_status ON partner_users (org_id, status)")

    op.execute("""
        CREATE TABLE partner_team_members (
            id uuid PRIMARY KEY,
            org_id uuid NOT NULL REFERENCES partner_organisations(id),
            team_id uuid NOT NULL REFERENCES partner_teams(id),
            user_id uuid NOT NULL REFERENCES partner_users(id),
            added_at timestamptz NOT NULL,
            removed_at timestamptz
        )
    """)
    op.execute("CREATE INDEX ix_partner_team_members_org_id ON partner_team_members (org_id)")
    op.execute(
        "CREATE UNIQUE INDEX uq_partner_team_members_active ON partner_team_members (team_id, user_id) WHERE removed_at IS NULL"
    )

    for table in ("partner_branches", "partner_teams", "partner_users", "partner_team_members"):
        for sql in tenant_rls(table):
            op.execute(sql)

    # ---------------------------------------------------------------- roles and capabilities
    op.execute("""
        CREATE TABLE partner_capabilities (
            code text PRIMARY KEY,
            description text NOT NULL,
            phase integer NOT NULL,
            compliance_allowed boolean NOT NULL DEFAULT false,
            reserved_owner boolean NOT NULL DEFAULT false,
            requires_step_up boolean NOT NULL DEFAULT false
        )
    """)
    op.execute(f"""
        CREATE TABLE partner_roles (
            id uuid PRIMARY KEY,
            org_id uuid REFERENCES partner_organisations(id),
            code text NOT NULL,
            name text NOT NULL,
            is_builtin boolean NOT NULL DEFAULT false,
            definition_version integer NOT NULL DEFAULT 1,
            default_scope_type text NOT NULL CHECK (default_scope_type IN ({SCOPES})),
            created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz,
            CHECK (is_builtin = (org_id IS NULL))
        )
    """)
    op.execute(
        "CREATE UNIQUE INDEX uq_partner_roles_code ON partner_roles (coalesce(org_id, '00000000-0000-0000-0000-000000000000'::uuid), code)"
    )
    op.execute("""
        CREATE TABLE partner_role_capabilities (
            role_id uuid NOT NULL REFERENCES partner_roles(id),
            capability_code text NOT NULL REFERENCES partner_capabilities(code),
            CONSTRAINT pk_partner_role_capabilities PRIMARY KEY (role_id, capability_code)
        )
    """)
    # Catalogue and role definitions are seeded by migrations only (custom roles arrive in P2).
    op.execute(
        f"REVOKE INSERT, UPDATE, DELETE ON partner_capabilities, partner_role_capabilities, partner_roles FROM {APP_ROLES}"
    )
    op.execute("ALTER TABLE partner_roles ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE partner_roles FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY roles_visible ON partner_roles FOR SELECT USING (org_id IS NULL OR org_id = tj_current_org())"
    )

    op.execute(f"""
        CREATE TABLE partner_user_roles (
            id uuid PRIMARY KEY,
            org_id uuid NOT NULL REFERENCES partner_organisations(id),
            user_id uuid NOT NULL REFERENCES partner_users(id),
            role_id uuid NOT NULL REFERENCES partner_roles(id),
            scope_type text NOT NULL CHECK (scope_type IN ({SCOPES})),
            scope_id uuid,
            granted_by uuid,
            granted_at timestamptz NOT NULL,
            revoked_at timestamptz,
            CHECK ((scope_type IN ('BRANCH','TEAM')) = (scope_id IS NOT NULL))
        )
    """)
    op.execute("CREATE INDEX ix_partner_user_roles_org_id ON partner_user_roles (org_id)")
    op.execute(
        "CREATE INDEX ix_partner_user_roles_active ON partner_user_roles (user_id) WHERE revoked_at IS NULL"
    )
    for sql in tenant_rls("partner_user_roles"):
        op.execute(sql)


def downgrade() -> None:
    for table in (
        "partner_user_roles",
        "partner_role_capabilities",
        "partner_roles",
        "partner_capabilities",
        "partner_team_members",
        "partner_users",
        "partner_teams",
        "partner_branches",
        "partner_organisations",
        "partner_types",
    ):
        op.execute(f"DROP TABLE IF EXISTS {table}")
