"""Real-PostgreSQL test harness (T-007).

Uses ``TJ_TEST_PG_ADMIN_URL`` (superuser DSN, e.g. CI's postgres:16 service) when set; otherwise it
starts a throwaway cluster with the local ``initdb``/``pg_ctl`` on a free port. Roles mirror
``infra/local/init.sql``; migrations run as ``partner_migrator``; tests connect as ``partner_app``
so RLS and grants are exercised exactly as in production.
"""

from __future__ import annotations

import asyncio
import glob
import os
import shutil
import socket
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

import asyncpg

BACKEND_DIR = Path(__file__).resolve().parents[2]
TEST_DB = "tijori_partner_test"
ROLE_PASSWORD = "test-only"
APP_ROLES = ("partner_app", "customer_partner_app", "admin_partner_app", "partner_worker")
# Tables holding seed data from migrations; never truncated between tests.
SEEDED_TABLES = frozenset(
    {
        "alembic_version",
        "partner_types",
        "partner_capabilities",
        "partner_roles",
        "partner_role_capabilities",
        "partner_tiers",
        "partner_agreement_templates",
        "partner_onboarding_templates",
        "partner_purposes",
        "partner_nba_rulesets",
        "partner_attribution_rules",
        "partner_commission_plans",
        "partner_commission_plan_assignments",
        "partner_retention_policies",
    }
)


@dataclass
class PgCluster:
    host: str
    port: int
    admin_user: str
    admin_password: str | None
    data_dir: Path | None = None
    pg_ctl: str | None = None

    def dsn(self, user: str, database: str = TEST_DB, *, driver: str = "postgresql") -> str:
        password = self.admin_password if user == self.admin_user else ROLE_PASSWORD
        auth = f"{user}:{password}@" if password else f"{user}@"
        return f"{driver}://{auth}{self.host}:{self.port}/{database}"

    def sqlalchemy_url(self, user: str) -> str:
        return self.dsn(user, driver="postgresql+asyncpg")

    def stop(self) -> None:
        if self.pg_ctl and self.data_dir:
            subprocess.run(  # noqa: S603 - fixed local binary
                [self.pg_ctl, "-D", str(self.data_dir), "-m", "immediate", "stop"],
                check=False,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=60,
            )
            shutil.rmtree(self.data_dir.parent, ignore_errors=True)


def _find_pg_bin(name: str) -> str | None:
    found = shutil.which(name)
    if found:
        return found
    candidates = sorted(glob.glob(rf"C:\Program Files\PostgreSQL\*\bin\{name}.exe"), reverse=True)
    candidates += sorted(glob.glob(f"/usr/lib/postgresql/*/bin/{name}"), reverse=True)
    return candidates[0] if candidates else None


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


ORPHAN_AGE_S = 6 * 3600


def _sweep_orphans(pg_ctl: str) -> None:
    """Stop and delete test clusters left by killed runs (older than ORPHAN_AGE_S)."""
    import time  # noqa: PLC0415

    for root in Path(tempfile.gettempdir()).glob("tj-pg-*"):
        try:
            if time.time() - root.stat().st_mtime < ORPHAN_AGE_S:
                continue
            subprocess.run(  # noqa: S603
                [pg_ctl, "-D", str(root / "data"), "-m", "immediate", "stop"],
                check=False,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=60,
            )
            shutil.rmtree(root, ignore_errors=True)
        except (OSError, subprocess.TimeoutExpired):
            continue


def start_cluster() -> PgCluster | None:
    admin_url = os.environ.get("TJ_TEST_PG_ADMIN_URL")
    if admin_url:
        from urllib.parse import urlparse  # noqa: PLC0415

        u = urlparse(admin_url)
        return PgCluster(u.hostname or "127.0.0.1", u.port or 5432, u.username or "postgres", u.password)

    initdb, pg_ctl = _find_pg_bin("initdb"), _find_pg_bin("pg_ctl")
    if not initdb or not pg_ctl:
        return None
    _sweep_orphans(pg_ctl)
    root = Path(tempfile.mkdtemp(prefix="tj-pg-"))
    data = root / "data"
    subprocess.run(  # noqa: S603
        [initdb, "-D", str(data), "-U", "postgres", "-A", "trust", "-E", "UTF8", "--locale=C"],
        check=True,
        capture_output=True,
        timeout=120,
    )
    port = _free_port()
    # Never pipe pg_ctl's output: the server it spawns inherits the pipes and the read would never
    # finish (observed on Windows). Send everything to a log file instead.
    with (root / "pg_ctl.out").open("wb") as out:
        subprocess.run(  # noqa: S603
            [
                pg_ctl,
                "-D",
                str(data),
                "-l",
                str(root / "log"),
                "-w",
                "-t",
                "60",
                "start",
                "-o",
                f"-p {port} -c listen_addresses=127.0.0.1 -c fsync=off -c full_page_writes=off",
            ],
            check=True,
            stdin=subprocess.DEVNULL,
            stdout=out,
            stderr=subprocess.STDOUT,
            timeout=90,
        )
    return PgCluster("127.0.0.1", port, "postgres", None, data_dir=data, pg_ctl=pg_ctl)


async def ensure_nologin_roles(cluster: PgCluster) -> None:
    """Roles added by later milestones, for clusters created before them (idempotent)."""
    admin = await asyncpg.connect(cluster.dsn(cluster.admin_user, "postgres"))
    try:
        for role in ("partner_rls_definer", "partner_retention"):
            if not await admin.fetchval("SELECT 1 FROM pg_roles WHERE rolname = $1", role):
                await admin.execute(f"CREATE ROLE {role} NOLOGIN BYPASSRLS")
            await admin.execute(f"GRANT {role} TO partner_migrator")
    finally:
        await admin.close()


