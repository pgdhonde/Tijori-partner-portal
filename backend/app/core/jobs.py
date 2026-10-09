"""Periodic job scheduler (T-014).

The scheduler never runs job logic itself. On each tick the leader writes a ``system.job.due``
event into the outbox for every job whose interval has started; workers consume and execute
it. The event ID is derived from (job, slot), so even if two schedulers briefly both believe
they lead, the second insert of the same slot is a no-op and the job runs once.
"""

from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import text

from app.core.clock import utcnow
from app.core.config import Surface
from app.core.db import Database, RlsContext
from app.core.events import validate
from app.core.logging import get_logger
from app.core.relay import Leadership

log = get_logger(__name__)
_SLOT_NAMESPACE = uuid.UUID("2f0e3c52-1b0a-4f43-9d55-7a2e7f0c6a10")


@dataclass(frozen=True)
class Job:
    name: str
    every: timedelta

    def slot(self, now: datetime) -> datetime:
        seconds = int(self.every.total_seconds())
        epoch = int(now.timestamp())
        return datetime.fromtimestamp(epoch - epoch % seconds, tz=UTC)


def slot_event_id(job: str, slot: datetime) -> uuid.UUID:
    return uuid.uuid5(_SLOT_NAMESPACE, f"{job}@{slot.isoformat()}")


class Scheduler:
    def __init__(self, db: Database, jobs: list[Job]) -> None:
        names = [j.name for j in jobs]
        if len(set(names)) != len(names):
            raise ValueError("duplicate job names")
        self._db = db
        self._jobs = jobs

    async def tick(self, now: datetime | None = None) -> int:
        """Enqueue every job's current slot. Returns how many new slots were enqueued."""
        now = now or utcnow()
        created = 0
        async with self._db.transaction(RlsContext(Surface.PARTNER, None)) as s:
            for job in self._jobs:
                slot = job.slot(now)
                data = {"job": job.name, "slot": slot.isoformat()}
                validate("system.job.due", 1, data)
                inserted = (
                    await s.execute(
                        text("""
                    INSERT INTO outbox_events
                        (id, event_type, event_version, aggregate_type, payload, occurred_at)
                    VALUES (:id, 'system.job.due', 1, 'job', CAST(:payload AS jsonb), :now)
                    ON CONFLICT (id) DO NOTHING RETURNING id
                """),
                        {"id": slot_event_id(job.name, slot), "payload": _json(data), "now": now},
                    )
                ).first()
                created += inserted is not None
        return created

    async def run(self, lease: Leadership, *, tick_s: float = 15, stop: asyncio.Event | None = None) -> None:
        stop = stop or asyncio.Event()
        while not stop.is_set():
            try:
                if await lease.try_acquire():
                    await self.tick()
            except Exception:
                log.exception("scheduler_tick_failed")
            await asyncio.sleep(tick_s)


def _json(data: dict[str, str]) -> str:
    import orjson  # noqa: PLC0415

    return orjson.dumps(data).decode()


# Jobs registered by modules as they are built (grant expiry sweep T-093, retention T-129, ...).
JOBS: list[Job] = [
    Job("partitions.ensure", timedelta(hours=6)),
    Job("families.expire_invitations", timedelta(hours=1)),
    Job("grants.sweep", timedelta(minutes=10)),
    Job("notifications.tasks_due", timedelta(minutes=15)),
    Job("notifications.deliver", timedelta(minutes=1)),
    Job("dashboard.refresh_counters", timedelta(hours=1)),
    Job("commissions.approve_due", timedelta(hours=24)),
    Job("audit.seal", timedelta(minutes=5)),
    Job("audit.verify_seals", timedelta(hours=24)),
    Job("audit.worm_export", timedelta(hours=24)),
    Job("privacy.retention", timedelta(hours=24)),
]
