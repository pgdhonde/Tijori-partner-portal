"""Synthetic load-test dataset (T-133; REQ-TEST-005). **Synthetic data only.**

Creates organisations, advisors, families (links, assignments and list snapshots) and tasks in a
**staging** or local database, signs every advisor in through the identity service (password +
TOTP, as the API would), and writes ``credentials.json`` for k6: one refresh token and CSRF
token per advisor, plus the IDs that advisor may read. k6 exchanges them for access tokens.

Run from ``backend/`` with the target environment's settings (never production):

    python ../tests/load/data-seed/seed.py --orgs 20 --advisors 10 --families 500
        --out ../tests/load/credentials.json

Sizes default to the design §22.1 working set (200 active advisors, 10,000 families). The file
holds live staging session secrets: it is gitignored and should be deleted after the run.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import pathlib
import sys
import uuid
from datetime import timedelta
from typing import Any

BACKEND = pathlib.Path(__file__).resolve().parents[3] / "backend"
sys.path.insert(0, str(BACKEND))

from sqlalchemy import text  # noqa: E402

from app.audit.writer import RequestMeta  # noqa: E402
from app.bootstrap import Services, build_services  # noqa: E402
from app.core.clock import utcnow  # noqa: E402
from app.core.config import (  # noqa: E402
    Environment,
    Surface,
    get_settings,
)
from app.core.db import RlsContext  # noqa: E402
from app.core.ids import Prefix, encode_id, uuid7  # noqa: E402
from tests.support.factories import create_link, create_org, create_user  # noqa: E402

FIRST = ["Asha", "Ravi", "Neha", "Kiran", "Meera", "Arjun", "Divya", "Sanjay", "Pooja", "Vikram"]
LAST = ["Rao", "Shah", "Iyer", "Mehta", "Kapoor", "Nair", "Joshi", "Menon", "Bose", "Patel"]


async def seed(services: Services, *, orgs: int, advisors: int, families: int) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    n = 0
    for o in range(orgs):
        org = await create_org(services, name=f"Load Test Partners {o:03d} (synthetic)")
        team = []
        for a in range(advisors):
            email = f"load-{o:03d}-{a:02d}@loadtest.invalid"
            team.append(await create_user(services, org, email=email, roles=(("ADVISOR", "ASSIGNED", None),)))
        links: dict[uuid.UUID, list[uuid.UUID]] = {u.id: [] for u in team}
        for f in range(families):
            owner = team[f % len(team)]
            link = await create_link(services, org, assign_user=owner.id)
            links[owner.id].append(link)
            async with services.db.transaction(RlsContext(Surface.PARTNER, org)) as s:
                await s.execute(
                    text(
                        "INSERT INTO partner_family_snapshots (family_link_id, org_id, display_name, "
                        "readiness_overall, readiness_sort, members_count, last_interaction_at, updated_at) "
                        "VALUES (:l, :o, :n, :r, :r, 4, now() - make_interval(hours => :h), now())"
                    ),
                    {
                        "l": link,
                        "o": org,
                        "n": f"{LAST[f % 10]} Family {f:04d}",
                        "r": (f * 7) % 100,
                        "h": f % 500,
                    },
                )
                await s.execute(
                    text(
                        "INSERT INTO partner_tasks (id, org_id, family_link_id, title, owner_type, "
                        "owner_ref, due_at, created_by) VALUES (:id, :o, :l, 'Synthetic follow-up', "
                        "'PARTNER_USER', :u, :due, :u)"
                    ),
                    {
                        "id": uuid7(),
                        "o": org,
                        "l": link,
                        "u": owner.id,
                        "due": utcnow() + timedelta(days=f % 14 + 1),
                    },
                )
        for user in team:
            n += 1
            meta = RequestMeta(ip=f"10.{200 + n // 62500 % 50}.{n // 250 % 250}.{n % 250}")  # one per user
            first = await services.identity.login(user.email, user.password, meta, None)
            if not first.challenge_token:
                raise RuntimeError("seeded users have TOTP, so login must ask for it")
            done = await services.identity.verify_mfa(
                first.challenge_token, "TOTP", user.totp_now(), meta, None
            )
            out.append(
                {
                    "user_id": encode_id(Prefix.USER, user.id),
                    "refresh_token": done.refresh_token,
                    "csrf_token": done.csrf_token,
                    "family_ids": [encode_id(Prefix.FAMILY_LINK, x) for x in links[user.id]],
                }
            )
    return out


async def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--orgs", type=int, default=20)
    parser.add_argument("--advisors", type=int, default=10)
    parser.add_argument("--families", type=int, default=500)
    parser.add_argument("--out", type=pathlib.Path, default=pathlib.Path("credentials.json"))
    args = parser.parse_args()
    settings = get_settings()
    if settings.env == Environment.PROD:
        sys.exit("refusing to seed synthetic load data into production")
    services = build_services(settings)
    try:
        users = await seed(services, orgs=args.orgs, advisors=args.advisors, families=args.families)
    finally:
        await services.aclose()
    args.out.write_text(json.dumps({"users": users}), encoding="utf-8")
    print(f"{len(users)} advisors signed in; credentials written to {args.out}")  # noqa: T201 - a CLI


if __name__ == "__main__":
    asyncio.run(main())
