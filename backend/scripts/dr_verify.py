"""Verify a restored or promoted database after a DR failover or drill (T-136, ops/runbooks/dr.md).

    TJ_DATABASE_URL=<partner_worker URL of the restored database> \\
    TJ_S3_BUCKET_PREFIX=tj-dr TJ_S3_REGION=ap-south-2 \\
        python scripts/dr_verify.py --failure-at 2026-10-10T04:30:00Z [--json report.json]

Checks, all read-only except the verifier's ``verified_at`` stamps:

1. The audit seal chain recomputes from the restored rows: no row changed, none missing.
2. The newest seal matches its WORM copy in the DR region's audit bucket, which replicated
   independently of the database, so the two copies vouch for each other.
3. Recovery point: the newest committed audit event and outbox event, against ``--failure-at``.
   RPO is the gap (REQ-AVAIL-002: at most 5 minutes).

Exit status 0 only if 1 and 2 pass and the RPO is within the objective.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from pathlib import Path

from sqlalchemy import func, select, text

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.audit.models import AuditEvent, AuditSeal
from app.audit.seal import AuditSealer
from app.core.config import Surface, get_settings
from app.core.db import Database, RlsContext, use_system
from app.core.storage import BucketClass, ObjectStore, S3ObjectStore

RPO_OBJECTIVE = timedelta(minutes=5)


@dataclass
class Report:
    seals_checked: int
    seal_mismatches: list[int]
    last_seal_seq: int | None
    worm_matches_last_seal: bool
    last_audit_event_at: str | None
    last_outbox_event_at: str | None
    failure_at: str
    rpo_seconds: float | None
    rpo_within_objective: bool

    @property
    def ok(self) -> bool:
        return not self.seal_mismatches and self.worm_matches_last_seal and self.rpo_within_objective


async def verify_restore(db: Database, store: ObjectStore, *, failure_at: datetime) -> Report:
    sealer = AuditSealer(store)
    async with db.transaction(RlsContext(Surface.PARTNER, None)) as s:
        await use_system(s)
        mismatches = await sealer.verify(s)
        checked = (await s.execute(select(func.count()).select_from(AuditSeal))).scalar_one()
        last = (
            await s.execute(select(AuditSeal).order_by(AuditSeal.seq.desc()).limit(1))
        ).scalar_one_or_none()
        last_event = (await s.execute(select(func.max(AuditEvent.occurred_at)))).scalar()
        last_outbox = (await s.execute(text("SELECT max(occurred_at) FROM outbox_events"))).scalar()

    worm_ok = last is None  # an empty trail has nothing to compare
    if last is not None and last.worm_key:
        copy = json.loads(await store.read(BucketClass.AUDIT_WORM, last.worm_key))
        worm_ok = copy["seq"] == last.seq and copy["seal_hash"] == last.seal_hash.hex()

    newest = max((t for t in (last_event, last_outbox) if t is not None), default=None)
    rpo = None if newest is None else max(0.0, (failure_at - newest).total_seconds())
    return Report(
        seals_checked=checked,
        seal_mismatches=mismatches,
        last_seal_seq=None if last is None else last.seq,
        worm_matches_last_seal=worm_ok,
        last_audit_event_at=None if last_event is None else last_event.isoformat(),
        last_outbox_event_at=None if last_outbox is None else last_outbox.isoformat(),
        failure_at=failure_at.isoformat(),
        rpo_seconds=rpo,
        rpo_within_objective=rpo is not None and rpo <= RPO_OBJECTIVE.total_seconds(),
    )


async def _run(failure_at: datetime) -> Report:
    settings = get_settings()
    if settings.database_url is None:
        raise SystemExit("TJ_DATABASE_URL (partner_worker on the restored database) is required")
    db = Database(settings.database_url.get_secret_value(), pool_size=1)
    store = S3ObjectStore(
        prefix=settings.s3_bucket_prefix, region=settings.s3_region, endpoint_url=settings.s3_endpoint_url
    )
    try:
        report = await verify_restore(db, store, failure_at=failure_at)
    finally:
        await db.dispose()
    return report


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "--failure-at",
        required=True,
        type=datetime.fromisoformat,
        help="When the primary stopped (drill: when the replica was cut off), ISO 8601 with offset.",
    )
    parser.add_argument(
        "--json", type=Path, help="Also write the report here (attach it to the drill record)."
    )
    args = parser.parse_args()
    if args.failure_at.tzinfo is None:
        parser.error("--failure-at needs a timezone, e.g. 2026-10-10T04:30:00+00:00")
    report = asyncio.run(_run(args.failure_at))
    body = json.dumps({**asdict(report), "ok": report.ok}, indent=2)
    print(body)
    if args.json is not None:
        args.json.write_text(body + "\n", encoding="utf-8")
    raise SystemExit(0 if report.ok else 1)


if __name__ == "__main__":
    main()
