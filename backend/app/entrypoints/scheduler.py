"""Scheduler process: python -m app.entrypoints.scheduler (runs as partner_worker)."""

from __future__ import annotations

import asyncio

from app.core.config import get_settings
from app.core.db import Database
from app.core.jobs import JOBS, Scheduler
from app.core.logging import configure_logging
from app.core.relay import SCHEDULER_LOCK_KEY, leader


async def main() -> None:
    settings = get_settings()
    configure_logging(json=settings.is_deployed)
    if settings.database_url is None:
        raise SystemExit("TJ_DATABASE_URL (partner_worker) is required")
    db = Database(settings.database_url.get_secret_value(), pool_size=2)
    try:
        async with leader(db, SCHEDULER_LOCK_KEY) as lease:
            await Scheduler(db, JOBS).run(lease)
    finally:
        await db.dispose()


if __name__ == "__main__":
    asyncio.run(main())
