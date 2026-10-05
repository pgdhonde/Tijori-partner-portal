"""System maintenance consumer: executes scheduler jobs that belong to the platform itself."""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.consumer import Consumer
from app.core.events import Event
from app.core.logging import get_logger

log = get_logger(__name__)


async def _handle(event: Event, session: AsyncSession) -> None:
    if event.data.get("job") == "partitions.ensure":
        created = (await session.execute(text("SELECT tj_maintain_partitions()"))).scalar_one()
        log.info("partitions_ensured", created=created)


MAINTENANCE = Consumer("system.maintenance", "system.job.due", _handle)
