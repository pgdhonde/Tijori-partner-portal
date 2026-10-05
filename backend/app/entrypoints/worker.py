"""Event worker process: python -m app.entrypoints.worker (runs as partner_worker).

Consumers are registered here as modules add them (notifications T-106, projections T-072...).
"""

from __future__ import annotations

import asyncio

from app.bootstrap import build_worker_consumers
from app.core.broker import AmqpBroker
from app.core.config import get_settings
from app.core.consumer import Consumer, ConsumerRuntime
from app.core.db import Database
from app.core.logging import configure_logging
from app.core.maintenance import MAINTENANCE

CONSUMERS: tuple[Consumer, ...] = (MAINTENANCE,)


async def main() -> None:
    settings = get_settings()
    configure_logging(json=settings.is_deployed)
    if settings.database_url is None or settings.amqp_url is None:
        raise SystemExit("TJ_DATABASE_URL (partner_worker) and TJ_AMQP_URL are required")
    db = Database(settings.database_url.get_secret_value())
    broker = AmqpBroker(settings.amqp_url.get_secret_value())
    await broker.connect()
    runtime = ConsumerRuntime(db, broker)
    for consumer in (*CONSUMERS, *build_worker_consumers(settings, db)):
        await runtime.register(consumer)
    try:
        await asyncio.Event().wait()
    finally:
        await broker.close()
        await db.dispose()


if __name__ == "__main__":
    asyncio.run(main())
