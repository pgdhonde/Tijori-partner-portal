-- T-003: per-surface database roles (design §7.7). LOCAL DEVELOPMENT ONLY.
-- No application role may have BYPASSRLS; a test asserts this (T-007).

CREATE ROLE partner_migrator     LOGIN PASSWORD 'dev-only-migrator' NOBYPASSRLS;
CREATE ROLE partner_app          LOGIN PASSWORD 'dev-only-partner-app' NOBYPASSRLS;
CREATE ROLE customer_partner_app LOGIN PASSWORD 'dev-only-customer-app' NOBYPASSRLS;
CREATE ROLE admin_partner_app    LOGIN PASSWORD 'dev-only-admin-app' NOBYPASSRLS;
CREATE ROLE partner_worker       LOGIN PASSWORD 'dev-only-worker' NOBYPASSRLS;

-- NOLOGIN owner of the narrow SECURITY DEFINER auth lookups (auth_find_login, auth_resolve_session).
-- It cannot log in; only those functions run with its privileges (design �7.7).
CREATE ROLE partner_rls_definer  NOLOGIN BYPASSRLS;
GRANT partner_rls_definer TO partner_migrator;

-- NOLOGIN owner of tj_retention_purge (T-129): the only role that may delete expired data.
CREATE ROLE partner_retention    NOLOGIN BYPASSRLS;
GRANT partner_retention TO partner_migrator;

-- The migrator owns the schema; app roles get object grants from migrations.
GRANT CONNECT ON DATABASE tijori_partner TO partner_migrator, partner_app, customer_partner_app, admin_partner_app, partner_worker;
ALTER DATABASE tijori_partner OWNER TO partner_migrator;

\connect tijori_partner
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
ALTER SCHEMA public OWNER TO partner_migrator;
GRANT USAGE ON SCHEMA public TO partner_app, customer_partner_app, admin_partner_app, partner_worker;
