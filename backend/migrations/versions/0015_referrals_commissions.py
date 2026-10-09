"""Referral codes, clicks, attribution and the commission ledger (T-115 – T-121).

Revision ID: 0015
Revises: 0014
Create Date: 2026-10-09

* ``partner_referral_codes`` belong to one organisation. The public click endpoint does not know
  the organisation yet, so one SECURITY DEFINER function returns a single code's IDs and statuses
  by its exact code, and nothing else (the same pattern as ``auth_find_login``).
* ``partner_referral_events`` is monthly partitioned and append-only. Click rows hold only the
  edge's salted visitor hash and bot score: never an IP or user agent (REQ-REF-004). Payment,
  renewal and refund rows hold the payment's amount net of tax (refunds negative), from which
  "revenue generated" is summed.
* ``partner_referrals`` is one locked attribution per customer, across every organisation
  (REQ-REF-003). Subscription events name a customer, not an organisation, so the worker reads
  it in system context.
* Attribution rules and commission plans are platform configuration: every version is kept, and a
  published plan's rules can never change (a trigger refuses it, PRIN-09).
* ``partner_commissions`` is the ledger. Amounts are integer paise and immutable; only the status
  columns can be updated, by the worker and the admin surface (REQ-COMM-003). Corrections are new
  REVERSAL or ADJUSTMENT rows.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path

import sqlalchemy as sa
from alembic import op

from app.core.migration_helpers import tenant_rls

revision: str = "0015"
down_revision: str | None = "0014"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SEEDS = Path(__file__).resolve().parents[2] / "seeds"
ATTRIBUTION_SEED_ID = "0d6f3a2e-7c41-5e0b-9b7d-2f5a1c8e4b11"
NOT_FOR = "customer_partner_app"
STAGES = "'SIGNUP','ACTIVATION','SUBSCRIPTION','PAYMENT','RENEWAL'"
EVENT_TYPES = "'CLICK','LEAD','SIGNUP','ACTIVATION','SUBSCRIPTION','PAYMENT','RENEWAL','REFUND','COMMISSION'"
CODE_RE = "^[0-9A-HJKMNP-TV-Z]{8}$"  # Crockford base32
CAMPAIGN_RE = "^[A-Z0-9][A-Z0-9_-]{1,39}$"


def admin_read(table: str) -> str:
    return (
        f"CREATE POLICY admin_read ON {table} FOR SELECT TO admin_partner_app "
        "USING (tj_current_surface() = 'admin')"
    )


def worker_read(table: str) -> str:
    return (
        f"CREATE POLICY worker_system_read ON {table} FOR SELECT TO partner_worker "
        "USING (tj_current_surface() = 'system')"
    )


def upgrade() -> None:  # noqa: PLR0915 - one migration per milestone
    # ---------------------------------------------------------------- referral codes (T-115)
    op.execute(f"""
        CREATE TABLE partner_referral_codes (
            id uuid PRIMARY KEY,
            org_id uuid NOT NULL REFERENCES partner_organisations(id),
            code text NOT NULL UNIQUE CHECK (code ~ '{CODE_RE}'),
            kind text NOT NULL CHECK (kind IN ('DEFAULT','CAMPAIGN','USER')),
            campaign_code text CHECK (campaign_code ~ '{CAMPAIGN_RE}'),
            owner_user_id uuid REFERENCES partner_users(id),
            label text CHECK (length(label) BETWEEN 1 AND 80),
            status text NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE','DISABLED')),
            created_by uuid REFERENCES partner_users(id),
            created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz,
            version integer NOT NULL DEFAULT 1,
            CHECK ((kind = 'CAMPAIGN') = (campaign_code IS NOT NULL)),
            CHECK ((kind = 'USER') = (owner_user_id IS NOT NULL))
        )
    """)
    op.execute("CREATE UNIQUE INDEX uq_prc_default ON partner_referral_codes (org_id) WHERE kind = 'DEFAULT'")
    op.execute("CREATE INDEX ix_prc_org ON partner_referral_codes (org_id, status)")

    # ---------------------------------------------------------------- referral events (T-116)
    op.execute(f"""
        CREATE TABLE partner_referral_events (
            id uuid NOT NULL,
            org_id uuid NOT NULL,
            code_id uuid NOT NULL,
            referral_id uuid,
            type text NOT NULL CHECK (type IN ({EVENT_TYPES})),
            occurred_at timestamptz NOT NULL,
            visitor_hash text CHECK (visitor_hash ~ '^[0-9a-f]{{64}}$'),
            bot_score smallint CHECK (bot_score BETWEEN 1 AND 99),
            campaign_code text CHECK (campaign_code ~ '{CAMPAIGN_RE}'),
            source_event_id uuid,
            net_minor bigint,
            CONSTRAINT pk_partner_referral_events PRIMARY KEY (id, occurred_at),
            CHECK ((type = 'CLICK') = (visitor_hash IS NOT NULL)),
            CHECK ((type IN ('PAYMENT','RENEWAL','REFUND')) = (net_minor IS NOT NULL)),
            CHECK (type <> 'REFUND' OR net_minor <= 0)
        ) PARTITION BY RANGE (occurred_at)
    """)
    op.execute(
        "CREATE UNIQUE INDEX uq_pre_source ON partner_referral_events (source_event_id, occurred_at) "
        "WHERE source_event_id IS NOT NULL"
    )
    op.execute(
        "CREATE INDEX ix_pre_dedupe ON partner_referral_events (code_id, visitor_hash, occurred_at DESC) "
        "WHERE type = 'CLICK'"
    )
    op.execute("CREATE INDEX ix_pre_funnel ON partner_referral_events (org_id, type, occurred_at)")
    op.execute("SELECT tj_ensure_monthly_partitions('partner_referral_events', 1, 3)")

    # ---------------------------------------------------------------- attribution (T-117)
    op.execute("""
        CREATE TABLE partner_attribution_rules (
            id uuid PRIMARY KEY,
            version integer NOT NULL UNIQUE CHECK (version > 0),
            rule jsonb NOT NULL CHECK (pg_column_size(rule) <= 8192),
            effective_from timestamptz NOT NULL,
            status text NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE','RETIRED')),
            created_at timestamptz NOT NULL DEFAULT now(),
            created_by_admin uuid
        )
    """)
    seed = json.loads((SEEDS / "attribution.v1.json").read_text(encoding="utf-8"))
    op.get_bind().execute(
        sa.text(
            "INSERT INTO partner_attribution_rules (id, version, rule, effective_from) "
            "VALUES (CAST(:id AS uuid), :version, CAST(:rule AS jsonb), '2026-01-01T00:00:00Z')"
        ),
        {"id": ATTRIBUTION_SEED_ID, "version": seed["version"], "rule": json.dumps(seed["rule"])},
    )
    op.execute(f"""
        CREATE TABLE partner_referrals (
            id uuid PRIMARY KEY,
            org_id uuid NOT NULL REFERENCES partner_organisations(id),
            code_id uuid NOT NULL REFERENCES partner_referral_codes(id),
            click_id uuid,
            customer_id uuid NOT NULL,
            family_id uuid,
            stage text NOT NULL CHECK (stage IN ({STAGES})),
            attribution_rule_id uuid NOT NULL REFERENCES partner_attribution_rules(id),
            attribution_rule_version integer NOT NULL,
            attribution_inputs jsonb NOT NULL CHECK (pg_column_size(attribution_inputs) <= 2048),
            attributed_at timestamptz NOT NULL,
            locked boolean NOT NULL DEFAULT true,
            flagged_reason text CHECK (flagged_reason ~ '^[A-Z][A-Z_]{{2,40}}$'),
            plan_code text CHECK (plan_code ~ '^[A-Z][A-Z0-9_]{{1,40}}$'),
            first_paid_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz,
            version integer NOT NULL DEFAULT 1
        )
    """)
    op.execute("CREATE UNIQUE INDEX uq_pr_customer ON partner_referrals (customer_id) WHERE locked")
    op.execute("CREATE INDEX ix_pr_org ON partner_referrals (org_id, attributed_at DESC)")
    op.execute("CREATE INDEX ix_pr_code ON partner_referrals (code_id, stage)")

    # ---------------------------------------------------------------- commission plans (T-119)
    op.execute("""
        CREATE TABLE partner_commission_plans (
            id uuid PRIMARY KEY,
            code text NOT NULL CHECK (code ~ '^[A-Z][A-Z0-9_]{1,40}$'),
            version integer NOT NULL CHECK (version > 0),
            name text NOT NULL CHECK (length(name) BETWEEN 1 AND 120),
            rules jsonb NOT NULL CHECK (pg_column_size(rules) <= 32768),
            status text NOT NULL DEFAULT 'DRAFT' CHECK (status IN ('DRAFT','PUBLISHED','RETIRED')),
            published_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now(),
            created_by_admin uuid,
            CONSTRAINT uq_pcp_code_version UNIQUE (code, version),
            CHECK ((status = 'DRAFT') = (published_at IS NULL))
        )
    """)
    # Published rules are evidence for every entry computed with them (REQ-COMM-006).
    op.execute("""
        CREATE FUNCTION tj_commission_plan_immutable() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            IF OLD.status <> 'DRAFT' AND (NEW.rules IS DISTINCT FROM OLD.rules
                                          OR NEW.code IS DISTINCT FROM OLD.code
                                          OR NEW.version IS DISTINCT FROM OLD.version) THEN
                RAISE EXCEPTION 'published commission plans are immutable' USING ERRCODE = 'check_violation';
            END IF;
            IF OLD.status = 'RETIRED' AND NEW.status <> 'RETIRED' THEN
                RAISE EXCEPTION 'a retired commission plan cannot be republished' USING ERRCODE = 'check_violation';
            END IF;
            RETURN NEW;
        END $$
    """)
    op.execute(
        "CREATE TRIGGER trg_pcp_immutable BEFORE UPDATE ON partner_commission_plans "
        "FOR EACH ROW EXECUTE FUNCTION tj_commission_plan_immutable()"
    )
    plan = json.loads((SEEDS / "commission-plans.v1.json").read_text(encoding="utf-8"))
    op.get_bind().execute(
        sa.text(
            "INSERT INTO partner_commission_plans (id, code, version, name, rules, status, published_at) "
            "VALUES (CAST(:id AS uuid), :code, 1, :name, CAST(:rules AS jsonb), 'PUBLISHED', "
            "'2026-01-01T00:00:00Z')"
        ),
        {"id": plan["id"], "code": plan["code"], "name": plan["name"], "rules": json.dumps(plan["rules"])},
    )
    op.execute(f"""
        CREATE TABLE partner_commission_plan_assignments (
            id uuid PRIMARY KEY,
            plan_id uuid NOT NULL REFERENCES partner_commission_plans(id),
            org_id uuid REFERENCES partner_organisations(id),
            tier_code text CHECK (tier_code ~ '^[A-Z][A-Z0-9_]{{1,40}}$'),
            campaign_code text CHECK (campaign_code ~ '{CAMPAIGN_RE}'),
            effective_from timestamptz NOT NULL,
            effective_to timestamptz,
            created_at timestamptz NOT NULL DEFAULT now(),
            created_by_admin uuid,
            CHECK (num_nonnulls(org_id, tier_code, campaign_code) = 1),
            CHECK (effective_to IS NULL OR effective_to > effective_from)
        )
    """)
    op.execute("CREATE INDEX ix_pcpa_org ON partner_commission_plan_assignments (org_id, effective_from)")
    for i, tier in enumerate(plan["tiers"]):
        op.get_bind().execute(
            sa.text(
                "INSERT INTO partner_commission_plan_assignments (id, plan_id, tier_code, effective_from) "
                "VALUES (CAST(:id AS uuid), CAST(:plan AS uuid), :tier, '2026-01-01T00:00:00Z')"
            ),
            {"id": plan["assignment_ids"][i], "plan": plan["id"], "tier": tier},
        )

    # ---------------------------------------------------------------- ledger (T-120, T-121)
    op.execute("""
        CREATE TABLE partner_commissions (
            id uuid PRIMARY KEY,
            org_id uuid NOT NULL REFERENCES partner_organisations(id),
            referral_id uuid NOT NULL REFERENCES partner_referrals(id),
            source_event_id uuid NOT NULL,
            source_type text NOT NULL CHECK (source_type IN
                ('SUBSCRIPTION_PAID','SUBSCRIPTION_RENEWED','SUBSCRIPTION_REFUNDED')),
            source_ref text NOT NULL CHECK (source_ref ~ '^[A-Za-z0-9_-]{1,80}$'),
            occurred_at timestamptz NOT NULL,
            plan_id uuid NOT NULL REFERENCES partner_commission_plans(id),
            plan_version integer NOT NULL,
            line_id text NOT NULL CHECK (line_id ~ '^[a-z][a-z0-9_]{0,40}$'),
            entry_type text NOT NULL CHECK (entry_type IN ('ACCRUAL','REVERSAL','ADJUSTMENT')),
            amount_minor bigint NOT NULL,
            basis_minor bigint NOT NULL CHECK (basis_minor >= 0),
            currency text NOT NULL CHECK (currency = 'INR'),
            status text NOT NULL CHECK (status IN ('PENDING','APPROVED','ON_HOLD','REVERSED','PAID')),
            hold_until timestamptz NOT NULL,
            held_from text CHECK (held_from IN ('PENDING','APPROVED')),
            hold_reason text CHECK (hold_reason ~ '^[A-Z][A-Z_]{2,40}$'),
            approved_at timestamptz,
            reverses_id uuid REFERENCES partner_commissions(id),
            payout_item_id uuid,
            inputs_hash text NOT NULL CHECK (inputs_hash ~ '^[0-9a-f]{64}$'),
            created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz,
            CONSTRAINT uq_pc_idempotency UNIQUE (source_event_id, plan_id, plan_version, line_id, entry_type),
            CHECK ((entry_type = 'ACCRUAL') = (amount_minor > 0)),
            CHECK ((entry_type = 'ACCRUAL') = (reverses_id IS NULL)),
            CHECK ((status = 'ON_HOLD') = (held_from IS NOT NULL))
        )
    """)
    op.execute("CREATE INDEX ix_pc_org ON partner_commissions (org_id, status, occurred_at DESC)")
    op.execute("CREATE INDEX ix_pc_due ON partner_commissions (hold_until) WHERE status = 'PENDING'")
    op.execute("CREATE INDEX ix_pc_source ON partner_commissions (referral_id, source_ref)")

    # ---------------------------------------------------------------- privileges and RLS
    for table in (
        "partner_referral_codes",
        "partner_referral_events",
        "partner_referrals",
        "partner_commissions",
    ):
        for sql in tenant_rls(table):
            op.execute(sql)
        op.execute(f"REVOKE ALL ON {table} FROM {NOT_FOR}")
        op.execute(admin_read(table))
    for table in ("partner_referrals", "partner_commissions"):
        op.execute(worker_read(table))
    op.execute(
        "REVOKE UPDATE, DELETE ON partner_referral_events FROM partner_app, partner_worker, admin_partner_app"
    )
    op.execute("REVOKE DELETE ON partner_referral_codes FROM partner_app, partner_worker, admin_partner_app")
    # Referrals are written by the worker only; partners read them.
    op.execute("REVOKE INSERT, UPDATE, DELETE ON partner_referrals FROM partner_app, admin_partner_app")
    op.execute("REVOKE DELETE ON partner_referrals FROM partner_worker")
    # The ledger: inserted by the worker, status-only updates by the worker and finance admins.
    op.execute(
        "REVOKE INSERT, UPDATE, DELETE ON partner_commissions FROM partner_app, admin_partner_app, partner_worker"
    )
    op.execute("GRANT INSERT ON partner_commissions TO partner_worker")
    status_cols = "status, held_from, hold_reason, approved_at, updated_at"
    op.execute(f"GRANT UPDATE ({status_cols}) ON partner_commissions TO partner_worker, admin_partner_app")

    # Platform configuration: everyone reads, only admins add versions or change status.
    for table in (
        "partner_attribution_rules",
        "partner_commission_plans",
        "partner_commission_plan_assignments",
    ):
        op.execute(
            f"REVOKE INSERT, UPDATE, DELETE ON {table} FROM partner_app, partner_worker, admin_partner_app"
        )
        op.execute(f"REVOKE ALL ON {table} FROM {NOT_FOR}")
    op.execute("REVOKE SELECT ON partner_commission_plan_assignments FROM partner_app")
    # Assignments name organisations but are platform configuration, written by Tijori admins.
    for sql in (
        "ALTER TABLE partner_commission_plan_assignments ENABLE ROW LEVEL SECURITY",
        "ALTER TABLE partner_commission_plan_assignments FORCE ROW LEVEL SECURITY",
        "CREATE POLICY admin_config ON partner_commission_plan_assignments TO admin_partner_app "
        "USING (tj_current_surface() = 'admin') WITH CHECK (tj_current_surface() = 'admin')",
        "CREATE POLICY worker_read ON partner_commission_plan_assignments FOR SELECT TO partner_worker "
        "USING (true)",
    ):
        op.execute(sql)
    op.execute("GRANT INSERT, UPDATE (status) ON partner_attribution_rules TO admin_partner_app")
    op.execute(
        "GRANT INSERT, UPDATE (name, rules, status, published_at) ON partner_commission_plans TO admin_partner_app"
    )
    op.execute(
        "GRANT INSERT, UPDATE (effective_to) ON partner_commission_plan_assignments TO admin_partner_app"
    )

    # ---------------------------------------------------------------- public code lookup (T-116)
    op.execute(
        "GRANT SELECT (id, org_id, code, status, campaign_code) ON partner_referral_codes TO partner_rls_definer"
    )
    op.execute("GRANT CREATE ON SCHEMA public TO partner_rls_definer")
    op.execute("""
        CREATE FUNCTION referral_find_code(p_code text)
        RETURNS TABLE (code_id uuid, org_id uuid, code_status text, campaign_code text, org_status text)
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = public, pg_temp
        AS $$
            SELECT c.id, c.org_id, c.status, c.campaign_code, o.status
            FROM partner_referral_codes c JOIN partner_organisations o ON o.id = c.org_id
            WHERE c.code = p_code
        $$
    """)
    op.execute("ALTER FUNCTION referral_find_code(text) OWNER TO partner_rls_definer")
    op.execute("REVOKE CREATE ON SCHEMA public FROM partner_rls_definer")
    op.execute("REVOKE ALL ON FUNCTION referral_find_code(text) FROM PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION referral_find_code(text) TO partner_app")

    op.execute("""
        CREATE OR REPLACE FUNCTION tj_maintain_partitions() RETURNS integer
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
        BEGIN
            RETURN tj_ensure_monthly_partitions('partner_audit_events', 1, 3)
                 + tj_ensure_monthly_partitions('partner_notifications', 1, 3)
                 + tj_ensure_monthly_partitions('partner_referral_events', 1, 3);
        END $$
    """)


def downgrade() -> None:
    op.execute("""
        CREATE OR REPLACE FUNCTION tj_maintain_partitions() RETURNS integer
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
        BEGIN
            RETURN tj_ensure_monthly_partitions('partner_audit_events', 1, 3)
                 + tj_ensure_monthly_partitions('partner_notifications', 1, 3);
        END $$
    """)
    op.execute("DROP FUNCTION IF EXISTS referral_find_code(text)")
    for table in (
        "partner_commissions",
        "partner_commission_plan_assignments",
        "partner_commission_plans",
        "partner_referrals",
        "partner_attribution_rules",
        "partner_referral_events",
        "partner_referral_codes",
    ):
        op.execute(f"DROP TABLE IF EXISTS {table} CASCADE")
    op.execute("DROP FUNCTION IF EXISTS tj_commission_plan_immutable()")
