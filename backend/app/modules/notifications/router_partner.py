"""Notifications, preferences and the live event stream (T-106, T-107; design §13.3, §14.4).

``GET /partner/events/stream`` is a Server-Sent Events stream read with ``fetch`` (so the bearer
token travels in a header, never a URL). It carries only the caller's own channel, sends a
heartbeat every 25 s, re-checks the session every 60 s and closes when it ends. Without Redis
it answers 503 and clients poll ``/partner/notifications`` instead.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from redis.exceptions import RedisError
from sqlalchemy import func, select, update

from app.authz.context import AuthContext
from app.authz.guards import services_of, session
from app.core.clock import utcnow
from app.core.errors import DomainError, ErrorCode
from app.core.ids import Prefix, decode_id, encode_id
from app.core.logging import get_logger
from app.modules.notifications.models import Notification, Preference
from app.modules.notifications.service import channel
from app.modules.notifications.templates import CONFIGURABLE, TEMPLATES
from app.modules.onboarding.schemas import Strict

log = get_logger(__name__)
router = APIRouter(prefix="/partner", tags=["notifications"])

HEARTBEAT_S = 25.0
REVALIDATE_S = 60.0
MAX_LIFETIME_S = 900.0  # streams end and the client reconnects (proxies, token refresh)


class Out(BaseModel):
    model_config = ConfigDict(extra="forbid")


class NotificationOut(Out):
    id: str
    event_type: str
    title: str
    body: str
    deep_link: str
    read: bool
    created_at: datetime


class NotificationList(Out):
    data: list[NotificationOut]
    unread: int


class MarkRead(Strict):
    ids: Annotated[list[str], Field(max_length=200)] = Field(default_factory=list)
    all: bool = False


class PreferenceOut(Out):
    event_type: str
    in_app: bool
    email: bool
    locked: bool


class PreferenceList(Out):
    data: list[PreferenceOut]


class PreferenceIn(Strict):
    event_type: Annotated[str, Field(pattern=r"^[A-Z][A-Z_]{2,40}$")]
    in_app: bool
    email: bool


class PreferenceUpdate(Strict):
    data: Annotated[list[PreferenceIn], Field(min_length=1, max_length=40)]


@router.get("/notifications")
async def list_notifications(
    request: Request,
    *,
    unread_only: bool = False,
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    ctx: AuthContext = session(),
) -> NotificationList:
    svc: Any = services_of(request)
    async with svc.db.transaction(ctx.rls) as s:
        q = (
            select(Notification)
            .where(Notification.user_id == ctx.user_id)
            .order_by(Notification.created_at.desc())
            .limit(limit)
        )
        if unread_only:
            q = q.where(Notification.read_at.is_(None))
        rows = list((await s.execute(q)).scalars())
        unread = (
            await s.execute(
                select(func.count())
                .select_from(Notification)
                .where(Notification.user_id == ctx.user_id, Notification.read_at.is_(None))
            )
        ).scalar_one()
    return NotificationList(
        data=[
            NotificationOut(
                id=encode_id(Prefix.NOTIFICATION, n.id),
                event_type=n.event_type,
                title=n.title,
                body=n.body_safe,
                deep_link=n.deep_link,
                read=n.read_at is not None,
                created_at=n.created_at,
            )
            for n in rows
        ],
        unread=unread,
    )


@router.post("/notifications/read", status_code=204)
async def mark_read(body: MarkRead, request: Request, ctx: AuthContext = session()) -> None:
    svc: Any = services_of(request)
    q = update(Notification).where(Notification.user_id == ctx.user_id, Notification.read_at.is_(None))
    if not body.all:
        ids = [i for i in (decode_id(Prefix.NOTIFICATION, x) for x in body.ids) if i]
        if not ids:
            return
        q = q.where(Notification.id.in_(ids))
    async with svc.db.transaction(ctx.rls) as s:
        await s.execute(q.values(read_at=utcnow()))


@router.get("/notifications/preferences")
async def get_preferences(request: Request, ctx: AuthContext = session()) -> PreferenceList:
    svc: Any = services_of(request)
    async with svc.db.transaction(ctx.rls) as s:
        stored = {
            p.event_type: p
            for p in (await s.execute(select(Preference).where(Preference.user_id == ctx.user_id))).scalars()
        }
    out = []
    for event_type in CONFIGURABLE:
        locked = TEMPLATES[event_type].security
        p = stored.get(event_type)
        out.append(
            PreferenceOut(
                event_type=event_type,
                in_app=True if locked or p is None else p.in_app,
                email=True if locked or p is None else p.email,
                locked=locked,
            )
        )
    return PreferenceList(data=out)


@router.put("/notifications/preferences")
async def set_preferences(
    body: PreferenceUpdate, request: Request, ctx: AuthContext = session()
) -> PreferenceList:
    svc: Any = services_of(request)
    for p in body.data:
        if p.event_type not in TEMPLATES:
            raise DomainError(ErrorCode.VALIDATION_FAILED)
        if TEMPLATES[p.event_type].security and not (p.in_app and p.email):
            raise DomainError(ErrorCode.VALIDATION_FAILED)  # REQ-NOTIF-004: cannot be turned off
    async with svc.db.transaction(ctx.rls) as s:
        for p in body.data:
            row = (
                await s.execute(
                    select(Preference).where(
                        Preference.user_id == ctx.user_id, Preference.event_type == p.event_type
                    )
                )
            ).scalar_one_or_none()
            if row is None:
                s.add(
                    Preference(
                        org_id=ctx.org_id,
                        user_id=ctx.user_id,
                        event_type=p.event_type,
                        in_app=p.in_app,
                        email=p.email,
                        updated_at=utcnow(),
                    )
                )
            else:
                row.in_app, row.email, row.updated_at = p.in_app, p.email, utcnow()
    return await get_preferences(request, ctx)


# ================================================================ SSE (T-107)


def _frame(event: str, data: dict[str, Any]) -> bytes:
    return f"event: {event}\ndata: {json.dumps(data, separators=(',', ':'))}\n\n".encode()


async def stream_events(
    svc: Any, ctx: AuthContext, *, heartbeat_s: float, revalidate_s: float, max_s: float = MAX_LIFETIME_S
) -> AsyncIterator[bytes]:
    pubsub = svc.redis.pubsub()
    loop = asyncio.get_running_loop()
    next_beat = loop.time() + heartbeat_s
    next_check = loop.time() + revalidate_s
    end = loop.time() + max_s
    try:
        await pubsub.subscribe(channel(ctx.user_id))
        yield b"retry: 5000\n\n"
        while True:
            now = loop.time()
            if now >= end:
                return
            if now >= next_check:
                next_check = now + revalidate_s
                if not await svc.identity.session_alive(ctx):
                    yield _frame("session.revoked", {"type": "session.revoked"})
                    return
            if now >= next_beat:
                next_beat = now + heartbeat_s
                yield b": ping\n\n"
            message = await pubsub.get_message(
                ignore_subscribe_messages=True,
                timeout=min(0.4, max(0.05, min(next_beat, next_check) - loop.time())),
            )
            if message is None:
                continue
            data = json.loads(message["data"])
            yield _frame(str(data.get("type", "notification")), data)
            if data.get("type") == "session.revoked":
                return
    except (RedisError, OSError):
        log.warning("sse_stream_redis_lost")
    finally:
        try:
            await pubsub.unsubscribe()
            await pubsub.aclose()
        except (RedisError, OSError):
            pass


@router.get("/events/stream")
async def event_stream(request: Request, ctx: AuthContext = session()) -> StreamingResponse:
    svc: Any = services_of(request)
    if svc.redis is None:
        raise DomainError(ErrorCode.SERVICE_UNAVAILABLE)  # the client falls back to polling
    try:
        await svc.redis.ping()  # an unreachable Redis is a 503 now, not a broken stream later
    except (RedisError, OSError):
        raise DomainError(ErrorCode.SERVICE_UNAVAILABLE) from None
    return StreamingResponse(
        stream_events(
            svc,
            ctx,
            heartbeat_s=svc.extras.get("sse_heartbeat_s", HEARTBEAT_S),
            revalidate_s=svc.extras.get("sse_revalidate_s", REVALIDATE_S),
            max_s=svc.extras.get("sse_max_s", MAX_LIFETIME_S),
        ),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )
