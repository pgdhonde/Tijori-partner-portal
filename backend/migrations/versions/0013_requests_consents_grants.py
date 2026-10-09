"""Requests, consents, grants and zero-knowledge shares (T-085–T-098).

Revision ID: 0013
Revises: 0012
Create Date: 2026-10-06

Every table here carries ``org_id`` *and* ``family_id``, so row-level security can be expressed
directly on each table for both sides:

* partner roles: the tenant policy on ``org_id``;
* ``customer_partner_app``: ``family_id = tj_current_family()`` (the family in the customer token);
* ``partner_worker``: cross-organisation reads in system context, for the expiry sweeps and the
  revocation orchestrator only.

The server stores ciphertext, nonces, tags, hashes, signatures and *wrapped* keys. It never
receives a data key or any plaintext (PRIN-03, REQ-ZK-002).
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path

import sqlalchemy as sa
from alembic import op

from app.core.migration_helpers import tenant_rls

revision: str = "0013"
down_revision: str | None = "0012"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SEEDS = Path(__file__).resolve().parents[2] / "seeds"
SCOPES = "'FAMILY','CATEGORY','ASSET','SECTION','ATTRIBUTE','DOCUMENT'"
PERMISSION_TYPES = "'VIEW','DOWNLOAD','COMMENT','UPLOAD','REQUEST','EDIT'"
REQUEST_STATUSES = (
    "'DRAFT','SENT','VIEWED','PARTIALLY_COMPLETED','SUBMITTED','REVIEWED','ACCEPTED',"
    "'NEEDS_CLARIFICATION','CLOSED','CANCELLED'"
)
SCOPE_COLUMNS = """
    scope_level text NOT NULL CHECK (scope_level IN ({scopes})),
    category_code text,
    asset_ref text CHECK (length(asset_ref) <= 200),
    section_code text,
    attribute_code text,
    document_ref text CHECK (length(document_ref) <= 200),
