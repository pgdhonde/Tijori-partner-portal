"""Local development stack without Docker.

    python scripts/dev_stack.py            # start DB (if needed), migrate, seed, serve API on :8000
    python scripts/dev_stack.py --port 8100  # if port 8000 is taken
    python scripts/dev_stack.py --stop     # stop the dev database

* PostgreSQL: a private cluster in backend/.devdb on port 54329, using your installed PostgreSQL
  binaries. Your own PostgreSQL service and its data are never touched.
* Redis: an in-process fake (rate limiting and caches work; nothing persists).
* Email: written to backend/.devdb/mail/ (one file per message), so invitation links can be followed.
* The seeded TOTP secret is printed once; add it to an authenticator app to sign in.

Development only: trust authentication on 127.0.0.1, throwaway keys per run.
"""

from __future__ import annotations

import argparse
import asyncio
import subprocess
import sys
from pathlib import Path
from typing import Any

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from tests.support import pg  # noqa: E402

DEV_ROOT = BACKEND / ".devdb"
DATA = DEV_ROOT / "data"
PORT = 54329
API_PORT = 8000
SPA_ORIGIN = "http://localhost:8080"
DEMO_EMAIL = "owner@demo.tijori.ai"
DEMO_PASSWORD = "Tijori demo passphrase 2026"
SEED_MARKER = DEV_ROOT / "seeded.txt"


def _pg_ctl() -> str:
    binary = pg._find_pg_bin("pg_ctl")
    if not binary:
        sys.exit("PostgreSQL binaries not found. Install PostgreSQL 16+ or add its bin directory to PATH.")
    return binary


def _running(pg_ctl: str) -> bool:
    return (
        subprocess.run([pg_ctl, "-D", str(DATA), "status"], capture_output=True, check=False).returncode == 0
    )


def start_database() -> pg.PgCluster:
    pg_ctl = _pg_ctl()
    fresh = not DATA.exists()
    if fresh:
        initdb = pg._find_pg_bin("initdb")
        DEV_ROOT.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            [initdb, "-D", str(DATA), "-U", "postgres", "-A", "trust", "-E", "UTF8", "--locale=C"],
            check=True,
            capture_output=True,
            timeout=120,
        )
    if not _running(pg_ctl):
        with (DEV_ROOT / "pg_ctl.out").open("wb") as out:
            subprocess.run(
                [
                    pg_ctl,
                    "-D",
                    str(DATA),
                    "-l",
                    str(DEV_ROOT / "postgres.log"),
                    "-w",
                    "-t",
                    "60",
                    "start",
                    "-o",
                    f"-p {PORT} -c listen_addresses=127.0.0.1",
                ],
                check=True,
                stdin=subprocess.DEVNULL,
                stdout=out,
                stderr=subprocess.STDOUT,
                timeout=90,
            )
    cluster = pg.PgCluster("127.0.0.1", PORT, "postgres", None)
    if fresh:
        asyncio.run(pg._prepare(cluster))
    asyncio.run(pg.ensure_nologin_roles(cluster))  # roles added after this cluster was created
    pg.migrate(cluster)
    return cluster


