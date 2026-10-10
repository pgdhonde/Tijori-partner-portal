"""End-to-end test stack in one process (T-134). Local and CI only; never deployed.

    python scripts/e2e_stack.py            # what Playwright's webServer runs

Starts, each on 127.0.0.1:

* PostgreSQL: a private, throwaway cluster in ``backend/.e2edb`` on port 54339, recreated on
  every start (your own PostgreSQL and the dev stack's ``.devdb`` are never touched);
* the partner API (8201), the customer API (8202) and the admin API (8203), each on its own
  database role, as deployed;
* the worker: every consumer, fed by the outbox relay through an in-memory broker;
* the built SPA (``frontend/build/web``, built with ``API_BASE_URL=http://localhost:8201``) on 8200;
* a **control API** on 8204 that plays the outside world for the tests: seeding partners and
  families in the fake core platform, a family accepting a link or approving access (with the
  reference customer client, so shares are really encrypted), core events and due jobs.

The control API exists only in this script. It is not a router of any product surface.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import functools
import http.server
import secrets
import shutil
import socketserver
import subprocess
import sys
import threading
import types
import uuid
from pathlib import Path
from typing import Any

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

import fakeredis  # noqa: E402
import httpx2  # noqa: E402
import uvicorn  # noqa: E402
from fastapi import FastAPI  # noqa: E402

from app.adapters.email import DevMailbox  # noqa: E402
from app.bootstrap import build_services, build_worker_consumers  # noqa: E402
from app.core.broker import InMemoryBroker  # noqa: E402
from app.core.clock import utcnow  # noqa: E402
from app.core.config import Environment, Settings, Surface  # noqa: E402
from app.core.consumer import ConsumerRuntime  # noqa: E402
from app.core.db import Database, RlsContext  # noqa: E402
from app.core.events import Event  # noqa: E402
from app.core.ids import Prefix, encode_id, uuid7  # noqa: E402
from app.core.jobs import slot_event_id  # noqa: E402
from app.core.maintenance import MAINTENANCE  # noqa: E402
from app.core.relay import OutboxRelay  # noqa: E402
from app.core.storage import MemoryObjectStore  # noqa: E402
from app.entrypoints import admin_partner_api, customer_partner_api, partner_api  # noqa: E402
from app.ports.core_platform import FakeCoreAdapter, FamilyProfile  # noqa: E402
from tests.integration.test_families import FULL_SCOPE, readiness  # noqa: E402
from tests.support import pg  # noqa: E402
from tests.support.auth import ADMIN_ISSUER, CUSTOMER_ISSUER, AdminIdP, CustomerIdP  # noqa: E402
from tests.support.factories import create_org, create_user  # noqa: E402
from tests.support.sharing import approve  # noqa: E402
from tests.support.zk_client import ReferenceCustomer  # noqa: E402

ROOT = BACKEND / ".e2edb"
PG_PORT = 54339
SPA, PARTNER, CUSTOMER, ADMIN, CONTROL = 8200, 8201, 8202, 8203, 8204
SPA_ORIGIN = f"http://localhost:{SPA}"
SPA_DIR = BACKEND.parent / "frontend" / "build" / "web"


def start_database() -> pg.PgCluster:
    """A fresh private cluster for every run, so tests never see a previous run's data."""
    pg_ctl, initdb = pg._find_pg_bin("pg_ctl"), pg._find_pg_bin("initdb")
    if not pg_ctl or not initdb:
        sys.exit("PostgreSQL binaries not found (install PostgreSQL 16+ or add its bin to PATH)")
    data = ROOT / "data"
    if data.exists():
        subprocess.run([pg_ctl, "-D", str(data), "-m", "fast", "stop"], capture_output=True, check=False)
        shutil.rmtree(data, ignore_errors=True)
    ROOT.mkdir(exist_ok=True)
    subprocess.run(
        [initdb, "-D", str(data), "-U", "postgres", "-A", "trust", "-E", "UTF8", "--locale=C"],
        check=True, capture_output=True, timeout=120,
    )  # fmt: skip
    # Output to a file, not a pipe: on Windows the server inherits pipe handles and pg_ctl hangs.
    with (ROOT / "pg_ctl.out").open("wb") as out:
        subprocess.run(
            [pg_ctl, "-D", str(data), "-l", str(ROOT / "postgres.log"), "-w", "-t", "60", "start",
             "-o", f"-p {PG_PORT} -c listen_addresses=127.0.0.1"],
            check=True, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT, timeout=90,
        )  # fmt: skip
    cluster = pg.PgCluster("127.0.0.1", PG_PORT, "postgres", None)
    asyncio.run(pg._prepare(cluster))
    pg.migrate(cluster)
    return cluster