""".format(scopes=SCOPES)

# (table, customer may read, customer may insert, customer-updatable columns or None)
CUSTOMER_ACCESS = [
    ("partner_information_requests", True, False, "status, viewed_at, updated_at, version"),
    ("partner_request_items", True, False, "status, version"),
    ("partner_document_requests", True, False, None),
    ("partner_request_responses", True, True, None),
    ("partner_request_comments", True, True, None),
    (
        "partner_consent_requests",
        True,
        False,
        "status, decided_at, decided_by_customer_id, decision_manifest_sha256, approval_sig, updated_at, version",
    ),  # fmt: skip
    ("partner_consent_request_items", True, False, "decision, approved_subset"),
    ("partner_consent_request_recipients", True, False, None),
    (
        "partner_permissions",
        True,
        True,
        "status, revoked_at, revoked_by_type, revoked_by_id, revoked_reason, updated_at, version",
    ),  # fmt: skip
    ("partner_permission_events", True, True, None),
    # Activation at decision time: the PREPARED row gets its crypto metadata and becomes ACTIVE.
    (
        "partner_share_envelopes",
        True,
        True,
        "status, crypto_version, nonce, auth_tag, content_sha256, inline_ciphertext, manifest, manifest_sig, "
        "issuer_customer_key_id",
    ),  # fmt: skip
    ("partner_share_grants", True, True, None),
    ("partner_wrapped_keys", True, True, "status, revoked_at"),
    ("partner_rewrap_requests", True, False, "status, completed_at"),
]
WORKER_SYSTEM_READ = ("partner_consent_requests", "partner_permissions", "partner_rewrap_requests")


def upgrade() -> None:
    # ---------------------------------------------------------------- purposes (T-085)
    op.execute("""
        CREATE TABLE partner_purposes (
            id uuid PRIMARY KEY,
            code text NOT NULL CHECK (code ~ '^[A-Z][A-Z_]{2,40}$'),
            version integer NOT NULL CHECK (version > 0),
            label text NOT NULL,
            description text NOT NULL,
            allowed_partner_types text[],
            max_duration_days integer NOT NULL CHECK (max_duration_days BETWEEN 1 AND 365),
            status text NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE','RETIRED')),
            created_at timestamptz NOT NULL DEFAULT now(),
            created_by_admin uuid,
            CONSTRAINT uq_partner_purposes_code_version UNIQUE (code, version)
        )
    """)
    insert = sa.text(
        "INSERT INTO partner_purposes (id, code, version, label, description, allowed_partner_types, "
        "max_duration_days) VALUES (CAST(:id AS uuid), :code, 1, :label, :description, :types, :max)"
    )
    for p in json.loads((SEEDS / "purposes.v1.json").read_text(encoding="utf-8"))["purposes"]:
        op.get_bind().execute(
            insert,
            {
                "id": p["id"],
                "code": p["code"],
                "label": p["label"],
                "description": p["description"],
                "types": p["allowed_partner_types"],
                "max": p["max_duration_days"],
            },
        )
    op.execute(
        "REVOKE INSERT, UPDATE, DELETE ON partner_purposes "
        "FROM partner_app, customer_partner_app, partner_worker"
    )
    op.execute("GRANT INSERT, UPDATE (status) ON partner_purposes TO admin_partner_app")

    # ---------------------------------------------------------------- requests (T-086–T-088)
    op.execute("""
        CREATE TABLE partner_request_counters (
            org_id uuid PRIMARY KEY REFERENCES partner_organisations(id),
            last_no integer NOT NULL DEFAULT 0
        )
    """)
    op.execute(f"""
        CREATE TABLE partner_information_requests (
            id uuid PRIMARY KEY,
            org_id uuid NOT NULL REFERENCES partner_organisations(id),
            family_id uuid NOT NULL,
            family_link_id uuid NOT NULL REFERENCES partner_family_links(id),
            request_no integer NOT NULL,
            kind text NOT NULL CHECK (kind IN ('INFORMATION','DOCUMENT','MIXED')),
            category_code text NOT NULL,
            asset_ref text CHECK (length(asset_ref) <= 200),
            purpose_code text NOT NULL,
            purpose_detail text CHECK (length(purpose_detail) <= 500),
            due_at timestamptz NOT NULL,
            priority text NOT NULL DEFAULT 'NORMAL' CHECK (priority IN ('LOW','NORMAL','HIGH','URGENT')),
            message text CHECK (length(message) <= 4000),
            linked_case_id uuid,
            status text NOT NULL DEFAULT 'DRAFT' CHECK (status IN ({REQUEST_STATUSES})),
            consent_request_id uuid,
            consent_options jsonb,  -- permission types, duration, recipients; used at send
            sent_at timestamptz,
            viewed_at timestamptz,
            closed_at timestamptz,
            created_by uuid NOT NULL REFERENCES partner_users(id),
            assigned_to uuid REFERENCES partner_users(id),
            created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz,
            version integer NOT NULL DEFAULT 1,
            CONSTRAINT uq_partner_information_requests_no UNIQUE (org_id, request_no)
        )
    """)
    op.execute(
        "CREATE INDEX ix_pir_org_family_status ON partner_information_requests (org_id, family_id, status)"
    )
    op.execute(
        "CREATE INDEX ix_pir_org_assignee ON partner_information_requests (org_id, assigned_to, status, due_at)"
    )
    op.execute("""
        CREATE TABLE partner_request_items (
            id uuid PRIMARY KEY,
            org_id uuid NOT NULL REFERENCES partner_organisations(id),
            family_id uuid NOT NULL,
            request_id uuid NOT NULL REFERENCES partner_information_requests(id),
            position integer NOT NULL,
            kind text NOT NULL CHECK (kind IN ('FIELD','DOCUMENT')),
            field_code text,
            section_code text,
            label text NOT NULL,
            status text NOT NULL DEFAULT 'PENDING'
                CHECK (status IN ('PENDING','RESPONDED','ACCEPTED','NEEDS_CLARIFICATION','WAIVED')),
            version integer NOT NULL DEFAULT 1,
            CHECK ((kind = 'FIELD') = (field_code IS NOT NULL))
        )
    """)
    op.execute("CREATE INDEX ix_partner_request_items_request ON partner_request_items (request_id)")
    op.execute("""
        CREATE TABLE partner_document_requests (
            request_item_id uuid PRIMARY KEY REFERENCES partner_request_items(id),
            org_id uuid NOT NULL REFERENCES partner_organisations(id),
            family_id uuid NOT NULL,
            document_type_code text NOT NULL,
            period_from date,
            period_to date,
            accepted_formats text[] NOT NULL,
            notes text CHECK (length(notes) <= 1000),
            CHECK (period_from IS NULL OR period_to IS NULL OR period_from <= period_to)
        )
    """)
    op.execute("""
        CREATE TABLE partner_request_comments (
            id uuid PRIMARY KEY,
            org_id uuid NOT NULL REFERENCES partner_organisations(id),
            family_id uuid NOT NULL,
            request_id uuid NOT NULL REFERENCES partner_information_requests(id),
            item_id uuid REFERENCES partner_request_items(id),
            author_type text NOT NULL CHECK (author_type IN ('PARTNER_USER','CUSTOMER')),
            author_id uuid NOT NULL,
            body text NOT NULL CHECK (length(body) BETWEEN 1 AND 2000),
            created_at timestamptz NOT NULL
        )
    """)
    op.execute(
        "CREATE INDEX ix_partner_request_comments_request ON partner_request_comments (request_id, created_at)"
    )

    # ---------------------------------------------------------------- consents (T-089)
    op.execute("""
        CREATE TABLE partner_consent_requests (
            id uuid PRIMARY KEY,
            org_id uuid NOT NULL REFERENCES partner_organisations(id),
            family_id uuid NOT NULL,
            family_link_id uuid NOT NULL REFERENCES partner_family_links(id),
            requested_by uuid NOT NULL REFERENCES partner_users(id),
            purpose_code text NOT NULL,
            purpose_detail text CHECK (length(purpose_detail) <= 500),
            duration_type text NOT NULL CHECK (duration_type IN ('24H','7D','30D','90D','CUSTOM')),
            requested_start_at timestamptz,
            requested_expires_at timestamptz NOT NULL,
            linked_request_id uuid REFERENCES partner_information_requests(id),
            status text NOT NULL DEFAULT 'PENDING'
                CHECK (status IN ('DRAFT','PENDING','APPROVED','PARTIALLY_APPROVED','DENIED','EXPIRED','CANCELLED')),
            decided_at timestamptz,
            decided_by_customer_id uuid,
            decision_manifest_sha256 bytea,
            approval_sig bytea,
            expires_at timestamptz NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz,
            version integer NOT NULL DEFAULT 1
        )
    """)
    op.execute(
        "CREATE INDEX ix_pcr_org_family_status ON partner_consent_requests (org_id, family_id, status)"
    )
    op.execute(
        "CREATE INDEX ix_pcr_pending_expiry ON partner_consent_requests (expires_at) WHERE status = 'PENDING'"
    )
    op.execute(
        "ALTER TABLE partner_information_requests ADD CONSTRAINT fk_pir_consent "
        "FOREIGN KEY (consent_request_id) REFERENCES partner_consent_requests(id)"
    )
    op.execute(f"""
        CREATE TABLE partner_consent_request_items (
            id uuid PRIMARY KEY,
            org_id uuid NOT NULL REFERENCES partner_organisations(id),
            family_id uuid NOT NULL,
            consent_request_id uuid NOT NULL REFERENCES partner_consent_requests(id),
            position integer NOT NULL,
            {SCOPE_COLUMNS}
            permission_types text[] NOT NULL,
            decision text NOT NULL DEFAULT 'PENDING' CHECK (decision IN ('PENDING','APPROVED','DENIED')),
            approved_subset jsonb
        )
    """)
    op.execute("CREATE INDEX ix_pcri_request ON partner_consent_request_items (consent_request_id)")
    op.execute("""
        CREATE TABLE partner_consent_request_recipients (
            consent_request_id uuid NOT NULL REFERENCES partner_consent_requests(id),
            user_id uuid NOT NULL REFERENCES partner_users(id),
            org_id uuid NOT NULL REFERENCES partner_organisations(id),
            family_id uuid NOT NULL,
            CONSTRAINT pk_partner_consent_request_recipients PRIMARY KEY (consent_request_id, user_id)
        )
    """)

    # ---------------------------------------------------------------- grants (T-091–T-093)
    op.execute(f"""
        CREATE TABLE partner_permissions (
            id uuid PRIMARY KEY,
            org_id uuid NOT NULL REFERENCES partner_organisations(id),
            family_id uuid NOT NULL,
            recipient_user_id uuid NOT NULL REFERENCES partner_users(id),
            consent_request_id uuid NOT NULL REFERENCES partner_consent_requests(id),
            consent_item_id uuid NOT NULL REFERENCES partner_consent_request_items(id),
            {SCOPE_COLUMNS}
            permission_type text NOT NULL CHECK (permission_type IN ({PERMISSION_TYPES})),
            purpose_code text NOT NULL,
            duration_type text NOT NULL,
            start_at timestamptz NOT NULL,
            expires_at timestamptz NOT NULL,
            status text NOT NULL CHECK (status IN ('SCHEDULED','ACTIVE','EXPIRED','REVOKED')),
            revoked_at timestamptz,
            revoked_by_type text CHECK (revoked_by_type IN ('CUSTOMER','PARTNER','SYSTEM','ADMIN')),
            revoked_by_id uuid,
            revoked_reason text,
            approval_ref text NOT NULL,
            linked_case_id uuid,
            created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz,
            version integer NOT NULL DEFAULT 1,
            CHECK (expires_at > start_at AND expires_at <= start_at + interval '366 days'),
            CHECK ((revoked_at IS NULL) = (status <> 'REVOKED'))
        )
    """)
    op.execute(
        "CREATE INDEX ix_pp_recipient_active ON partner_permissions "
        "(recipient_user_id, family_id, permission_type) WHERE revoked_at IS NULL"
    )
    op.execute("CREATE INDEX ix_pp_org_family_status ON partner_permissions (org_id, family_id, status)")
    op.execute("CREATE INDEX ix_pp_expiry ON partner_permissions (expires_at) WHERE revoked_at IS NULL")
    op.execute("""
        CREATE TABLE partner_permission_events (
            id uuid PRIMARY KEY,
            org_id uuid NOT NULL REFERENCES partner_organisations(id),
            family_id uuid NOT NULL,
            permission_id uuid NOT NULL REFERENCES partner_permissions(id),
            event text NOT NULL CHECK (event IN
                ('CREATED','ACTIVATED','ACCESSED','WARNED_72H','WARNED_24H','EXPIRED','REVOKED','REWRAPPED','ITEM_ADDED')),
            actor_type text NOT NULL,
            actor_id uuid,
            at timestamptz NOT NULL,
            details jsonb
        )
    """)
    op.execute("CREATE INDEX ix_ppe_permission ON partner_permission_events (permission_id, at)")
    # Warnings are sent once per grant (T-093).
    op.execute(
        "CREATE UNIQUE INDEX uq_ppe_warning_once ON partner_permission_events (permission_id, event) "
        "WHERE event IN ('WARNED_72H','WARNED_24H','EXPIRED')"
    )

    # ---------------------------------------------------------------- shares (T-091, T-094)
    op.execute("""
        CREATE TABLE partner_share_envelopes (
            id uuid PRIMARY KEY,
            org_id uuid NOT NULL REFERENCES partner_organisations(id),
            family_id uuid NOT NULL,
            consent_request_id uuid NOT NULL REFERENCES partner_consent_requests(id),
            object_kind text NOT NULL CHECK (object_kind IN ('DOCUMENT','FIELD_PROJECTION')),
            object_ref text NOT NULL CHECK (length(object_ref) <= 200),
            media_type text CHECK (length(media_type) <= 100),
            crypto_version text NOT NULL CHECK (crypto_version IN ('TJ-SHARE-v1','TJ-SHARE-v1-P256')),
            schema_version text NOT NULL,
            nonce bytea,
            auth_tag bytea,
            content_length bigint,
            content_sha256 bytea,
            storage text NOT NULL CHECK (storage IN ('S3','INLINE')),
            storage_key text,
            inline_ciphertext bytea CHECK (length(inline_ciphertext) <= 65552),  -- 64 KiB + GCM tag
            manifest jsonb,
            manifest_sig bytea,
            issuer_customer_key_id text,
            status text NOT NULL DEFAULT 'PREPARED' CHECK (status IN ('PREPARED','ACTIVE','REVOKED','DELETED')),
            created_at timestamptz NOT NULL,
            CHECK ((storage = 'S3') = (storage_key IS NOT NULL))
        )
    """)
    op.execute("CREATE INDEX ix_pse_org_family ON partner_share_envelopes (org_id, family_id)")
    op.execute("""
        CREATE TABLE partner_share_grants (
            share_id uuid NOT NULL REFERENCES partner_share_envelopes(id),
            permission_id uuid NOT NULL REFERENCES partner_permissions(id),
            org_id uuid NOT NULL REFERENCES partner_organisations(id),
            family_id uuid NOT NULL,
            CONSTRAINT pk_partner_share_grants PRIMARY KEY (share_id, permission_id)
        )
    """)
    op.execute("""
        CREATE TABLE partner_wrapped_keys (
            id uuid PRIMARY KEY,
            org_id uuid NOT NULL REFERENCES partner_organisations(id),
            family_id uuid NOT NULL,
            share_id uuid NOT NULL REFERENCES partner_share_envelopes(id),
            grant_id uuid NOT NULL REFERENCES partner_permissions(id),
            recipient_key_id uuid NOT NULL REFERENCES partner_user_keys(id),
            recipient_user_id uuid NOT NULL REFERENCES partner_users(id),
            crypto_version text NOT NULL,
            hpke_enc bytea NOT NULL CHECK (length(hpke_enc) <= 133),
            wrapped_dek bytea NOT NULL CHECK (length(wrapped_dek) <= 64),
            hpke_info bytea NOT NULL CHECK (length(hpke_info) <= 512),
            status text NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE','EXPIRED','REVOKED')),
            expires_at timestamptz NOT NULL,
            created_at timestamptz NOT NULL,
            revoked_at timestamptz,
            CONSTRAINT uq_partner_wrapped_keys_share_key UNIQUE (share_id, recipient_key_id)
        )
    """)
    op.execute("CREATE INDEX ix_pwk_recipient_status ON partner_wrapped_keys (recipient_user_id, status)")
    op.execute("CREATE INDEX ix_pwk_grant ON partner_wrapped_keys (grant_id)")
    op.execute("""
        CREATE TABLE partner_request_responses (
            id uuid PRIMARY KEY,
            org_id uuid NOT NULL REFERENCES partner_organisations(id),
            family_id uuid NOT NULL,
            request_item_id uuid NOT NULL REFERENCES partner_request_items(id),
            share_id uuid NOT NULL REFERENCES partner_share_envelopes(id),
            responded_by_customer_id uuid NOT NULL,
            responded_at timestamptz NOT NULL
        )
    """)
    op.execute("CREATE INDEX ix_prr_item ON partner_request_responses (request_item_id)")
    op.execute("""
        CREATE TABLE partner_rewrap_requests (
            id uuid PRIMARY KEY,
            org_id uuid NOT NULL REFERENCES partner_organisations(id),
            family_id uuid NOT NULL,
            permission_id uuid NOT NULL REFERENCES partner_permissions(id),
            share_id uuid NOT NULL REFERENCES partner_share_envelopes(id),
            new_key_id uuid NOT NULL REFERENCES partner_user_keys(id),
            endorsing_key_id uuid REFERENCES partner_user_keys(id),
            chain jsonb NOT NULL,
            status text NOT NULL DEFAULT 'PENDING'
                CHECK (status IN ('PENDING','DONE','REJECTED','REQUIRES_REAPPROVAL')),
            created_at timestamptz NOT NULL,
            completed_at timestamptz,
            CONSTRAINT uq_partner_rewrap_requests_target UNIQUE (share_id, permission_id, new_key_id)
        )
    """)
    op.execute("CREATE INDEX ix_prw_status ON partner_rewrap_requests (status)")

    # ---------------------------------------------------------------- row-level security
    tables = [t for t, *_ in CUSTOMER_ACCESS] + ["partner_request_counters"]
    for table in tables:
        op.execute(f"CREATE INDEX IF NOT EXISTS ix_{table}_org_id ON {table} (org_id)")
        for sql in tenant_rls(table):
            op.execute(sql)
        op.execute(f"REVOKE ALL ON {table} FROM admin_partner_app")
    op.execute("REVOKE ALL ON partner_request_counters FROM customer_partner_app")
    for table, read, ins, updatable in CUSTOMER_ACCESS:
        op.execute(f"REVOKE INSERT, UPDATE, DELETE ON {table} FROM customer_partner_app")
        if ins:
            op.execute(f"GRANT INSERT ON {table} TO customer_partner_app")
        if updatable:
            op.execute(f"GRANT UPDATE ({updatable}) ON {table} TO customer_partner_app")
        if read:
            op.execute(
                f"CREATE POLICY customer_family ON {table} TO customer_partner_app "
                "USING (family_id = tj_current_family()) WITH CHECK (family_id = tj_current_family())"
            )
    for table in WORKER_SYSTEM_READ:
        op.execute(
            f"CREATE POLICY worker_system_read ON {table} FOR SELECT TO partner_worker "
            "USING (tj_current_surface() = 'system')"
        )
    # Grant history and acceptances of decisions are evidence: never edited or deleted by the app.
    op.execute("REVOKE UPDATE, DELETE ON partner_permission_events FROM partner_app, partner_worker")
    op.execute("REVOKE DELETE ON partner_permissions, partner_wrapped_keys FROM partner_app, partner_worker")

    # The customer verifies recipients: their public keys and names, for its own family's requests only.
    op.execute("GRANT SELECT ON partner_user_keys TO customer_partner_app")
    op.execute("""
        CREATE POLICY customer_recipient_keys ON partner_user_keys FOR SELECT TO customer_partner_app
        USING (EXISTS (SELECT 1 FROM partner_consent_request_recipients r
                       WHERE r.user_id = partner_user_keys.user_id AND r.family_id = tj_current_family()))
    """)
    op.execute("REVOKE ALL ON partner_users FROM customer_partner_app")
    op.execute("GRANT SELECT (id, org_id, full_name) ON partner_users TO customer_partner_app")
    op.execute("""
        CREATE POLICY customer_recipient_users ON partner_users FOR SELECT TO customer_partner_app
        USING (EXISTS (SELECT 1 FROM partner_consent_request_recipients r
                       WHERE r.user_id = partner_users.id AND r.family_id = tj_current_family()))
    """)


def downgrade() -> None:
    op.execute("DROP POLICY IF EXISTS customer_recipient_users ON partner_users")
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON partner_users TO customer_partner_app")
    op.execute("DROP POLICY IF EXISTS customer_recipient_keys ON partner_user_keys")
    op.execute("REVOKE ALL ON partner_user_keys FROM customer_partner_app")
    for table in (
        "partner_rewrap_requests",
        "partner_request_responses",
        "partner_wrapped_keys",
        "partner_share_grants",
        "partner_share_envelopes",
        "partner_permission_events",
        "partner_permissions",
        "partner_consent_request_recipients",
        "partner_consent_request_items",
    ):
        op.execute(f"DROP TABLE IF EXISTS {table}")
    op.execute("ALTER TABLE partner_information_requests DROP CONSTRAINT IF EXISTS fk_pir_consent")
    for table in (
        "partner_consent_requests",
        "partner_request_comments",
        "partner_document_requests",
        "partner_request_items",
        "partner_information_requests",
        "partner_request_counters",
        "partner_purposes",
    ):
        op.execute(f"DROP TABLE IF EXISTS {table}")
