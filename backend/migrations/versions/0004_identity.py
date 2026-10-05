"""Identity: auth challenges, MFA factors, devices, sessions, refresh and email tokens (T-033–T-041).

Revision ID: 0004
Revises: 0003
Create Date: 2026-10-04
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

from app.core.migration_helpers import tenant_rls

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ORG_FK = "uuid NOT NULL REFERENCES partner_organisations(id)"
USER_FK = "uuid NOT NULL REFERENCES partner_users(id)"


def upgrade() -> None:
    op.execute(f"""
        CREATE TABLE partner_auth_challenges (
            id uuid PRIMARY KEY,
            org_id {ORG_FK},
            user_id {USER_FK},
            purpose text NOT NULL CHECK (purpose IN ('LOGIN_MFA','STEP_UP','KEY_REG','RISK_APPROVAL')),
            secret_hash bytea NOT NULL,
            session_id uuid,
            device_id uuid,
            risk_score smallint NOT NULL DEFAULT 0,
            attempts integer NOT NULL DEFAULT 0,
            created_at timestamptz NOT NULL,
            expires_at timestamptz NOT NULL,
            consumed_at timestamptz
        )
    """)
    op.execute("CREATE INDEX ix_partner_auth_challenges_org_id ON partner_auth_challenges (org_id)")
    op.execute("CREATE INDEX ix_partner_auth_challenges_expires ON partner_auth_challenges (expires_at)")

    op.execute(f"""
        CREATE TABLE partner_mfa_factors (
            id uuid PRIMARY KEY,
            org_id {ORG_FK},
            user_id {USER_FK},
            type text NOT NULL CHECK (type IN ('TOTP','WEBAUTHN','RECOVERY_CODES')),
            label text,
            confirmed boolean NOT NULL DEFAULT false,
            secret_enc bytea,
            last_used_step integer,
            credential_id bytea,
            public_key bytea,
            sign_count integer,
            transports text[],
            code_hashes text[],
            created_at timestamptz NOT NULL,
            last_used_at timestamptz,
            removed_at timestamptz,
            CONSTRAINT uq_partner_mfa_factors_credential_id UNIQUE (credential_id)
        )
    """)
    op.execute("CREATE INDEX ix_partner_mfa_factors_org_id ON partner_mfa_factors (org_id)")
    op.execute(
        "CREATE INDEX ix_partner_mfa_factors_user ON partner_mfa_factors (user_id) WHERE removed_at IS NULL"
    )

    op.execute(f"""
        CREATE TABLE partner_devices (
            id uuid PRIMARY KEY,
            org_id {ORG_FK},
            user_id {USER_FK},
            device_cookie_hash bytea NOT NULL,
            label text,
            first_seen_at timestamptz NOT NULL,
            last_seen_at timestamptz NOT NULL,
            revoked_at timestamptz,
            CONSTRAINT uq_partner_devices_user_cookie UNIQUE (user_id, device_cookie_hash)
        )
    """)
    op.execute("CREATE INDEX ix_partner_devices_org_id ON partner_devices (org_id)")

    op.execute(f"""
        CREATE TABLE partner_sessions (
            id uuid PRIMARY KEY,
            org_id {ORG_FK},
            user_id {USER_FK},
            device_id uuid REFERENCES partner_devices(id),
            status text NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE','REVOKED','EXPIRED')),
            created_at timestamptz NOT NULL,
            last_seen_at timestamptz NOT NULL,
            absolute_expires_at timestamptz NOT NULL,
            idle_timeout_s integer NOT NULL CHECK (idle_timeout_s BETWEEN 60 AND 1800),
            step_up_at timestamptz,
            mfa_enrolment_only boolean NOT NULL DEFAULT false,
            risk_score smallint NOT NULL DEFAULT 0,
            ip_prefix inet,
            geo_country text,
            ua_hash bytea,
            device_label text,
            revoked_at timestamptz,
            revoked_reason text
        )
    """)
    op.execute("CREATE INDEX ix_partner_sessions_org_id ON partner_sessions (org_id)")
    op.execute("CREATE INDEX ix_partner_sessions_user_status ON partner_sessions (user_id, status)")

    op.execute(f"""
        CREATE TABLE partner_refresh_tokens (
            id uuid PRIMARY KEY,
            org_id {ORG_FK},
            session_id uuid NOT NULL REFERENCES partner_sessions(id),
            token_hash bytea NOT NULL,
            issued_at timestamptz NOT NULL,
            rotated_at timestamptz,
            revoked_at timestamptz,
            CONSTRAINT uq_partner_refresh_tokens_token_hash UNIQUE (token_hash)
        )
    """)
    op.execute("CREATE INDEX ix_partner_refresh_tokens_org_id ON partner_refresh_tokens (org_id)")
    op.execute("CREATE INDEX ix_partner_refresh_tokens_session ON partner_refresh_tokens (session_id)")

    op.execute(f"""
        CREATE TABLE partner_email_tokens (
            id uuid PRIMARY KEY,
            org_id {ORG_FK},
            user_id {USER_FK},
            purpose text NOT NULL CHECK (purpose IN ('EMAIL_VERIFY','PASSWORD_RESET','INVITATION','RISK_APPROVAL')),
            token_hash bytea NOT NULL,
            created_at timestamptz NOT NULL,
            expires_at timestamptz NOT NULL,
            consumed_at timestamptz,
            CONSTRAINT uq_partner_email_tokens_token_hash UNIQUE (token_hash)
        )
    """)
    op.execute("CREATE INDEX ix_partner_email_tokens_org_id ON partner_email_tokens (org_id)")

    for table in (
        "partner_auth_challenges",
        "partner_mfa_factors",
        "partner_devices",
        "partner_sessions",
        "partner_refresh_tokens",
        "partner_email_tokens",
    ):
        for sql in tenant_rls(table):
            op.execute(sql)


def downgrade() -> None:
    for table in (
        "partner_email_tokens",
        "partner_refresh_tokens",
        "partner_sessions",
        "partner_devices",
        "partner_mfa_factors",
        "partner_auth_challenges",
    ):
        op.execute(f"DROP TABLE IF EXISTS {table}")
