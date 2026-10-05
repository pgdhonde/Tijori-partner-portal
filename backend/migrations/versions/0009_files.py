"""Non-ZK file uploads with quarantine and scanning (T-016).

Revision ID: 0009
Revises: 0008
Create Date: 2026-10-05
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

from app.core.migration_helpers import tenant_rls

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE partner_files (
            id uuid PRIMARY KEY,
            org_id uuid NOT NULL REFERENCES partner_organisations(id),
            purpose text NOT NULL CHECK (purpose IN ('ONBOARDING_EVIDENCE','SUPPORT_ATTACHMENT')),
            storage_key text NOT NULL,
            content_type text NOT NULL,
            size_bytes bigint NOT NULL CHECK (size_bytes > 0),
            sha256 bytea,
            status text NOT NULL DEFAULT 'AWAITING_UPLOAD'
                CHECK (status IN ('AWAITING_UPLOAD','PENDING_SCAN','CLEAN','INFECTED','REJECTED')),
            signature text,
            rejected_reason text,
            created_by uuid,
            created_at timestamptz NOT NULL,
            uploaded_at timestamptz,
            scanned_at timestamptz,
            CONSTRAINT uq_partner_files_storage_key UNIQUE (storage_key)
        )
    """)
    op.execute("CREATE INDEX ix_partner_files_org_id ON partner_files (org_id)")
    op.execute(
        "CREATE INDEX ix_partner_files_status ON partner_files (status) WHERE status IN ('AWAITING_UPLOAD','PENDING_SCAN')"
    )
    for sql in tenant_rls("partner_files"):
        op.execute(sql)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS partner_files")
