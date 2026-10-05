"""Transactional outbox and consumer inbox (T-012, design §14.2).

Revision ID: 0008
Revises: 0007
Create Date: 2026-10-05

App roles may only INSERT outbox rows for their own tenant (or system rows with no org).
Reading and marking rows published is done by ``partner_worker`` (the relay), which spans all
tenants by design; that is the only cross-tenant policy here.
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

WRITERS = "partner_app, customer_partner_app, admin_partner_app"


def upgrade() -> None:
    op.execute("""
        CREATE TABLE outbox_events (
            id uuid PRIMARY KEY,
            event_type text NOT NULL CHECK (event_type ~ '^[a-z]+(\\.[a-z_]+)+$'),
            event_version integer NOT NULL DEFAULT 1,
            aggregate_type text NOT NULL,
            aggregate_id uuid,
            aggregate_version integer,
            org_id uuid,
            family_id uuid,
            payload jsonb NOT NULL CHECK (pg_column_size(payload) <= 65536),
            occurred_at timestamptz NOT NULL,
            published_at timestamptz,
            publish_attempts integer NOT NULL DEFAULT 0
        )
    """)
    op.execute(
        "CREATE INDEX ix_outbox_events_unpublished ON outbox_events (occurred_at) WHERE published_at IS NULL"
    )
    op.execute("CREATE INDEX ix_outbox_events_org_id ON outbox_events (org_id)")
    op.execute(
        "REVOKE ALL ON outbox_events FROM partner_app, customer_partner_app, admin_partner_app, partner_worker"
    )
    op.execute(f"GRANT INSERT ON outbox_events TO {WRITERS}, partner_worker")
    op.execute("GRANT SELECT, UPDATE, DELETE ON outbox_events TO partner_worker")
    op.execute("ALTER TABLE outbox_events ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE outbox_events FORCE ROW LEVEL SECURITY")
    op.execute(f"""
        CREATE POLICY outbox_insert ON outbox_events FOR INSERT TO {WRITERS}
        WITH CHECK (org_id IS NULL OR org_id = tj_current_org())
    """)
    op.execute("CREATE POLICY outbox_relay ON outbox_events TO partner_worker USING (true) WITH CHECK (true)")

    op.execute("""
        CREATE TABLE inbox_processed (
            consumer text NOT NULL,
            event_id uuid NOT NULL,
            processed_at timestamptz NOT NULL,
            CONSTRAINT pk_inbox_processed PRIMARY KEY (consumer, event_id)
        )
    """)
    op.execute("CREATE INDEX ix_inbox_processed_processed_at ON inbox_processed (processed_at)")
    op.execute("REVOKE ALL ON inbox_processed FROM partner_app, customer_partner_app, admin_partner_app")
    op.execute("GRANT SELECT, INSERT, DELETE ON inbox_processed TO partner_worker")

    # Partition maintenance for the scheduler's "partitions.ensure" job. The worker role cannot
    # create tables, so this no-argument wrapper runs as the schema owner and only touches an
    # allow-listed set of partitioned tables.
    op.execute("""
        CREATE FUNCTION tj_maintain_partitions() RETURNS integer
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
        BEGIN
            RETURN tj_ensure_monthly_partitions('partner_audit_events', 1, 3);
        END $$
    """)
    op.execute("REVOKE ALL ON FUNCTION tj_maintain_partitions() FROM PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION tj_maintain_partitions() TO partner_worker")


def downgrade() -> None:
    op.execute("DROP FUNCTION IF EXISTS tj_maintain_partitions()")
    op.execute("DROP TABLE IF EXISTS inbox_processed")
    op.execute("DROP TABLE IF EXISTS outbox_events")
