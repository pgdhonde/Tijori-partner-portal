"""Onboarding, verifications, agreements, tiers and payout bank accounts (T-050–T-058).

Revision ID: 0010
Revises: 0009
Create Date: 2026-10-05

Admin access (design §7.7): ``admin_partner_app`` gets a cross-organisation *read* policy on the
tables a reviewer needs, valid only when the transaction declares the admin surface. Admin writes
still run with ``app.org_id`` set to the organisation being acted on, so the ordinary tenant
policy applies to every change.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from pathlib import Path

import sqlalchemy as sa
from alembic import op

from app.core.migration_helpers import APP_ROLES, tenant_rls

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SEEDS = Path(__file__).resolve().parents[2] / "seeds"
VERIFICATION_TYPES = "'PAN','GSTIN','CIN_LLPIN','PROFESSIONAL_REGISTRATION','BANK_ACCOUNT'"
VERIFICATION_STATUSES = "'PENDING','IN_REVIEW','VERIFIED','REJECTED','EXPIRED'"
AGREEMENT_KINDS = "'PARTNER_AGREEMENT','DPA','CODE_OF_CONDUCT'"
ADMIN_READABLE = (
    "partner_organisations",
    "partner_onboarding_applications",
    "partner_verifications",
    "partner_agreements",
    "partner_bank_accounts",
    "partner_users",
    "partner_user_roles",
    "partner_files",
)


def admin_read_policy(table: str) -> str:
    return (
        f"CREATE POLICY admin_read ON {table} FOR SELECT TO admin_partner_app "
        "USING (tj_current_surface() = 'admin')"
    )


def upgrade() -> None:
    # ---------------------------------------------------------------- tiers (T-057)
    op.execute("""
        CREATE TABLE partner_tiers (
            id uuid PRIMARY KEY,
            code text NOT NULL CHECK (code ~ '^[A-Z][A-Z0-9_]{1,30}$'),
            name text NOT NULL,
            version integer NOT NULL CHECK (version > 0),
            entitlements jsonb NOT NULL,
            status text NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE','RETIRED')),
            created_at timestamptz NOT NULL DEFAULT now(),
            created_by_admin uuid,
            CONSTRAINT uq_partner_tiers_code_version UNIQUE (code, version)
        )
    """)
    # Versioned records: a published version is never edited, only superseded (REQ-TIER-001).
    op.execute(f"REVOKE INSERT, UPDATE, DELETE ON partner_tiers FROM {APP_ROLES}")
    op.execute("GRANT INSERT, UPDATE (status) ON partner_tiers TO admin_partner_app")
    tiers = json.loads((SEEDS / "tiers.v1.json").read_text(encoding="utf-8"))
    insert_tier = sa.text(
        "INSERT INTO partner_tiers (id, code, name, version, entitlements) "
        "VALUES (CAST(:id AS uuid), :code, :name, :version, CAST(:ent AS jsonb))"
    )
    for tier in tiers["tiers"]:
        op.get_bind().execute(
            insert_tier,
            {
                "id": tier["id"],
                "code": tier["code"],
                "name": tier["name"],
                "version": tier["version"],
                "ent": json.dumps(tier["entitlements"]),
            },
        )
    op.execute(
        "ALTER TABLE partner_organisations ADD CONSTRAINT fk_partner_organisations_tier_id_partner_tiers "
        "FOREIGN KEY (tier_id) REFERENCES partner_tiers(id)"
    )

    # ---------------------------------------------------------------- onboarding application (T-050/T-051)
    op.execute("""
        CREATE TABLE partner_onboarding_applications (
            id uuid PRIMARY KEY,
            org_id uuid NOT NULL REFERENCES partner_organisations(id),
            sections jsonb NOT NULL DEFAULT '{}'::jsonb,
            section_status jsonb NOT NULL DEFAULT '{}'::jsonb,
            submitted_at timestamptz,
            review_questions jsonb,
            decision text CHECK (decision IN ('APPROVED','REJECTED')),
            decision_reason text,
            decided_by_admin uuid,
            decided_at timestamptz,
            training_attested_at timestamptz,
            training_attested_by_admin uuid,
            created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz,
            version integer NOT NULL DEFAULT 1,
            CONSTRAINT uq_partner_onboarding_applications_org_id UNIQUE (org_id)
        )
    """)

    # ---------------------------------------------------------------- verifications (T-052)
    op.execute(f"""
        CREATE TABLE partner_verifications (
            id uuid PRIMARY KEY,
            org_id uuid NOT NULL REFERENCES partner_organisations(id),
            type text NOT NULL CHECK (type IN ({VERIFICATION_TYPES})),
            status text NOT NULL DEFAULT 'PENDING' CHECK (status IN ({VERIFICATION_STATUSES})),
            method text NOT NULL DEFAULT 'PROVIDER' CHECK (method IN ('PROVIDER','MANUAL')),
            subject_hash bytea NOT NULL,
            provider text,
            provider_ref text,
            evidence_file_ids uuid[] NOT NULL DEFAULT '{{}}',
            reviewer_admin_id uuid,
            notes text CHECK (length(notes) <= 2000),
            attempts integer NOT NULL DEFAULT 0,
            verified_at timestamptz,
            expires_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz,
            version integer NOT NULL DEFAULT 1,
            CONSTRAINT uq_partner_verifications_org_type UNIQUE (org_id, type)
        )
    """)
    op.execute(
        "CREATE INDEX ix_partner_verifications_pending ON partner_verifications (status) "
        "WHERE status IN ('PENDING','IN_REVIEW')"
    )

    # ---------------------------------------------------------------- agreements (T-054)
    op.execute(f"""
        CREATE TABLE partner_agreement_templates (
            id uuid PRIMARY KEY,
            kind text NOT NULL CHECK (kind IN ({AGREEMENT_KINDS})),
            version integer NOT NULL CHECK (version > 0),
            title text NOT NULL,
            document_body text NOT NULL CHECK (length(document_body) BETWEEN 1 AND 200000),
            document_sha256 bytea NOT NULL CHECK (length(document_sha256) = 32),
            effective_at timestamptz NOT NULL,
            requires_reacceptance boolean NOT NULL DEFAULT false,
            status text NOT NULL DEFAULT 'DRAFT' CHECK (status IN ('DRAFT','PUBLISHED','RETIRED')),
            created_at timestamptz NOT NULL DEFAULT now(),
            created_by_admin uuid,
            CONSTRAINT uq_partner_agreement_templates_kind_version UNIQUE (kind, version),
            CHECK (sha256(convert_to(document_body, 'UTF8')) = document_sha256)
        )
    """)
    op.execute(f"REVOKE INSERT, UPDATE, DELETE ON partner_agreement_templates FROM {APP_ROLES}")
    op.execute("GRANT INSERT, UPDATE (status) ON partner_agreement_templates TO admin_partner_app")
    insert_template = sa.text(
        "INSERT INTO partner_agreement_templates "
        "(id, kind, version, title, document_body, document_sha256, effective_at, status) "
        "VALUES (CAST(:id AS uuid), :kind, :version, :title, :body, :sha, now(), 'PUBLISHED')"
    )
    agreements = json.loads((SEEDS / "agreements.v1.json").read_text(encoding="utf-8"))
    for item in agreements["templates"]:
        body = (SEEDS / item["document"]).read_text(encoding="utf-8")
        op.get_bind().execute(
            insert_template,
            {
                "id": item["id"],
                "kind": item["kind"],
                "version": item["version"],
                "title": item["title"],
                "body": body,
                "sha": hashlib.sha256(body.encode()).digest(),
            },
        )
    op.execute("""
        CREATE TABLE partner_agreements (
            id uuid PRIMARY KEY,
            org_id uuid NOT NULL REFERENCES partner_organisations(id),
            template_id uuid NOT NULL REFERENCES partner_agreement_templates(id),
            accepted_by uuid NOT NULL REFERENCES partner_users(id),
            accepted_at timestamptz NOT NULL,
            ip_prefix text,
            document_sha256 bytea NOT NULL,
            CONSTRAINT uq_partner_agreements_org_template UNIQUE (org_id, template_id)
        )
    """)
    # Acceptances are evidence: insert-only for the app (REQ-ONB-007).
    op.execute(f"REVOKE UPDATE, DELETE ON partner_agreements FROM {APP_ROLES}")

    # ---------------------------------------------------------------- payout bank account (T-058)
    op.execute("""
        CREATE TABLE partner_bank_accounts (
            id uuid PRIMARY KEY,
            org_id uuid NOT NULL REFERENCES partner_organisations(id),
            account_holder text NOT NULL CHECK (length(account_holder) BETWEEN 1 AND 120),
            account_no_enc bytea NOT NULL,
            ifsc text NOT NULL CHECK (ifsc ~ '^[A-Z]{4}0[A-Z0-9]{6}$'),
            last4 text NOT NULL CHECK (last4 ~ '^[0-9]{4}$'),
            verification_id uuid REFERENCES partner_verifications(id),
            status text NOT NULL DEFAULT 'PENDING_VERIFICATION'
                CHECK (status IN ('PENDING_VERIFICATION','VERIFIED','REJECTED','REPLACED')),
            created_by uuid NOT NULL,
            created_at timestamptz NOT NULL,
            replaced_at timestamptz
        )
    """)
    op.execute(
        "CREATE UNIQUE INDEX uq_partner_bank_accounts_current ON partner_bank_accounts (org_id) "
        "WHERE status <> 'REPLACED'"
    )
    # The encrypted account number is readable only by the payout worker (P2): API roles get a
    # column list that leaves it out, so not even a bug in an API handler can return it.
    readable = "id, org_id, account_holder, ifsc, last4, verification_id, status, created_by, created_at, replaced_at"
    op.execute(
        "REVOKE SELECT ON partner_bank_accounts FROM partner_app, customer_partner_app, admin_partner_app"
    )
    op.execute(f"GRANT SELECT ({readable}) ON partner_bank_accounts TO partner_app, admin_partner_app")
    op.execute("REVOKE ALL ON partner_bank_accounts FROM customer_partner_app")

    for table in (
        "partner_onboarding_applications",
        "partner_verifications",
        "partner_agreements",
        "partner_bank_accounts",
    ):
        op.execute(f"CREATE INDEX ix_{table}_org_id ON {table} (org_id)")
        for sql in tenant_rls(table):
            op.execute(sql)
    for table in ADMIN_READABLE:
        op.execute(admin_read_policy(table))


def downgrade() -> None:
    for table in ADMIN_READABLE:
        op.execute(f"DROP POLICY IF EXISTS admin_read ON {table}")
    for table in (
        "partner_bank_accounts",
        "partner_agreements",
        "partner_agreement_templates",
        "partner_verifications",
        "partner_onboarding_applications",
    ):
        op.execute(f"DROP TABLE IF EXISTS {table}")
    op.execute(
        "ALTER TABLE partner_organisations DROP CONSTRAINT IF EXISTS fk_partner_organisations_tier_id_partner_tiers"
    )
    op.execute("DROP TABLE IF EXISTS partner_tiers")
