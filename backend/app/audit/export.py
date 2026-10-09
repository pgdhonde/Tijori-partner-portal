"""Audit exports and the nightly WORM copy (T-127; REQ-AUD-005, REQ-AUD-006).

* **Partner exports** (``POST /partner/audit/exports``, ``audit.export`` with step-up) are built
  by the worker from ``partner.audit.export_requested``: a CSV of the same fields the search API
  returns (never ``ip_enc``), watermarked in its header with who exported it and when. The file
  goes to the exports bucket and is downloaded through a presigned URL valid for 15 minutes.
* **The WORM copy**: each night the previous UTC day's events are written per organisation as
  JSON lines (with their row hashes) to the audit WORM bucket under Object Lock. Deviation: JSON
  lines, not Parquet (no columnar writer is a dependency yet); the content is the same.
"""

from __future__ import annotations

import base64
import csv
import hashlib
import io
import json
import uuid
from datetime import UTC, datetime, time, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit.models import AuditEvent, AuditExport
from app.audit.query import Filters, present
from app.audit.seal import WORM_RETENTION
from app.core.clock import utcnow
from app.core.consumer import Consumer
from app.core.db import use_org, use_system
from app.core.events import Event
from app.core.ids import Prefix, encode_id
from app.core.logging import get_logger
from app.core.storage import BucketClass, ObjectStore
from app.modules.organisations.models import Organisation
from app.modules.team.models import PartnerUser

log = get_logger(__name__)
WORM_JOB = "audit.worm_export"
MAX_EXPORT_ROWS = 100_000
DOWNLOAD_TTL_S = 15 * 60
COLUMNS = ("event_id", "occurred_at", "event_type", "actor_type", "actor_id", "actor_name", "actor_roles",
           "family_id", "family_name", "object_type", "object_id", "action", "purpose_code", "permission_id",
           "result", "request_id", "ip_prefix")  # fmt: skip


def _flat(row: dict[str, Any]) -> list[str]:
    actor, family, obj = row["actor"], row["family"] or {}, row["object"]
    values = [
        row["event_id"], row["occurred_at"].isoformat(), row["event_type"], actor["type"], actor["id"],
        actor["name"], ";".join(actor["roles"]), family.get("id"), family.get("display_name"),
        obj["type"], obj["id"], row["action"], row["purpose_code"], row["permission_id"], row["result"],
        row["request_id"], row["ip_prefix"],
    ]  # fmt: skip
    # Spreadsheet formula injection: a cell starting with = + - @ is prefixed with a quote.
    return ["" if v is None else ("'" + v if str(v)[:1] in "=+-@" else str(v)) for v in values]


