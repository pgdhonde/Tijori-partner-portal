"""Outbox relay process: python -m app.entrypoints.relay (runs as partner_worker)."""

from __future__ import annotations

import asyncio

from app.core.broker import AmqpBroker
from app.core.config import get_settings
from app.core.db import Database
from app.core.logging import configure_logging
from app.core.relay import RELAY_LOCK_KEY, OutboxRelay, leader


async def main() -> None:
    settings = get_settings()
    configure_logging(json=settings.is_deployed)
    if settings.database_url is None or settings.amqp_url is None:
        raise SystemExit("TJ_DATABASE_URL (partner_worker) and TJ_AMQP_URL are required")
    db = Database(settings.database_url.get_secret_value(), pool_size=2)
    broker = AmqpBroker(settings.amqp_url.get_secret_value())
    await broker.connect()
    try:
        async with leader(db, RELAY_LOCK_KEY) as lease:
            await OutboxRelay(db, broker).run(lease)
    finally:
        await broker.close()
        await db.dispose()


if __name__ == "__main__":
    asyncio.run(main())
