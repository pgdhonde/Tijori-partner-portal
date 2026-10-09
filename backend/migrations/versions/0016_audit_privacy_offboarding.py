"""Termination reports, audit seals and exports, retention and DSR (T-126 – T-129).

Revision ID: 0016
Revises: 0015
Create Date: 2026-10-09

* ``partner_audit_seals`` is the audit hash chain: one row per sealed window, platform-wide.
  The seal worker reads ``partner_audit_events`` across organisations in system context
  (a new ``worker_system_read`` policy), only to hash rows.
* Retention purges run through ``tj_retention_purge``, a SECURITY DEFINER function owned by the
  NOLOGIN role ``partner_retention`` (created with the other roles, outside migrations). No app
  role gains DELETE on these tables; the worker can only call the function, one data class at a
  time, with a cutoff the function bounds by the policy's own minimum.
* Referral click rows are rolled up into ``partner_referral_click_daily`` before they are
  deleted, so funnel counts survive the 90-day raw retention (design §18.4).
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from app.core.migration_helpers import tenant_rls

revision: str = "0016"
down_revision: str | None = "0015"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# data class, days, action, description (design §18.4 defaults; admins may lengthen them)
POLICIES = (
    ("AUDIT_EVENTS", 2922, "DROP_PARTITION", "Audit events: 8 years, then the partition is dropped once its WORM copy is verified"),
    ("REFERRAL_CLICKS", 90, "DELETE", "Raw referral clicks: 90 days (daily counts kept)"),
    ("NOTIFICATIONS", 396, "DELETE", "In-app notifications: 13 months"),
    ("INVITATION_CONTACTS", 90, "ANONYMISE", "Invitation contact of an ended family link: 90 days after it ended"),
    ("SESSIONS", 90, "DELETE", "Ended sessions, refresh tokens and sign-in challenges: 90 days after they ended"),
    ("IDEMPOTENCY_KEYS", 1, "DELETE", "Idempotency keys: 24 hours"),
    ("OFFBOARDED_USERS", 365, "ANONYMISE", "Former members: contact details removed after 1 year (the name stays for history)"),
    ("REVOKED_SHARES", 1, "DELETE", "Ciphertext of revoked or expired shares: 24 hours"),
)  # fmt: skip
# The function refuses a cutoff more recent than this many days, whatever the policy says.
MINIMUM_DAYS = {"AUDIT_EVENTS": 2922, "IDEMPOTENCY_KEYS": 1, "REVOKED_SHARES": 1}


def upgrade() -> None:
    # ---------------------------------------------------------------- termination (T-126)
    op.execute("""
        CREATE TABLE partner_org_terminations (
            id uuid PRIMARY KEY,
            org_id uuid NOT NULL UNIQUE REFERENCES partner_organisations(id),
            terminated_at timestamptz NOT NULL,
            report jsonb NOT NULL CHECK (pg_column_size(report) <= 8192),
            checklist jsonb NOT NULL CHECK (pg_column_size(checklist) <= 8192),
            completed_at timestamptz,
            updated_at timestamptz
        )
    """)
    for sql in tenant_rls("partner_org_terminations"):
        op.execute(sql)
    op.execute(
        "CREATE POLICY admin_read ON partner_org_terminations FOR SELECT TO admin_partner_app "
        "USING (tj_current_surface() = 'admin')"
    )
    op.execute("REVOKE ALL ON partner_org_terminations FROM partner_app, customer_partner_app")
    op.execute("REVOKE UPDATE, DELETE ON partner_org_terminations FROM partner_worker, admin_partner_app")
    op.execute("REVOKE INSERT ON partner_org_terminations FROM admin_partner_app")
    op.execute(
        "GRANT UPDATE (checklist, completed_at, updated_at) ON partner_org_terminations TO admin_partner_app"
    )

    # ---------------------------------------------------------------- audit seals and exports (T-127)
    op.execute("""
        CREATE TABLE partner_audit_seals (
            seq bigint PRIMARY KEY CHECK (seq > 0),
            window_start timestamptz NOT NULL,
            window_end timestamptz NOT NULL,
            row_count integer NOT NULL CHECK (row_count >= 0),
            merkle_root bytea NOT NULL CHECK (length(merkle_root) = 32),
            prev_hash bytea NOT NULL CHECK (length(prev_hash) = 32),
            seal_hash bytea NOT NULL CHECK (length(seal_hash) = 32),
            worm_key text,
            verified_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now(),
            CHECK (window_end > window_start)
        )
    """)
    op.execute("REVOKE ALL ON partner_audit_seals FROM partner_app, customer_partner_app")
    op.execute("REVOKE UPDATE, DELETE ON partner_audit_seals FROM partner_worker, admin_partner_app")
    op.execute("REVOKE INSERT ON partner_audit_seals FROM admin_partner_app")
    op.execute("GRANT UPDATE (worm_key, verified_at) ON partner_audit_seals TO partner_worker")
    op.execute(
        "CREATE POLICY worker_system_read ON partner_audit_events FOR SELECT TO partner_worker "
        "USING (tj_current_surface() = 'system')"
    )
    # The family's access log (T-128): the customer surface reads its own family's rows only.
    op.execute(
        "CREATE POLICY customer_family_read ON partner_audit_events FOR SELECT TO customer_partner_app "
        "USING (family_id IS NOT NULL AND family_id = tj_current_family())"
    )
    op.execute("""
        CREATE TABLE partner_audit_exports (
            id uuid PRIMARY KEY,
            org_id uuid NOT NULL REFERENCES partner_organisations(id),
            requested_by uuid NOT NULL REFERENCES partner_users(id),
            filters jsonb NOT NULL CHECK (pg_column_size(filters) <= 2048),
            status text NOT NULL CHECK (status IN ('PENDING','READY','FAILED')),
            storage_key text,
            row_count integer,
            sha256 text CHECK (sha256 ~ '^[0-9a-f]{64}$'),
            error text CHECK (length(error) <= 200),
            created_at timestamptz NOT NULL,
            completed_at timestamptz,
            CHECK ((status = 'READY') = (storage_key IS NOT NULL))
        )
    """)
    op.execute("CREATE INDEX ix_pae_org ON partner_audit_exports (org_id, created_at DESC)")
    for sql in tenant_rls("partner_audit_exports"):
        op.execute(sql)
    op.execute("REVOKE ALL ON partner_audit_exports FROM customer_partner_app, admin_partner_app")
    op.execute("REVOKE UPDATE, DELETE ON partner_audit_exports FROM partner_app, partner_worker")
    op.execute(
        "GRANT UPDATE (status, storage_key, row_count, sha256, error, completed_at) "
        "ON partner_audit_exports TO partner_worker"
    )

    # ---------------------------------------------------------------- retention and DSR (T-129)
    op.execute("""
        CREATE TABLE partner_retention_policies (
            data_class text PRIMARY KEY CHECK (data_class ~ '^[A-Z][A-Z_]{2,40}$'),
            retention_days integer NOT NULL CHECK (retention_days >= 1),
            action text NOT NULL CHECK (action IN ('DELETE','ANONYMISE','DROP_PARTITION')),
            description text NOT NULL,
            updated_at timestamptz NOT NULL DEFAULT now(),
            updated_by_admin uuid
        )
    """)
    bind = op.get_bind()
    for data_class, days, action, description in POLICIES:
        bind.execute(
            sa.text(
                "INSERT INTO partner_retention_policies (data_class, retention_days, action, description) "
                "VALUES (:c, :d, :a, :t)"
            ),
            {"c": data_class, "d": days, "a": action, "t": description},
        )
    op.execute(
        "REVOKE INSERT, UPDATE, DELETE ON partner_retention_policies FROM partner_app, partner_worker, admin_partner_app"
    )
    op.execute("REVOKE ALL ON partner_retention_policies FROM customer_partner_app")
    op.execute(
        "GRANT UPDATE (retention_days, updated_at, updated_by_admin) ON partner_retention_policies TO admin_partner_app"
    )
    op.execute("""
        CREATE TABLE partner_referral_click_daily (
            org_id uuid NOT NULL REFERENCES partner_organisations(id),
            code_id uuid NOT NULL REFERENCES partner_referral_codes(id),
            day date NOT NULL,
            clicks integer NOT NULL CHECK (clicks >= 0),
            CONSTRAINT pk_partner_referral_click_daily PRIMARY KEY (code_id, day)
        )
    """)
    for sql in tenant_rls("partner_referral_click_daily"):
        op.execute(sql)
    op.execute("REVOKE ALL ON partner_referral_click_daily FROM customer_partner_app")
    op.execute(
        "REVOKE INSERT, UPDATE, DELETE ON partner_referral_click_daily FROM partner_app, partner_worker, admin_partner_app"
    )
    op.execute("""
        CREATE TABLE partner_dsr_requests (
            id uuid PRIMARY KEY,
            org_id uuid NOT NULL REFERENCES partner_organisations(id),
            family_link_id uuid REFERENCES partner_family_links(id),
            kind text NOT NULL CHECK (kind IN ('CORRECTION','DELETION')),
            subject text NOT NULL CHECK (subject IN ('INVITATION_CONTACT','INVITATION_NAME')),
            status text NOT NULL CHECK (status IN ('RECEIVED','COMPLETED','REJECTED')),
            received_at timestamptz NOT NULL,
            due_at timestamptz NOT NULL,
            completed_at timestamptz,
            resolution text CHECK (length(resolution) <= 500),
            created_by_admin uuid NOT NULL,
            completed_by_admin uuid,
            CHECK ((status = 'RECEIVED') = (completed_at IS NULL))
        )
    """)
    op.execute("CREATE INDEX ix_pdsr_org ON partner_dsr_requests (org_id, status)")
    for sql in tenant_rls("partner_dsr_requests"):
        op.execute(sql)
    op.execute(
        "CREATE POLICY admin_read ON partner_dsr_requests FOR SELECT TO admin_partner_app "
        "USING (tj_current_surface() = 'admin')"
    )
    op.execute("REVOKE ALL ON partner_dsr_requests FROM partner_app, customer_partner_app, partner_worker")
    op.execute("REVOKE UPDATE, DELETE ON partner_dsr_requests FROM admin_partner_app")
    op.execute(
        "GRANT UPDATE (status, completed_at, resolution, completed_by_admin) ON partner_dsr_requests TO admin_partner_app"
    )
    # Correcting or deleting invitation details is done by the admin surface, on these columns only.
    op.execute(
        "GRANT UPDATE (invitation_contact_enc, invitation_contact_bidx, invitation_display_name, updated_at) "
        "ON partner_family_links TO admin_partner_app"
    )
    op.execute("GRANT SELECT (id, org_id) ON partner_family_links TO admin_partner_app")

    # The share-ciphertext purge finds ended shares across organisations (IDs only).
    op.execute(
        "CREATE POLICY worker_system_read ON partner_share_grants FOR SELECT TO partner_worker "
        "USING (tj_current_surface() = 'system')"
    )

    # ---------------------------------------------------------------- the purge function (T-129)
    op.execute("""
        DO $$ BEGIN
            IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'partner_retention') THEN
                RAISE EXCEPTION 'role partner_retention (NOLOGIN BYPASSRLS) must exist before migration 0016';
            END IF;
        END $$
    """)
    grants = (
        "GRANT SELECT, DELETE ON partner_referral_events, partner_notifications, partner_refresh_tokens, "
        "partner_sessions, partner_auth_challenges, idempotency_keys TO partner_retention",
        "GRANT SELECT, INSERT, UPDATE ON partner_referral_click_daily TO partner_retention",
        "GRANT SELECT ON partner_retention_policies TO partner_retention",
        "GRANT SELECT, UPDATE (invitation_contact_enc, invitation_contact_bidx, invitation_display_name) "
        "ON partner_family_links TO partner_retention",
        "GRANT SELECT, UPDATE (email, phone, password_hash) ON partner_users TO partner_retention",
        "GRANT EXECUTE ON FUNCTION tj_current_org(), tj_current_surface() TO partner_retention",
    )
    for sql in grants:
        op.execute(sql)
    op.execute("GRANT CREATE ON SCHEMA public TO partner_retention")
    minimum = " ".join(f"WHEN '{k}' THEN {v}" for k, v in MINIMUM_DAYS.items())
    op.execute(f"""
        CREATE FUNCTION tj_retention_purge(p_class text, p_cutoff timestamptz) RETURNS bigint
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
        DECLARE
            policy_days integer;
            floor_days integer := CASE p_class {minimum} ELSE 1 END;
            n bigint := 0;
            m bigint := 0;
        BEGIN
            SELECT retention_days INTO policy_days FROM partner_retention_policies WHERE data_class = p_class;
            IF policy_days IS NULL THEN
                RAISE EXCEPTION 'unknown data class %', p_class;
            END IF;
            -- Never purge more recent data than the policy (or its hard floor) allows.
            -- (one minute of tolerance: the caller's clock and this transaction's now() differ slightly)
            IF p_cutoff > now() - make_interval(days => greatest(policy_days, floor_days)) + interval '1 minute' THEN
                RAISE EXCEPTION 'cutoff % is inside the retention period of %', p_cutoff, p_class;
            END IF;
            CASE p_class
            WHEN 'REFERRAL_CLICKS' THEN
                INSERT INTO partner_referral_click_daily (org_id, code_id, day, clicks)
                SELECT org_id, code_id, (occurred_at AT TIME ZONE 'Asia/Kolkata')::date, count(*)
                FROM partner_referral_events WHERE type = 'CLICK' AND occurred_at < p_cutoff
                GROUP BY 1, 2, 3
                ON CONFLICT (code_id, day) DO UPDATE SET clicks = partner_referral_click_daily.clicks + EXCLUDED.clicks;
                DELETE FROM partner_referral_events WHERE type = 'CLICK' AND occurred_at < p_cutoff;
                GET DIAGNOSTICS n = ROW_COUNT;
            WHEN 'NOTIFICATIONS' THEN
                DELETE FROM partner_notifications WHERE created_at < p_cutoff;
                GET DIAGNOSTICS n = ROW_COUNT;
            WHEN 'SESSIONS' THEN
                DELETE FROM partner_refresh_tokens t USING partner_sessions s
                WHERE t.session_id = s.id AND s.status <> 'ACTIVE'
                  AND coalesce(s.revoked_at, s.absolute_expires_at) < p_cutoff;
                DELETE FROM partner_sessions WHERE status <> 'ACTIVE'
                  AND coalesce(revoked_at, absolute_expires_at) < p_cutoff;
                GET DIAGNOSTICS n = ROW_COUNT;
                DELETE FROM partner_auth_challenges WHERE expires_at < p_cutoff;
                GET DIAGNOSTICS m = ROW_COUNT;
                n := n + m;
            WHEN 'IDEMPOTENCY_KEYS' THEN
                DELETE FROM idempotency_keys WHERE expires_at < p_cutoff;
                GET DIAGNOSTICS n = ROW_COUNT;
            WHEN 'INVITATION_CONTACTS' THEN
                UPDATE partner_family_links
                SET invitation_contact_enc = NULL, invitation_contact_bidx = NULL, invitation_display_name = NULL
                WHERE status = 'ENDED' AND ended_at < p_cutoff
                  AND (invitation_contact_enc IS NOT NULL OR invitation_display_name IS NOT NULL);
                GET DIAGNOSTICS n = ROW_COUNT;
            WHEN 'OFFBOARDED_USERS' THEN
                UPDATE partner_users
                SET email = 'former-' || id::text || '@offboarded.invalid', phone = NULL, password_hash = NULL
                WHERE status = 'OFFBOARDED' AND offboarded_at < p_cutoff
                  AND email NOT LIKE 'former-%@offboarded.invalid';
                GET DIAGNOSTICS n = ROW_COUNT;
            ELSE
                RAISE EXCEPTION 'data class % is not purged by this function', p_class;
            END CASE;
            RETURN n;
        END $$
    """)
    op.execute("ALTER FUNCTION tj_retention_purge(text, timestamptz) OWNER TO partner_retention")
    op.execute("REVOKE CREATE ON SCHEMA public FROM partner_retention")
    op.execute("REVOKE ALL ON FUNCTION tj_retention_purge(text, timestamptz) FROM PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION tj_retention_purge(text, timestamptz) TO partner_worker")


def downgrade() -> None:
    op.execute("DROP FUNCTION IF EXISTS tj_retention_purge(text, timestamptz)")
    op.execute(
        "REVOKE UPDATE (invitation_contact_enc, invitation_contact_bidx, invitation_display_name, updated_at) "
        "ON partner_family_links FROM admin_partner_app"
    )
    op.execute("REVOKE SELECT (id, org_id) ON partner_family_links FROM admin_partner_app")
    op.execute("DROP POLICY IF EXISTS worker_system_read ON partner_audit_events")
    op.execute("DROP POLICY IF EXISTS customer_family_read ON partner_audit_events")
    op.execute("DROP POLICY IF EXISTS worker_system_read ON partner_share_grants")
    for table in (
        "partner_dsr_requests",
        "partner_referral_click_daily",
        "partner_retention_policies",
        "partner_audit_exports",
        "partner_audit_seals",
        "partner_org_terminations",
    ):
        op.execute(f"DROP TABLE IF EXISTS {table} CASCADE")
    # Explicit tables (partitions inherit through their parent; their owners may differ).
    retained = (
        "partner_referral_events, partner_notifications, partner_refresh_tokens, partner_sessions, "
        "partner_auth_challenges, idempotency_keys, partner_family_links, partner_users"
    )
    op.execute(f"""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'partner_retention') THEN
                REVOKE ALL ON {retained} FROM partner_retention;
                REVOKE EXECUTE ON FUNCTION tj_current_org(), tj_current_surface() FROM partner_retention;
            END IF;
        END $$
    """)