class AuditExporter:
    def __init__(self, store: ObjectStore) -> None:
        self.store = store

    async def build(self, s: AsyncSession, export_id: uuid.UUID) -> AuditExport:
        export = (
            await s.execute(select(AuditExport).where(AuditExport.id == export_id).with_for_update())
        ).scalar_one()
        if export.status != "PENDING":
            return export
        filters = Filters.from_json(export.filters)
        requester = (
            await s.execute(select(PartnerUser).where(PartnerUser.id == export.requested_by))
        ).scalar_one()
        org = (
            await s.execute(select(Organisation.display_name).where(Organisation.id == export.org_id))
        ).scalar_one()
        rows: list[AuditEvent] = []
        if not filters.empty:
            q = await filters.apply(s, select(AuditEvent).order_by(AuditEvent.occurred_at, AuditEvent.id))
            rows = list((await s.execute(q.limit(MAX_EXPORT_ROWS + 1))).scalars())
        if len(rows) > MAX_EXPORT_ROWS:
            export.status, export.error, export.completed_at = "FAILED", "TOO_MANY_ROWS", utcnow()
            return export
        out = io.StringIO()
        out.write("# Tijori partner audit export\n")
        out.write(
            f"# Exported by {requester.full_name} ({encode_id(Prefix.USER, requester.id)}) "
            f"of {org} at {utcnow().isoformat()}\n"
        )
        out.write(f"# Filters: {json.dumps(export.filters, sort_keys=True)}\n")
        writer = csv.writer(out)
        writer.writerow(COLUMNS)
        for row in await present(s, rows):
            writer.writerow(_flat(row))
        data = out.getvalue().encode("utf-8")
        key = f"audit-exports/{export.org_id}/{export.id}.csv"
        await self.store.write(BucketClass.EXPORTS, key, data, content_type="text/csv")
        export.status, export.storage_key = "READY", key
        export.row_count, export.sha256 = len(rows), hashlib.sha256(data).hexdigest()
        export.completed_at = utcnow()
        await s.flush()
        return export

    def download_url(self, export: AuditExport) -> str:
        return self.store.presign_download(
            BucketClass.EXPORTS,
            export.storage_key or "",
            filename=f"tijori-audit-{export.id}.csv",
            ttl_s=DOWNLOAD_TTL_S,
        )

    async def worm_day(self, s: AsyncSession, day: datetime) -> int:
        """Write one UTC day's events, per organisation, to WORM. Returns how many files."""
        start = datetime.combine(day.date(), time(0), tzinfo=UTC)
        end = start + timedelta(days=1)
        await use_system(s)
        rows = list(
            (
                await s.execute(
                    select(AuditEvent)
                    .where(AuditEvent.occurred_at >= start, AuditEvent.occurred_at < end)
                    .order_by(AuditEvent.org_id, AuditEvent.occurred_at, AuditEvent.id)
                )
            ).scalars()
        )
        by_org: dict[str, list[str]] = {}
        for r in rows:
            by_org.setdefault(str(r.org_id) if r.org_id else "none", []).append(
                json.dumps(
                    {
                        "id": str(r.id),
                        "occurred_at": r.occurred_at.isoformat(),
                        "event_type": r.event_type,
                        "actor_type": r.actor_type,
                        "actor_id": str(r.actor_id) if r.actor_id else None,
                        "org_id": str(r.org_id) if r.org_id else None,
                        "family_id": str(r.family_id) if r.family_id else None,
                        "object": [r.object_type, str(r.object_id) if r.object_id else None],
                        "action": r.action,
                        "purpose_code": r.purpose_code,
                        "permission_id": str(r.permission_id) if r.permission_id else None,
                        "result": r.result,
                        "reason_code": r.reason_code,
                        "request_id": r.request_id,
                        "ip_prefix": str(r.ip_prefix) if r.ip_prefix else None,
                        "ip_enc": base64.b64encode(r.ip_enc).decode() if r.ip_enc else None,  # KMS-encrypted
                        "details": r.details,
                        "row_hash": r.row_hash.hex(),
                    },
                    sort_keys=True,
                )
            )
        for org, lines in by_org.items():
            key = f"audit-daily/{start:%Y/%m/%d}/{org}.jsonl"
            if await self.store.head(BucketClass.AUDIT_WORM, key) is not None:
                continue  # already copied (WORM objects cannot be overwritten anyway)
            await self.store.write(
                BucketClass.AUDIT_WORM,
                key,
                ("\n".join(lines) + "\n").encode(),
                content_type="application/x-ndjson",
                retain_until=end + WORM_RETENTION,
            )
        return len(by_org)

    def consumers(self) -> list[Consumer]:
        async def on_request(event: Event, s: AsyncSession) -> None:
            if event.org_id is None:
                return
            await use_org(s, event.org_id)
            await self.build(s, uuid.UUID(event.data["export_id"]))

        async def on_job(event: Event, s: AsyncSession) -> None:
            if event.data.get("job") == WORM_JOB:
                await self.worm_day(s, utcnow() - timedelta(days=1))

        return [
            Consumer("audit.exports", "partner.audit.export_requested", on_request),
            Consumer("audit.worm_export", "system.job.due", on_job),
        ]
