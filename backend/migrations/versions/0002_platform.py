"""Platform tables: audit events (T-013) and idempotency keys (T-010).

Revision ID: 0002
Revises: 0001
Create Date: 2026-10-04
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP_ROLES = "partner_app, customer_partner_app, admin_partner_app, partner_worker"


def upgrade() -> None:
    # ---------------------------------------------------------------- audit (design §17.2)
    op.execute("""
        CREATE TABLE partner_audit_events (
            id uuid NOT NULL,
            occurred_at timestamptz NOT NULL,
            event_type text NOT NULL,
            actor_type text NOT NULL CHECK (actor_type IN ('PARTNER_USER','CUSTOMER','ADMIN','SYSTEM','ANONYMOUS')),
            actor_id uuid,
            org_id uuid,
            actor_roles text[],
            family_id uuid,
            object_type text,
            object_id uuid,
            action text NOT NULL,
            purpose_code text,
            permission_id uuid,
            session_id uuid,
            device_id uuid,
            ip_prefix inet,
            ip_enc bytea,
            ua_hash bytea,
            risk_score smallint,
            result text NOT NULL CHECK (result IN ('ALLOWED','DENIED','FAILED')),
            reason_code text,
            request_id text,
            details jsonb CHECK (details IS NULL OR pg_column_size(details) <= 4096),
            row_hash bytea NOT NULL,
            CONSTRAINT pk_partner_audit_events PRIMARY KEY (id, occurred_at)
        ) PARTITION BY RANGE (occurred_at)
    """)
    op.execute("CREATE INDEX ix_audit_org_time ON partner_audit_events (org_id, occurred_at DESC)")
    op.execute("CREATE INDEX ix_audit_family_time ON partner_audit_events (family_id, occurred_at DESC)")
    op.execute("CREATE INDEX ix_audit_actor_time ON partner_audit_events (actor_id, occurred_at DESC)")
    op.execute("CREATE INDEX ix_audit_permission ON partner_audit_events (permission_id)")
    # Append-only: app roles may insert and read, never update or delete (REQ-AUD-005).
    op.execute(f"REVOKE ALL ON partner_audit_events FROM {APP_ROLES}")
    op.execute(f"GRANT SELECT, INSERT ON partner_audit_events TO {APP_ROLES}")
    op.execute("ALTER TABLE partner_audit_events ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE partner_audit_events FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY audit_read ON partner_audit_events FOR SELECT USING (org_id = tj_current_org())"
    )
    # Events without an org (e.g. failed logins for unknown emails) may be written by anyone,
    # but only read by admin/compliance tooling.
    op.execute("""
        CREATE POLICY audit_insert ON partner_audit_events FOR INSERT
        WITH CHECK (org_id IS NULL OR org_id = tj_current_org())
    """)
    op.execute("SELECT tj_ensure_monthly_partitions('partner_audit_events', 1, 3)")

    # ---------------------------------------------------------------- idempotency (REQ-SEC-016)
    op.execute("""
        CREATE TABLE idempotency_keys (
            user_id uuid NOT NULL,
            key text NOT NULL CHECK (length(key) BETWEEN 8 AND 128),
            org_id uuid NOT NULL,
            route text NOT NULL,
            request_sha256 bytea NOT NULL,
            status text NOT NULL CHECK (status IN ('IN_PROGRESS','COMPLETE')),
            response_status integer,
            response_body_enc bytea,
            created_at timestamptz NOT NULL DEFAULT now(),
            expires_at timestamptz NOT NULL,
            CONSTRAINT pk_idempotency_keys PRIMARY KEY (user_id, key)
        )
    """)
    op.execute("CREATE INDEX ix_idempotency_keys_expires_at ON idempotency_keys (expires_at)")
    op.execute("CREATE INDEX ix_idempotency_keys_org_id ON idempotency_keys (org_id)")
    op.execute("ALTER TABLE idempotency_keys ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE idempotency_keys FORCE ROW LEVEL SECURITY")
    op.execute("""
        CREATE POLICY tenant_isolation ON idempotency_keys
        USING (org_id = tj_current_org()) WITH CHECK (org_id = tj_current_org())
    """)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS idempotency_keys")
    op.execute("DROP TABLE IF EXISTS partner_audit_events CASCADE")
