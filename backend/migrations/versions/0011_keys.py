"""Partner device keys, registration challenges and cross-sign pairings (T-065, T-067).

Revision ID: 0011
Revises: 0010
Create Date: 2026-10-05

Only public keys are stored. No admin role can read or write any of these tables (PRIN-07).
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

from app.core.migration_helpers import tenant_rls

revision: str = "0011"
down_revision: str | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = ("partner_user_keys", "partner_key_challenges", "partner_key_pairings")


def upgrade() -> None:
    op.execute("""
        CREATE TABLE partner_user_keys (
            id uuid PRIMARY KEY,
            org_id uuid NOT NULL REFERENCES partner_organisations(id),
            user_id uuid NOT NULL REFERENCES partner_users(id),
            device_id uuid NOT NULL REFERENCES partner_devices(id),
            suite text NOT NULL CHECK (suite IN ('TJ-SHARE-v1','TJ-SHARE-v1-P256')),
            enc_public_key bytea NOT NULL CHECK (length(enc_public_key) IN (32, 65)),
            sig_public_key bytea NOT NULL CHECK (length(sig_public_key) IN (32, 65)),
            fingerprint text NOT NULL,
            key_version integer NOT NULL CHECK (key_version > 0),
            status text NOT NULL CHECK (status IN ('PENDING_ATTESTATION','ACTIVE','REVOKED')),
            endorsement_type text NOT NULL
                CHECK (endorsement_type IN ('FIRST_DEVICE','CROSS_SIGN','ADMIN_ATTESTATION')),
            endorsed_by_key_id uuid REFERENCES partner_user_keys(id),
            endorsement_sig bytea,
            attested_by_user_id uuid REFERENCES partner_users(id),
            created_at timestamptz NOT NULL,
            activated_at timestamptz,
            revoked_at timestamptz,
            revoked_reason text,
            revoked_by uuid,
            CONSTRAINT uq_partner_user_keys_fingerprint UNIQUE (fingerprint),
            CHECK ((endorsement_type = 'CROSS_SIGN') = (endorsed_by_key_id IS NOT NULL)),
            CHECK ((status = 'REVOKED') = (revoked_at IS NOT NULL))
        )
    """)
    op.execute("CREATE INDEX ix_partner_user_keys_user_status ON partner_user_keys (user_id, status)")
    # One live key per device: a device rotates by revoking first.
    op.execute(
        "CREATE UNIQUE INDEX uq_partner_user_keys_live_device ON partner_user_keys (device_id) "
        "WHERE status <> 'REVOKED'"
    )
    op.execute("""
        CREATE TABLE partner_key_challenges (
            id uuid PRIMARY KEY,
            org_id uuid NOT NULL REFERENCES partner_organisations(id),
            user_id uuid NOT NULL REFERENCES partner_users(id),
            session_id uuid NOT NULL,
            challenge_hash bytea NOT NULL,
            created_at timestamptz NOT NULL,
            expires_at timestamptz NOT NULL,
            consumed_at timestamptz
        )
    """)
    op.execute("""
        CREATE TABLE partner_key_pairings (
            id uuid PRIMARY KEY,
            org_id uuid NOT NULL REFERENCES partner_organisations(id),
            user_id uuid NOT NULL REFERENCES partner_users(id),
            code_hash bytea NOT NULL,
            suite text NOT NULL,
            enc_public_key bytea NOT NULL,
            sig_public_key bytea NOT NULL,
            fingerprint text NOT NULL,
            endorsed_by_key_id uuid REFERENCES partner_user_keys(id),
            endorsement_sig bytea,
            attempts integer NOT NULL DEFAULT 0,
            created_at timestamptz NOT NULL,
            expires_at timestamptz NOT NULL,
            CONSTRAINT uq_partner_key_pairings_code UNIQUE (user_id, code_hash)
        )
    """)
    for table in TABLES:
        op.execute(f"CREATE INDEX ix_{table}_org_id ON {table} (org_id)")
        for sql in tenant_rls(table):
            op.execute(sql)
        op.execute(f"REVOKE ALL ON {table} FROM admin_partner_app, customer_partner_app")
    # Keys are never deleted: revocation is a status change kept for audit (REQ-KEY-005).
    op.execute("REVOKE DELETE ON partner_user_keys FROM partner_app, partner_worker")


def downgrade() -> None:
    for table in reversed(TABLES):
        op.execute(f"DROP TABLE IF EXISTS {table}")
