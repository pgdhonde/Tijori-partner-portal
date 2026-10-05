"""T-007 / T-047: migrations, RLS coverage and tenant isolation against real PostgreSQL."""

from __future__ import annotations

import re
import uuid

import asyncpg
import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.core.config import Surface
from app.core.db import Database, RlsContext
from app.core.ids import uuid7
from app.core.models_base import Base
from app.models_registry import import_all_models
from tests.support.pg import PgCluster, downgrade, migrate

pytestmark = pytest.mark.usefixtures("clean_db")

LOGIN_ROLES = (
    "partner_migrator",
    "partner_app",
    "customer_partner_app",
    "admin_partner_app",
    "partner_worker",
)


async def _admin(pg: PgCluster) -> asyncpg.Connection:
    return await asyncpg.connect(pg.dsn(pg.admin_user))


async def test_no_login_role_can_bypass_rls(pg: PgCluster) -> None:
    conn = await _admin(pg)
    try:
        rows = await conn.fetch(
            "SELECT rolname, rolbypassrls, rolsuper FROM pg_roles WHERE rolname = ANY($1)", list(LOGIN_ROLES)
        )
    finally:
        await conn.close()
    assert {r["rolname"] for r in rows} == set(LOGIN_ROLES)
    assert all(not r["rolbypassrls"] and not r["rolsuper"] for r in rows)


async def test_every_org_scoped_table_has_forced_rls(pg: PgCluster) -> None:
    """RLS coverage (T-047): any table with org_id must have RLS enabled *and* forced."""
    conn = await _admin(pg)
    try:
        rows = await conn.fetch("""
            SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity,
                   (SELECT count(*) FROM pg_policy p WHERE p.polrelid = c.oid) AS policies
            FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = 'public' AND c.relkind IN ('r','p') AND NOT c.relispartition
              AND (EXISTS (SELECT 1 FROM pg_attribute a
                           WHERE a.attrelid = c.oid AND a.attname = 'org_id' AND NOT a.attisdropped)
                   OR c.relname = 'partner_organisations')
        """)
    finally:
        await conn.close()
    assert len(rows) >= 15
    missing = [
        r["relname"] for r in rows if not (r["relrowsecurity"] and r["relforcerowsecurity"] and r["policies"])
    ]
    assert missing == []


async def test_partitions_are_not_directly_readable_by_app_roles(pg: PgCluster) -> None:
    conn = await _admin(pg)
    try:
        partitions = await conn.fetch(
            "SELECT inhrelid::regclass::text AS name FROM pg_inherits WHERE inhparent = 'partner_audit_events'::regclass"
        )
        assert partitions, "audit partitions should be pre-created"
        for p in partitions:
            for role in ("partner_app", "partner_worker"):
                assert not await conn.fetchval(
                    "SELECT has_table_privilege($1, $2, 'SELECT')", role, p["name"]
                )
    finally:
        await conn.close()


async def test_models_match_migrated_schema(pg: PgCluster) -> None:
    """Drift test: SQLAlchemy models and migrations must agree on tables, columns, types, nullability."""
    import_all_models()
    db = Database(pg.sqlalchemy_url("partner_migrator"), use_null_pool=True)
    try:
        async with db.engine.connect() as conn:
            diff = await conn.run_sync(
                lambda sync: compare_metadata(
                    MigrationContext.configure(
                        sync,
                        opts={
                            "compare_type": True,
                            # Monthly partitions exist only in the database.
                            "include_name": lambda name, type_, _p: (
                                not (type_ == "table" and name is not None and re.search(r"_p\d{6}$", name))
                            ),
                        },
                    ),
                    Base.metadata,
                )
            )
    finally:
        await db.dispose()
    relevant = {"add_table", "remove_table", "add_column", "remove_column", "modify_type", "modify_nullable"}

    def kind(d: object) -> str:
        return (d[0][0] if isinstance(d, list) else d[0]) if d else ""  # type: ignore[index]

    problems = [d for d in diff if kind(d) in relevant and "alembic_version" not in str(d)]
    assert problems == []


async def _insert_org(db: Database, org_id: uuid.UUID, name: str) -> None:
    async with db.transaction(RlsContext(Surface.PARTNER, org_id)) as s:
        await s.execute(
            text(
                "INSERT INTO partner_organisations (id, legal_name, display_name, partner_type) "
                "VALUES (:id, :n, :n, 'LAWYER')"
            ),
            {"id": org_id, "n": name},
        )


