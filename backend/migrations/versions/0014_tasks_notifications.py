"""Partner tasks, notifications, preferences and deliveries (T-105, T-106).

Revision ID: 0014
Revises: 0013
Create Date: 2026-10-07

* Tasks are partner-side only in P1 (owner type ``PARTNER_USER``); the other owner types are
  allowed by the schema so P2 needs no migration. History is append-only.
* Notifications are per user, monthly partitioned, and carry only safe text: a title, a short
  body naming at most the family's display name, and a portal route (REQ-NOTIF-003).
* ``partner_worker`` reads tasks and pending deliveries across organisations in system context,
  for the due-task and email-retry jobs only.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path

import sqlalchemy as sa

from alembic import op

from app.core.migration_helpers import tenant_rls

revision: str = "0014"
down_revision: str | None = "0013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SEEDS = Path(__file__).resolve().parents[2] / "seeds"
NBA_SEED_ID = "6c1b1f5e-3f61-5b73-9a0e-7a2d3c9b8e01"
OWNER_TYPES = "'CUSTOMER','FAMILY_MEMBER','PARTNER_USER','TIJORI_COORDINATOR','EXTERNAL_PARTY'"
TASK_STATUSES = "'OPEN','IN_PROGRESS','WAITING','COMPLETED','CANCELLED'"
NOT_FOR = "customer_partner_app, admin_partner_app"


def upgrade() -> None:
    # ---------------------------------------------------------------- tasks (T-105)
    op.execute(f"""
        CREATE TABLE partner_tasks (
            id uuid PRIMARY KEY,
            org_id uuid NOT NULL REFERENCES partner_organisations(id),
            family_link_id uuid REFERENCES partner_family_links(id),
            title text NOT NULL CHECK (length(title) BETWEEN 1 AND 200),
            description text CHECK (length(description) <= 4000),
            owner_type text NOT NULL CHECK (owner_type IN ({OWNER_TYPES})),
            owner_ref uuid NOT NULL,
            asset_ref text CHECK (length(asset_ref) <= 200),
            case_id uuid,
            request_id uuid REFERENCES partner_information_requests(id),
            due_at timestamptz NOT NULL,
            priority text NOT NULL DEFAULT 'NORMAL' CHECK (priority IN ('LOW','NORMAL','HIGH','URGENT')),
            status text NOT NULL DEFAULT 'OPEN' CHECK (status IN ({TASK_STATUSES})),
            created_by uuid NOT NULL REFERENCES partner_users(id),
            completed_at timestamptz,
            due_notified_at timestamptz,
            overdue_notified_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz,
            version integer NOT NULL DEFAULT 1,
            CHECK ((status = 'COMPLETED') = (completed_at IS NOT NULL))
        )
    """)
    op.execute("CREATE INDEX ix_pt_owner ON partner_tasks (org_id, owner_ref, status, due_at)")
    op.execute("CREATE INDEX ix_pt_family ON partner_tasks (org_id, family_link_id, status)")
    op.execute(
        "CREATE INDEX ix_pt_due ON partner_tasks (due_at) WHERE status IN ('OPEN','IN_PROGRESS','WAITING')"
    )
    op.execute("""
        CREATE TABLE partner_task_history (
            id uuid PRIMARY KEY,
            org_id uuid NOT NULL REFERENCES partner_organisations(id),
            task_id uuid NOT NULL REFERENCES partner_tasks(id),
            actor_id uuid,
            at timestamptz NOT NULL,
            changes jsonb NOT NULL CHECK (pg_column_size(changes) <= 8192)
        )
    """)
    op.execute("CREATE INDEX ix_pth_task ON partner_task_history (task_id, at)")

    # ---------------------------------------------------------------- notifications (T-106)
    op.execute("""
        CREATE TABLE partner_notifications (
            id uuid NOT NULL,
            org_id uuid NOT NULL,
            user_id uuid NOT NULL,
            event_type text NOT NULL CHECK (event_type ~ '^[A-Z][A-Z_]{2,40}$'),
            title text NOT NULL CHECK (length(title) BETWEEN 1 AND 200),
            body_safe text NOT NULL CHECK (length(body_safe) <= 500),
            deep_link text NOT NULL CHECK (deep_link ~ '^/[A-Za-z0-9_/-]*$' AND length(deep_link) <= 300),
            read_at timestamptz,
            created_at timestamptz NOT NULL,
            CONSTRAINT pk_partner_notifications PRIMARY KEY (id, created_at)
        ) PARTITION BY RANGE (created_at)
    """)
    op.execute("CREATE INDEX ix_pn_user_unread ON partner_notifications (user_id, read_at, created_at DESC)")
    op.execute("SELECT tj_ensure_monthly_partitions('partner_notifications', 1, 3)")
    op.execute("""
        CREATE TABLE partner_notification_preferences (
            org_id uuid NOT NULL REFERENCES partner_organisations(id),
            user_id uuid NOT NULL REFERENCES partner_users(id),
            event_type text NOT NULL CHECK (event_type ~ '^[A-Z][A-Z_]{2,40}$'),
            in_app boolean NOT NULL,
            email boolean NOT NULL,
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT pk_partner_notification_preferences PRIMARY KEY (user_id, event_type)
        )
    """)
    op.execute("""
        CREATE TABLE partner_notification_deliveries (
            id uuid PRIMARY KEY,
            org_id uuid NOT NULL REFERENCES partner_organisations(id),
            notification_id uuid NOT NULL,
            user_id uuid NOT NULL REFERENCES partner_users(id),
            channel text NOT NULL CHECK (channel IN ('EMAIL')),
            template text NOT NULL,
            params jsonb NOT NULL CHECK (pg_column_size(params) <= 2048),
            status text NOT NULL CHECK (status IN ('PENDING','SENT','FAILED')),
            attempts integer NOT NULL DEFAULT 0,
            next_attempt_at timestamptz,
            last_error text CHECK (length(last_error) <= 200),
            sent_at timestamptz,
            created_at timestamptz NOT NULL
        )
    """)
    op.execute(
        "CREATE INDEX ix_pnd_due ON partner_notification_deliveries (next_attempt_at) WHERE status = 'PENDING'"
    )

    # ---------------------------------------------------------------- next-best-action rules (T-109)
    # Platform-wide configuration: every partner role reads it, only Tijori admins add versions.
    op.execute("""
        CREATE TABLE partner_nba_rulesets (
            id uuid PRIMARY KEY,
            version integer NOT NULL UNIQUE CHECK (version > 0),
            rules jsonb NOT NULL CHECK (pg_column_size(rules) <= 65536),
            status text NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE','RETIRED')),
            created_at timestamptz NOT NULL DEFAULT now(),
            created_by_admin uuid
        )
    """)
    seed = json.loads((SEEDS / "nba-rules.v1.json").read_text(encoding="utf-8"))
    op.get_bind().execute(
        sa.text(
            "INSERT INTO partner_nba_rulesets (id, version, rules) "
            "VALUES (CAST(:id AS uuid), :version, CAST(:rules AS jsonb))"
        ),
        {"id": NBA_SEED_ID, "version": seed["version"], "rules": json.dumps(seed["rules"])},
    )
    op.execute(
        "REVOKE INSERT, UPDATE, DELETE ON partner_nba_rulesets FROM partner_app, customer_partner_app, partner_worker"
    )
    op.execute("REVOKE ALL ON partner_nba_rulesets FROM customer_partner_app")
    op.execute("GRANT SELECT, INSERT, UPDATE (status) ON partner_nba_rulesets TO admin_partner_app")

    # ---------------------------------------------------------------- row-level security
    for table in (
        "partner_tasks",
        "partner_task_history",
        "partner_notifications",
        "partner_notification_preferences",
        "partner_notification_deliveries",
    ):
        for sql in tenant_rls(table):
            op.execute(sql)
        op.execute(f"REVOKE ALL ON {table} FROM {NOT_FOR}")
    for table in ("partner_tasks", "partner_notification_deliveries"):
        op.execute(
            f"CREATE POLICY worker_system_read ON {table} FOR SELECT TO partner_worker "
            "USING (tj_current_surface() = 'system')"
        )
    # History is evidence; notifications are only marked read.
    op.execute("REVOKE UPDATE, DELETE ON partner_task_history FROM partner_app, partner_worker")
    op.execute("REVOKE UPDATE, DELETE ON partner_notifications FROM partner_app, partner_worker")
    op.execute("GRANT UPDATE (read_at) ON partner_notifications TO partner_app")
    op.execute("REVOKE DELETE ON partner_tasks FROM partner_app, partner_worker")

    op.execute("""
        CREATE OR REPLACE FUNCTION tj_maintain_partitions() RETURNS integer
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
        BEGIN
            RETURN tj_ensure_monthly_partitions('partner_audit_events', 1, 3)
                 + tj_ensure_monthly_partitions('partner_notifications', 1, 3);
        END $$
    """)


def downgrade() -> None:
    op.execute("""
        CREATE OR REPLACE FUNCTION tj_maintain_partitions() RETURNS integer
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
        BEGIN
            RETURN tj_ensure_monthly_partitions('partner_audit_events', 1, 3);
        END $$
    """)
    for table in (
        "partner_nba_rulesets",
        "partner_notification_deliveries",
        "partner_notification_preferences",
        "partner_notifications",
        "partner_task_history",
        "partner_tasks",
    ):
        op.execute(f"DROP TABLE IF EXISTS {table} CASCADE")