async def _prepare(cluster: PgCluster) -> None:
    admin = await asyncpg.connect(cluster.dsn(cluster.admin_user, "postgres"))
    try:
        await admin.execute(f'DROP DATABASE IF EXISTS "{TEST_DB}" WITH (FORCE)')
        for role in ("partner_migrator", *APP_ROLES):
            exists = await admin.fetchval("SELECT 1 FROM pg_roles WHERE rolname = $1", role)
            if not exists:
                await admin.execute(f"CREATE ROLE {role} LOGIN NOBYPASSRLS PASSWORD '{ROLE_PASSWORD}'")
        if not await admin.fetchval("SELECT 1 FROM pg_roles WHERE rolname = 'partner_rls_definer'"):
            await admin.execute("CREATE ROLE partner_rls_definer NOLOGIN BYPASSRLS")
        await admin.execute("GRANT partner_rls_definer TO partner_migrator")
        if not await admin.fetchval("SELECT 1 FROM pg_roles WHERE rolname = 'partner_retention'"):
            await admin.execute("CREATE ROLE partner_retention NOLOGIN BYPASSRLS")
        await admin.execute("GRANT partner_retention TO partner_migrator")
        await admin.execute(f'CREATE DATABASE "{TEST_DB}" OWNER partner_migrator')
    finally:
        await admin.close()
    db = await asyncpg.connect(cluster.dsn(cluster.admin_user))
    try:
        await db.execute("REVOKE CREATE ON SCHEMA public FROM PUBLIC")
        await db.execute("ALTER SCHEMA public OWNER TO partner_migrator")
        await db.execute(f"GRANT USAGE ON SCHEMA public TO {', '.join(APP_ROLES)}")
        await db.execute(f'GRANT CONNECT ON DATABASE "{TEST_DB}" TO {", ".join(APP_ROLES)}')
    finally:
        await db.close()


def migrate(cluster: PgCluster, revision: str = "head") -> None:
    from alembic import command  # noqa: PLC0415
    from alembic.config import Config  # noqa: PLC0415

    os.environ["TJ_MIGRATOR_DATABASE_URL"] = cluster.sqlalchemy_url("partner_migrator")
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    command.upgrade(cfg, revision)


def downgrade(cluster: PgCluster, revision: str) -> None:
    from alembic import command  # noqa: PLC0415
    from alembic.config import Config  # noqa: PLC0415

    os.environ["TJ_MIGRATOR_DATABASE_URL"] = cluster.sqlalchemy_url("partner_migrator")
    command.downgrade(Config(str(BACKEND_DIR / "alembic.ini")), revision)


def prepare_database(cluster: PgCluster) -> None:
    asyncio.run(_prepare(cluster))
    migrate(cluster)


async def truncate_all(cluster: PgCluster) -> None:
    conn = await asyncpg.connect(cluster.dsn(cluster.admin_user))
    try:
        rows = await conn.fetch(
            "SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p') AND NOT c.relispartition"
        )
        tables = [r["relname"] for r in rows if r["relname"] not in SEEDED_TABLES]
        # TRUNCATE ... CASCADE would also empty seed tables that reference tenants (partner_roles),
        # so delete instead, with FK triggers off for this superuser cleanup session only.
        async with conn.transaction():
            await conn.execute("SET LOCAL session_replication_role = replica")
            for table in tables:
                await conn.execute(f'DELETE FROM "{table}"')  # noqa: S608 - names from pg_class
            await conn.execute(
                "DELETE FROM partner_role_capabilities WHERE role_id IN "
                "(SELECT id FROM partner_roles WHERE NOT is_builtin)"
            )
            await conn.execute("DELETE FROM partner_roles WHERE NOT is_builtin")
            # Seeds have no creating admin; anything a test created through the admin API does.
            await conn.execute("DELETE FROM partner_tiers WHERE created_by_admin IS NOT NULL")
            await conn.execute("DELETE FROM partner_agreement_templates WHERE created_by_admin IS NOT NULL")
            await conn.execute("DELETE FROM partner_purposes WHERE created_by_admin IS NOT NULL")
            await conn.execute("DELETE FROM partner_nba_rulesets WHERE created_by_admin IS NOT NULL")
            await conn.execute("UPDATE partner_nba_rulesets SET status = 'ACTIVE'")
            await conn.execute(
                "DELETE FROM partner_commission_plan_assignments WHERE created_by_admin IS NOT NULL"
            )
            await conn.execute("UPDATE partner_commission_plan_assignments SET effective_to = NULL")
            await conn.execute("DELETE FROM partner_commission_plans WHERE created_by_admin IS NOT NULL")
            await conn.execute("DELETE FROM partner_attribution_rules WHERE created_by_admin IS NOT NULL")
            await conn.execute("UPDATE partner_attribution_rules SET status = 'ACTIVE'")
            await conn.execute(
                "UPDATE partner_retention_policies SET retention_days = CASE data_class "
                "WHEN 'AUDIT_EVENTS' THEN 2922 WHEN 'REFERRAL_CLICKS' THEN 90 WHEN 'NOTIFICATIONS' THEN 396 "
                "WHEN 'INVITATION_CONTACTS' THEN 90 WHEN 'SESSIONS' THEN 90 WHEN 'IDEMPOTENCY_KEYS' THEN 1 "
                "WHEN 'OFFBOARDED_USERS' THEN 365 WHEN 'REVOKED_SHARES' THEN 1 END, updated_by_admin = NULL"
            )
    finally:
        await conn.close()