def stop_database() -> None:
    pg_ctl = _pg_ctl()
    if DATA.exists() and _running(pg_ctl):
        subprocess.run(
            [pg_ctl, "-D", str(DATA), "-m", "fast", "stop"],
            check=False,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    print("dev database stopped")


async def seed(services: object) -> None:
    from tests.support.factories import create_org, create_user  # noqa: PLC0415

    if SEED_MARKER.exists():
        print(SEED_MARKER.read_text(encoding="utf-8"))
        return
    org = await create_org(services, name="Demo Partners LLP")  # type: ignore[arg-type]
    user = await create_user(
        services,  # type: ignore[arg-type]
        org,
        email=DEMO_EMAIL,
        password=DEMO_PASSWORD,
        roles=(("PARTNER_OWNER", "ORG", None),),
    )
    import pyotp  # noqa: PLC0415

    uri = pyotp.TOTP(user.totp_secret or "").provisioning_uri(
        name=DEMO_EMAIL, issuer_name="Tijori Partner (dev)"
    )
    text = (
        "Demo partner owner (development only)\n"
        f"  email:       {DEMO_EMAIL}\n"
        f"  password:    {DEMO_PASSWORD}\n"
        f"  TOTP secret: {user.totp_secret}\n"
        f"  otpauth URI: {uri}\n"
        "Add the secret to an authenticator app (Google Authenticator, 1Password, ...).\n"
    )
    SEED_MARKER.write_text(text, encoding="utf-8")
    print(text)


async def seed_referral_link(services: object, email: str) -> None:
    """The demo organisation's default referral link (M5). Idempotent, so existing dev
    databases gain it too; deployed stacks issue it from the partner.org.activated consumer."""
    from sqlalchemy import text  # noqa: PLC0415

    from app.core.config import Surface  # noqa: PLC0415
    from app.core.db import RlsContext  # noqa: PLC0415

    svc: Any = services
    async with svc.db.transaction(RlsContext(Surface.PARTNER, None)) as s:
        org = (await s.execute(text("SELECT org_id FROM auth_find_login(:e)"), {"e": email})).scalar_one()
    async with svc.db.transaction(RlsContext(Surface.PARTNER, org)) as s:
        await svc.referral_codes.issue_default(s, org)


def dev_keys() -> dict[str, str]:
    """Stable dev-only keys, so data encrypted in one run can be read in the next."""
    import base64  # noqa: PLC0415
    import json  # noqa: PLC0415
    import secrets  # noqa: PLC0415

    path = DEV_ROOT / "dev-keys.json"
    if not path.exists():
        keys = {
            name: base64.b64encode(secrets.token_bytes(32)).decode()
            for name in ("local_data_key", "blind_index_key", "cursor_hmac_key")
        }
        path.write_text(json.dumps(keys), encoding="utf-8")
    loaded: dict[str, str] = json.loads(path.read_text(encoding="utf-8"))
    if "referral_token_key" not in loaded:  # added in M5; older dev key files gain it here
        loaded["referral_token_key"] = base64.b64encode(secrets.token_bytes(32)).decode()
        path.write_text(json.dumps(loaded), encoding="utf-8")
    return loaded


def serve(cluster: pg.PgCluster, port: int) -> None:
    import fakeredis  # noqa: PLC0415
    import uvicorn  # noqa: PLC0415

    from app.bootstrap import build_services  # noqa: PLC0415
    from app.core.config import Environment, Settings  # noqa: PLC0415
    from app.entrypoints.partner_api import build  # noqa: PLC0415

    settings = Settings(
        env=Environment.DEV,
        database_url=cluster.sqlalchemy_url("partner_app"),
        partner_allowed_origins=[SPA_ORIGIN],
        public_base_url=SPA_ORIGIN,
        **dev_keys(),
    )
    from app.adapters.email import DevMailbox  # noqa: PLC0415

    mailbox = DEV_ROOT / "mail"
    services = build_services(settings, redis=fakeredis.FakeAsyncRedis(), email=DevMailbox(mailbox))

    async def seed_then_release() -> None:
        from scripts.dev_families import seed_families  # noqa: PLC0415

        await seed(services)
        await seed_families(services, DEMO_EMAIL)  # demo families for the M3 screens
        await seed_referral_link(services, DEMO_EMAIL)  # the default referral link (M5)
        await services.db.dispose()  # the server runs on a different event loop

    asyncio.run(seed_then_release())
    print(f"API: http://localhost:{port}   (SPA origin allowed: {SPA_ORIGIN})")
    print(f"Emails (invitation and reset links) are written to {mailbox}")
    uvicorn.run(build(settings, services), host="127.0.0.1", port=port, log_level="info")


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--stop", action="store_true", help="stop the dev database and exit")
    parser.add_argument("--port", type=int, default=API_PORT, help="API port (default 8000)")
    args = parser.parse_args()
    if args.stop:
        stop_database()
        return
    serve(start_database(), args.port)


if __name__ == "__main__":
    main()
