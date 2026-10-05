"""Idempotent event consumers (T-012, design §14.2).

A consumer's handler runs inside one database transaction together with an insert into
``inbox_processed(consumer, event_id)``. A duplicate delivery hits the primary key and is
skipped, so side effects happen exactly once even though delivery is at-least-once. Raising
from the handler rolls back the transaction (including the inbox row) and the broker retries;
after ``MAX_DELIVERIES`` the message goes to the dead-letter queue.
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import Text, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from app.core.broker import Broker
from app.core.clock import utcnow
from app.core.config import Surface
from app.core.db import Database, RlsContext
from app.core.events import Event
from app.core.logging import get_logger
from app.core.models_base import Base

log = get_logger(__name__)

EventHandler = Callable[[Event, AsyncSession], Awaitable[None]]


class InboxProcessed(Base):
    """One row per (consumer, event) already handled; the dedupe key for exactly-once effects."""

    __tablename__ = "inbox_processed"

    consumer: Mapped[str] = mapped_column(Text, primary_key=True)
    event_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    processed_at: Mapped[datetime]


@dataclass(frozen=True)
class Consumer:
    name: str  # also the queue name
    pattern: str  # AMQP topic pattern, e.g. "partner.session.*"
    handle: EventHandler


class ConsumerRuntime:
    def __init__(self, db: Database, broker: Broker) -> None:
        self._db = db
        self._broker = broker

    async def register(self, consumer: Consumer) -> None:
        async def on_message(body: bytes, attempt: int) -> None:
            event = Event.from_bytes(body)
            await self.process(consumer, event, attempt)

        await self._broker.subscribe(consumer.name, consumer.pattern, on_message)

    async def process(self, consumer: Consumer, event: Event, attempt: int = 1) -> bool:
        """Returns False when the event was already processed (duplicate delivery)."""
        # Handlers act for the event's tenant, so RLS applies to anything they touch.
        async with self._db.transaction(RlsContext(Surface.PARTNER, event.org_id)) as s:
            claimed = (
                await s.execute(
                    text(
                        "INSERT INTO inbox_processed (consumer, event_id, processed_at) VALUES (:c, :e, :t) "
                        "ON CONFLICT DO NOTHING RETURNING event_id"
                    ),
                    {"c": consumer.name, "e": event.id, "t": utcnow()},
                )
            ).first()
            if claimed is None:
                return False
            try:
                await consumer.handle(event, s)
            except Exception:
                log.exception(
                    "consumer_failed", consumer=consumer.name, event_type=event.type, attempt=attempt
                )
                raise
        return True


def is_stale(event: Event, current_version: int | None) -> bool:
    """Events are not ordered; a projection ignores events older than what it already applied."""
    return (
        event.aggregate_version is not None
        and current_version is not None
        and event.aggregate_version <= current_version
    )