def keys() -> dict[str, str]:
    return {
        name: base64.b64encode(secrets.token_bytes(32)).decode()
        for name in ("local_data_key", "blind_index_key", "cursor_hmac_key", "referral_token_key")
    }


class Stack:
    def __init__(self, cluster: pg.PgCluster) -> None:
        self.customer_idp, self.admin_idp = CustomerIdP(), AdminIdP()
        shared = {
            "env": Environment.DEV,
            "partner_allowed_origins": [SPA_ORIGIN],
            "public_base_url": SPA_ORIGIN,
            "customer_jwks": self.customer_idp.jwks_json(),
            "customer_token_issuer": CUSTOMER_ISSUER,
            "admin_jwks": self.admin_idp.jwks_json(),
            "admin_token_issuer": ADMIN_ISSUER,
            "referral_edge_secret": secrets.token_urlsafe(32),
            **keys(),
        }
        self.cluster = cluster
        self.settings = {
            role: Settings(database_url=cluster.sqlalchemy_url(role), **shared)
            for role in ("partner_app", "customer_partner_app", "admin_partner_app", "partner_worker")
        }
        self.redis = fakeredis.FakeAsyncRedis()
        self.core = FakeCoreAdapter()
        self.store = MemoryObjectStore()
        self.mail = DevMailbox(ROOT / "mail")
        common = {"redis": self.redis, "email": self.mail, "core": self.core, "store": self.store}
        self.partner = build_services(self.settings["partner_app"], **common)
        self.customer = build_services(self.settings["customer_partner_app"], **common)
        self.admin = build_services(self.settings["admin_partner_app"], **common)
        self.broker = InMemoryBroker(max_deliveries=3)
        self.worker_db = Database(cluster.sqlalchemy_url("partner_worker"))

    async def start_worker(self) -> None:
        runtime = ConsumerRuntime(self.worker_db, self.broker)
        consumers = build_worker_consumers(
            self.settings["partner_worker"], self.worker_db,
            email=self.mail, redis=self.redis, core=self.core, store=self.store,
        )  # fmt: skip
        for consumer in (MAINTENANCE, *consumers):
            await runtime.register(consumer)
        relay = OutboxRelay(self.worker_db, self.broker)

        async def pump() -> None:
            while True:
                with contextlib.suppress(Exception):
                    await relay.publish_batch()
                    await self.broker.drain()
                await asyncio.sleep(0.2)

        self._pump = asyncio.create_task(pump())

    async def publish(self, event_type: str, family_id: uuid.UUID | None, data: dict[str, Any]) -> None:
        event = Event(uuid7(), event_type, 1, utcnow(), "family", family_id, None, None, family_id, data)
        await self.broker.publish(event_type, event.to_bytes(), message_id=str(event.id))
        await self.broker.drain()

    def control(self) -> FastAPI:  # noqa: PLR0915 - one small handler per test capability
        app = FastAPI(title="e2e control (test only)")
        customer_api = f"http://127.0.0.1:{CUSTOMER}"

        @app.get("/health")
        async def health() -> dict[str, str]:
            return {"status": "ok"}

        @app.post("/seed/partner")
        async def seed_partner(body: dict[str, Any]) -> dict[str, Any]:
            org = await create_org(self.partner, name=body.get("name", "E2E Advisory LLP"))
            owner = await create_user(self.partner, org, email=f"owner-{org.hex[-10:]}@e2e.tijori.ai",
                                      roles=(("PARTNER_OWNER", "ORG", None),))  # fmt: skip
            advisor = await create_user(self.partner, org, email=f"advisor-{org.hex[-10:]}@e2e.tijori.ai",
                                        roles=(("ADVISOR", "ASSIGNED", None),))  # fmt: skip
            async with self.partner.db.transaction(RlsContext(Surface.PARTNER, org)) as s:
                code = await self.partner.referral_codes.issue_default(s, org)

            def who(u: Any) -> dict[str, str]:
                return {"id": encode_id(Prefix.USER, u.id), "email": u.email, "password": u.password,
                        "totp_secret": u.totp_secret}  # fmt: skip

            return {
                "org_id": encode_id(Prefix.ORGANISATION, org),
                "owner": who(owner),
                "advisor": who(advisor),
                "referral_code": code.code if code else None,
            }

        @app.post("/seed/family")
        async def seed_family(body: dict[str, Any]) -> dict[str, str]:
            family = uuid.uuid4()
            name = body.get("name", "Mehta Family")
            self.core.families[family] = FamilyProfile(family, name, "R. Mehta", 4, "FAMILY_PLUS", "Pune", 1)
            self.core.readiness[family] = readiness(family, int(body.get("readiness", 40)))
            self.core.customers_by_contact[body["contact"].lower()] = family
            return {"family_id": str(family)}

        def family_headers(family_id: str) -> dict[str, str]:
            return self.customer_idp.headers(uuid.UUID(family_id))

        @app.post("/family/{family_id}/accept-latest")
        async def accept(family_id: str) -> dict[str, str]:
            async with httpx2.AsyncClient(base_url=customer_api) as http:
                links = (
                    await http.get("/api/v1/app/partner-links", headers=family_headers(family_id))
                ).json()["data"]
                pending = next(link for link in links if link["status"] == "PENDING_CUSTOMER_ACCEPTANCE")
                r = await http.post(
                    f"/api/v1/app/partner-links/{pending['id']}/accept",
                    headers=family_headers(family_id),
                    json={"summary_scope": FULL_SCOPE},
                )
                r.raise_for_status()
            return {"link_id": pending["id"]}

        @app.post("/family/{family_id}/approve-latest")
        async def approve_latest(family_id: str) -> dict[str, str]:
            w = types.SimpleNamespace(customer=family_headers(family_id))
            async with httpx2.AsyncClient(base_url=customer_api) as http:
                listed = await http.get(
                    "/api/v1/app/partner-consent-requests", headers=w.customer, params={"status": "PENDING"}
                )
                [consent, *_] = listed.json()["data"]
                r = await approve(http, w, consent["id"], ReferenceCustomer())  # type: ignore[arg-type]
                r.raise_for_status()
            return {"consent_request_id": consent["id"]}

        @app.post("/family/{family_id}/revoke-all")
        async def revoke_all(family_id: str) -> dict[str, int]:
            async with httpx2.AsyncClient(base_url=customer_api) as http:
                grants = (
                    await http.get("/api/v1/app/partner-permissions", headers=family_headers(family_id))
                ).json()["data"]
                done = 0
                for g in grants:
                    if g["status"] == "ACTIVE":
                        r = await http.post(f"/api/v1/app/partner-permissions/{g['id']}/revoke",
                                            headers=family_headers(family_id), json={})  # fmt: skip
                        done += r.status_code == 200
            return {"revoked": done}

        @app.post("/referral/signup-and-pay")
        async def referral_journey(body: dict[str, Any]) -> dict[str, str]:
            """The visitor's side: a click at the edge, a signup and a first payment in core."""
            import hashlib  # noqa: PLC0415
            import hmac  # noqa: PLC0415
            import json  # noqa: PLC0415
            import time  # noqa: PLC0415

            click = json.dumps(
                {"code": body["code"], "visitor_hash": secrets.token_hex(32), "bot_score": 90}
            ).encode()
            stamp = str(int(time.time()))
            secret = self.settings["partner_app"].referral_edge_secret
            if secret is None:
                raise RuntimeError("the e2e stack always configures an edge secret")
            sig = hmac.new(secret.get_secret_value().encode(), stamp.encode() + b"." + click, hashlib.sha256)
            async with httpx2.AsyncClient(base_url=f"http://127.0.0.1:{PARTNER}") as http:
                r = await http.post(
                    "/api/v1/public/referrals/click",
                    content=click,
                    headers={"Content-Type": "application/json", "X-Tj-Edge-Timestamp": stamp,
                             "X-Tj-Edge-Signature": sig.hexdigest()},
                )  # fmt: skip
                r.raise_for_status()
            token = r.json()["token"]
            customer, family = uuid.uuid4(), uuid.uuid4()
            ids = {"family_id": str(family), "customer_id": str(customer)}
            await self.publish("core.customer.signed_up", family, {**ids, "ref_token": token})
            await asyncio.sleep(0.5)  # let the relay deliver the attribution first
            payment = {
                "payment_id": f"pay_{customer.hex[:8]}",
                "plan_code": "FAMILY_PLUS",
                "gross_minor": int(body.get("gross_minor", 118_000)),
                "tax_minor": int(body.get("tax_minor", 18_000)),
            }
            await self.publish("core.subscription.paid", family, {**ids, **payment})
            return {"customer_id": str(customer)}

        @app.get("/mail/latest")
        async def latest_mail(to: str) -> dict[str, str]:
            """The newest email sent to ``to`` (DevMailbox files), as its key: value lines."""
            safe = "".join(ch if ch.isalnum() or ch in "@._-" else "_" for ch in to)
            files = sorted((ROOT / "mail").glob(f"*-{safe}-*.txt"))
            if not files:
                return {}
            fields: dict[str, str] = {}
            for line in files[-1].read_text(encoding="utf-8").splitlines():
                key, sep, value = line.partition(": ")
                if sep:
                    fields[key.strip().lower()] = value.strip()
            return fields

        @app.post("/core/event")
        async def core_event(body: dict[str, Any]) -> dict[str, str]:
            family = uuid.UUID(body["family_id"]) if body.get("family_id") else None
            await self.publish(
                body["type"], family, {**({"family_id": str(family)} if family else {}), **body["data"]}
            )
            return {"status": "published"}

        @app.post("/jobs/{name}")
        async def run_job(name: str) -> dict[str, str]:
            now = utcnow()
            event = Event(slot_event_id(name, now), "system.job.due", 1, now, "job", None, None, None, None,
                          {"job": name, "slot": now.isoformat()})  # fmt: skip
            await self.broker.publish("system.job.due", event.to_bytes(), message_id=str(event.id))
            await self.broker.drain()
            return {"status": "ran"}

        @app.get("/admin/token")
        async def admin_token(roles: str = "PARTNER_COMPLIANCE") -> dict[str, str]:
            return {"token": self.admin_idp.token(tuple(roles.split(",")))}

        return app


