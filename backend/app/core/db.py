"""Database access (T-007, REQ-SCAL-002).

* Async SQLAlchemy over asyncpg, normally through PgBouncer in transaction mode, so prepared
  statement caching is disabled.
* Every unit of work is one transaction. RLS context is set *inside* the transaction with
  ``set_config(..., is_local => true)``, so it can never leak to another client on a pooled
  connection (design §7.7).
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.core.config import Surface

POOL_ACQUIRE_TIMEOUT_SECONDS = 2.0


@dataclass(frozen=True)
class RlsContext:
    """Row-level security context for one transaction. ``org_id=None`` matches no tenant rows."""

    surface: Surface
    org_id: uuid.UUID | None = None
    family_id: uuid.UUID | None = None


class Database:
    def __init__(
        self, url: str, *, pool_size: int = 5, max_overflow: int = 5, use_null_pool: bool = False
    ) -> None:
        connect_args = {
            "statement_cache_size": 0,  # PgBouncer transaction pooling (design §23.3)
            "server_settings": {"application_name": "tijori-partner"},
        }
        if use_null_pool:
            self.engine: AsyncEngine = create_async_engine(url, poolclass=NullPool, connect_args=connect_args)
        else:
            self.engine = create_async_engine(
                url,
                pool_size=pool_size,
                max_overflow=max_overflow,
                pool_timeout=POOL_ACQUIRE_TIMEOUT_SECONDS,
                pool_pre_ping=True,
                connect_args=connect_args,
            )
        self._sessions = async_sessionmaker(self.engine, expire_on_commit=False, autoflush=False)

    @asynccontextmanager
    async def transaction(self, context: RlsContext) -> AsyncIterator[AsyncSession]:
        """One transaction with the RLS context applied. Commits on success, rolls back on error."""
        async with self._sessions() as session, session.begin():
            await set_rls_context(session, context)
            yield session

    async def ping(self) -> None:
        async with self.engine.connect() as conn:
            await conn.execute(text("SELECT 1"))

    async def dispose(self) -> None:
        await self.engine.dispose()


async def set_rls_context(session: AsyncSession, context: RlsContext) -> None:
    await session.execute(
        text(
            "SELECT set_config('app.surface', :surface, true),"
            " set_config('app.org_id', :org_id, true),"
            " set_config('app.family_id', :family_id, true)"
        ),
        {
            "surface": context.surface.value,
            "org_id": str(context.org_id) if context.org_id else "",
            "family_id": str(context.family_id) if context.family_id else "",
        },
    )


SYSTEM_SURFACE = "system"


async def use_system(session: AsyncSession) -> None:
    """Worker-only system context (design §7.7): cross-organisation *reads* of the few tables
    with a ``worker_system_read`` policy, to fan a core event out to every linked organisation.
    No organisation is set, so tenant writes and audit inserts are refused until ``use_org``."""
    await session.execute(
        text("SELECT set_config('app.surface', :s, true), set_config('app.org_id', '', true)"),
        {"s": SYSTEM_SURFACE},
    )


async def use_org(session: AsyncSession, org_id: uuid.UUID) -> None:
    """Switch the transaction to one organisation's tenant context (and leave system context)."""
    await session.execute(
        text("SELECT set_config('app.surface', 'partner', true), set_config('app.org_id', :o, true)"),
        {"o": str(org_id)},
    )


async def set_org(session: AsyncSession, org_id: uuid.UUID) -> None:
    """Set the organisation without changing the surface, e.g. a customer acting on one org's link
    (the audit and outbox rows of that action belong to the organisation)."""
    await session.execute(text("SELECT set_config('app.org_id', :o, true)"), {"o": str(org_id)})
