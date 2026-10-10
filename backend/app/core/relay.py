"""Outbox relay and leader election (T-012, T-014; design §14.2).

Only one relay publishes at a time: leadership is a PostgreSQL session-level advisory lock held
on a dedicated connection. If that connection drops, the lock is released and another replica
takes over, so there is no split brain beyond the moment of hand-over. Within a batch rows are
claimed with ``FOR UPDATE SKIP LOCKED`` and marked published only after the broker confirms,
so the relay delivers at least once; consumers deduplicate by event ID (inbox).
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.core import telemetry
from app.core.broker import Broker, BrokerUnavailable
from app.core.clock import utcnow
from app.core.config import Surface
from app.core.db import Database, RlsContext
from app.core.events import Event, OutboxEvent
from app.core.logging import get_logger

log = get_logger(__name__)
BATCH_SIZE = 500
RELAY_LOCK_KEY = 0x7451_0001  # arbitrary, stable per role
SCHEDULER_LOCK_KEY = 0x7451_0002
LAG_SAMPLE_S = 15.0


class Leadership:
    """Holds a session-level advisory lock on its own connection while leader."""

    def __init__(self, db: Database, key: int) -> None:
        self._db = db
        self._key = key
        self._conn: AsyncConnection | None = None

    async def try_acquire(self) -> bool:
        if self._conn is not None:
            return await self.still_leader()
        conn = await self._db.engine.connect()
        try:
            got = bool(
                (await conn.execute(text("SELECT pg_try_advisory_lock(:k)"), {"k": self._key})).scalar()
            )
            await conn.commit()
        except Exception:
            await conn.close()
            raise
        if got:
            self._conn = conn
        else:
            await conn.close()
        return got

    async def still_leader(self) -> bool:
        if self._conn is None:
            return False
        try:
            await self._conn.execute(text("SELECT 1"))
            await self._conn.commit()
            return True
        except Exception:
            await self.release()
            return False

    async def release(self) -> None:
        if self._conn is None:
            return
        try:
            await self._conn.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": self._key})
            await self._conn.commit()
        except Exception:
            log.warning("leadership_release_failed")
        finally:
            await self._conn.close()
            self._conn = None


@asynccontextmanager
async def leader(db: Database, key: int) -> AsyncIterator[Leadership]:
    lease = Leadership(db, key)
    try:
        yield lease
    finally:
        await lease.release()


class OutboxRelay:
    def __init__(self, db: Database, broker: Broker, *, batch_size: int = BATCH_SIZE) -> None:
        self._db = db
        self._broker = broker
        self._batch = batch_size

    async def publish_batch(self) -> int:
        """Publish one batch. Returns how many events were confirmed by the broker."""
        published = 0
        async with self._db.transaction(RlsContext(Surface.PARTNER, None)) as s:
            rows = list(
                (
                    await s.execute(
                        select(OutboxEvent)
                        .where(OutboxEvent.published_at.is_(None))
                        .order_by(OutboxEvent.occurred_at)
                        .limit(self._batch)
                        .with_for_update(skip_locked=True)
                    )
                ).scalars()
            )
            for row in rows:
                try:
                    await self._broker.publish(
                        row.event_type, Event.from_row(row).to_bytes(), message_id=str(row.id)
                    )
                except BrokerUnavailable:
                    row.publish_attempts += 1
                    log.warning("outbox_publish_failed", event_type=row.event_type)
                    break  # keep order; retry the rest next tick
                row.published_at = utcnow()
                published += 1
        return published

    async def sample_lag(self) -> None:
        """Export the outbox lag and a heartbeat; the alerts fire on either going stale or high."""
        try:
            telemetry.instruments.outbox_lag.set(await outbox_lag_seconds(self._db))
        except Exception:
            log.exception("outbox_lag_sample_failed")
            return
        telemetry.instruments.relay_heartbeat.set(time.time())

    async def run(
        self, lease: Leadership, *, idle_sleep_s: float = 0.5, stop: asyncio.Event | None = None
    ) -> None:
        stop = stop or asyncio.Event()
        sampled = 0.0
        while not stop.is_set():
            if not await lease.try_acquire():
                await asyncio.sleep(5)
                continue
            try:
                count = await self.publish_batch()
            except Exception:
                log.exception("relay_batch_failed")
                count = 0
            if time.monotonic() - sampled >= LAG_SAMPLE_S:
                sampled = time.monotonic()
                await self.sample_lag()
            if count == 0:
                await asyncio.sleep(idle_sleep_s)


async def outbox_lag_seconds(db: Database) -> float:
    """Age of the oldest unpublished event (metric ``outbox_lag_seconds``, design §24)."""
    async with db.transaction(RlsContext(Surface.PARTNER, None)) as s:
        oldest = (
            await s.execute(text("SELECT min(occurred_at) FROM outbox_events WHERE published_at IS NULL"))
        ).scalar()
    return 0.0 if oldest is None else (utcnow() - oldest).total_seconds()