def serve_spa() -> None:
    if not (SPA_DIR / "index.html").exists():
        sys.exit(
            "Build the SPA first: cd frontend && flutter build web --dart-define=API_BASE_URL=http://localhost:8201"
        )

    class SpaHandler(http.server.SimpleHTTPRequestHandler):
        """Like nginx's ``try_files $uri /index.html``: app routes load the app."""

        def send_head(self) -> Any:
            if not (SPA_DIR / self.path.split("?", 1)[0].lstrip("/")).is_file():
                self.path = "/index.html"
            return super().send_head()

        def log_message(self, *_: Any) -> None:  # quiet
            pass

    handler = functools.partial(SpaHandler, directory=str(SPA_DIR))

    class Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
        daemon_threads = True

    threading.Thread(target=Server(("127.0.0.1", SPA), handler).serve_forever, daemon=True).start()


async def main(cluster: pg.PgCluster) -> None:
    stack = Stack(cluster)
    await stack.start_worker()
    serve_spa()
    servers = [
        uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
        for app, port in (
            (partner_api.build(stack.settings["partner_app"], stack.partner), PARTNER),
            (customer_partner_api.build(stack.settings["customer_partner_app"], stack.customer), CUSTOMER),
            (admin_partner_api.build(stack.settings["admin_partner_app"], stack.admin), ADMIN),
            (stack.control(), CONTROL),
        )
    ]
    print(f"e2e stack: SPA {SPA_ORIGIN}, APIs {PARTNER}/{CUSTOMER}/{ADMIN}, control {CONTROL}", flush=True)
    await asyncio.gather(*(s.serve() for s in servers))


if __name__ == "__main__":
    asyncio.run(main(start_database()))  # the database starts before the event loop