async def test_tenant_isolation(db: Database) -> None:
    org_a, org_b = uuid7(), uuid7()
    await _insert_org(db, org_a, "A & Co")
    await _insert_org(db, org_b, "B & Co")

    async with db.transaction(RlsContext(Surface.PARTNER, org_a)) as s:
        names = (await s.execute(text("SELECT legal_name FROM partner_organisations"))).scalars().all()
    assert names == ["A & Co"]

    async with db.transaction(RlsContext(Surface.PARTNER, None)) as s:
        assert (await s.execute(text("SELECT count(*) FROM partner_organisations"))).scalar_one() == 0


async def test_cannot_write_into_another_tenant(db: Database) -> None:
    org_a, org_b = uuid7(), uuid7()
    await _insert_org(db, org_a, "A")
    await _insert_org(db, org_b, "B")
    with pytest.raises(DBAPIError, match="row-level security"):
        async with db.transaction(RlsContext(Surface.PARTNER, org_a)) as s:
            await s.execute(
                text("INSERT INTO partner_branches (id, org_id, name) VALUES (:id, :org, 'x')"),
                {"id": uuid7(), "org": org_b},
            )


async def test_rls_context_does_not_leak_between_transactions(db: Database) -> None:
    org_a = uuid7()
    await _insert_org(db, org_a, "A")
    async with db.engine.connect() as conn:
        async with conn.begin():
            await conn.execute(text("SELECT set_config('app.org_id', :o, true)"), {"o": str(org_a)})
            assert (await conn.execute(text("SELECT count(*) FROM partner_organisations"))).scalar_one() == 1
        async with conn.begin():
            assert (await conn.execute(text("SELECT count(*) FROM partner_organisations"))).scalar_one() == 0


async def test_audit_is_append_only(db: Database) -> None:
    org = uuid7()
    await _insert_org(db, org, "A")
    async with db.transaction(RlsContext(Surface.PARTNER, org)) as s:
        await s.execute(
            text(
                "INSERT INTO partner_audit_events (id, occurred_at, event_type, actor_type, org_id, action, result, row_hash) "
                "VALUES (gen_random_uuid(), now(), 't', 'SYSTEM', :o, 'a', 'ALLOWED', '\\x00')"
            ),
            {"o": org},
        )
    for stmt in ("UPDATE partner_audit_events SET action = 'x'", "DELETE FROM partner_audit_events"):
        with pytest.raises(DBAPIError, match="permission denied"):
            async with db.transaction(RlsContext(Surface.PARTNER, org)) as s:
                await s.execute(text(stmt))


async def test_builtin_roles_are_read_only_for_app(db: Database) -> None:
    async with db.transaction(RlsContext(Surface.PARTNER, None)) as s:
        assert (
            await s.execute(text("SELECT count(*) FROM partner_roles WHERE is_builtin"))
        ).scalar_one() == 10
    with pytest.raises(DBAPIError, match="permission denied"):
        async with db.transaction(RlsContext(Surface.PARTNER, None)) as s:
            await s.execute(text("UPDATE partner_role_capabilities SET capability_code = 'audit.read'"))


async def test_auth_lookup_is_the_only_cross_tenant_read(db: Database) -> None:
    org = uuid7()
    await _insert_org(db, org, "A")
    async with db.transaction(RlsContext(Surface.PARTNER, org)) as s:
        await s.execute(
            text(
                "INSERT INTO partner_users (id, org_id, email, full_name, password_hash, status) "
                "VALUES (:id, :o, 'a@x.in', 'A', 'h', 'ACTIVE')"
            ),
            {"id": uuid7(), "o": org},
        )
    async with db.transaction(RlsContext(Surface.PARTNER, None)) as s:
        assert (await s.execute(text("SELECT count(*) FROM partner_users"))).scalar_one() == 0
        row = (await s.execute(text("SELECT org_id, org_status FROM auth_find_login('A@X.IN')"))).one()
    assert row.org_id == org
    assert row.org_status == "DRAFT"


def test_migrations_downgrade_and_upgrade_cleanly(pg: PgCluster) -> None:
    downgrade(pg, "base")
    migrate(pg)
