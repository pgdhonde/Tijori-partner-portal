"""Notification engine (T-106; REQ-NOTIF-001–005, REQ-TASK-005, design §14.4).

* Domain events become notifications through per-event consumers; each names its recipients
  and the safe parameters of a fixed template (``templates.py``).
* Preferences are per user and event type, for in-app and email. Security templates ignore them
  (REQ-NOTIF-004). A notification switched off in-app is stored already read, so it never counts
  as unread but stays in the record.
* Email is queued as a delivery row and sent by the ``notifications.deliver`` job, retrying with
  exponential backoff and recording status and the last error (REQ-NOTIF-005).
* Every new notification, and every revocation, is also published to the user's Redis channel
  ``u:{user_id}`` for open SSE streams. Publishing is best effort: clients fall back to polling,
  and revocation is enforced by the server on every request regardless.
"""

from __future__ import annotations

import json
import uuid
from datetime import timedelta
from typing import Any

from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import telemetry
from app.core.clock import utcnow
from app.core.consumer import Consumer
from app.core.db import use_org, use_system
from app.core.events import Event
from app.core.ids import Prefix, encode_id, uuid7
from app.core.logging import get_logger
from app.modules.consents.models import ConsentRequest
from app.modules.families.models import FamilyLink, FamilySnapshot
from app.modules.grants.models import Grant
from app.modules.notifications.models import Delivery, Notification, Preference
from app.modules.notifications.templates import TEMPLATES
from app.modules.requests.models import InformationRequest
from app.modules.requests.service import request_no
from app.modules.tasks.models import Task, TaskStatus
from app.modules.team.models import PartnerUser, Role, RoleCapability, UserRole, UserStatus
from app.ports.email import EmailMessage, EmailSender

log = get_logger(__name__)

DUE_JOB = "notifications.tasks_due"
DELIVER_JOB = "notifications.deliver"
MAX_ATTEMPTS = 6
SESSION_REASONS_SILENT = frozenset({"LOGOUT", "REFRESH_ROTATED"})


def channel(user_id: uuid.UUID) -> str:
    return f"u:{user_id}"


class Publisher:
    """Redis Pub/Sub fan-out to SSE streams; never raises."""

    def __init__(self, redis: Redis | None) -> None:
        self.redis = redis

    async def publish(self, user_id: uuid.UUID, message: dict[str, Any]) -> None:
        if self.redis is None:
            return
        try:
            await self.redis.publish(channel(user_id), json.dumps(message))
        except (RedisError, OSError):
            log.warning("sse_publish_failed", kind=message.get("type"))


class NotificationService:
    def __init__(self, email: EmailSender, publisher: Publisher) -> None:
        self.email = email
        self.publisher = publisher

    # ------------------------------------------------------------ core

    async def preference(self, s: AsyncSession, user_id: uuid.UUID, event_type: str) -> tuple[bool, bool]:
        if TEMPLATES[event_type].security:
            return True, True
        row = (
            await s.execute(
                select(Preference).where(Preference.user_id == user_id, Preference.event_type == event_type)
            )
        ).scalar_one_or_none()
        return (row.in_app, row.email) if row else (True, True)

    async def notify(
        self, s: AsyncSession, org_id: uuid.UUID, user_id: uuid.UUID, event_type: str, params: dict[str, str]
    ) -> Notification | None:
        template = TEMPLATES[event_type]
        title, body, link = template.render(params)
        now = utcnow()
        if template.coalesce_s:
            recent = (
                await s.execute(
                    select(Notification.id).where(
                        Notification.user_id == user_id,
                        Notification.event_type == event_type,
                        Notification.deep_link == link,
                        Notification.created_at > now - timedelta(seconds=template.coalesce_s),
                    )
                )
            ).first()
            if recent:
                return None
        in_app, email = await self.preference(s, user_id, event_type)
        row = Notification(
            id=uuid7(),
            org_id=org_id,
            user_id=user_id,
            event_type=event_type,
            title=title,
            body_safe=body,
            deep_link=link,
            created_at=now,
            read_at=None if in_app else now,
        )
        s.add(row)
        if email:
            s.add(
                Delivery(
                    org_id=org_id,
                    notification_id=row.id,
                    user_id=user_id,
                    channel="EMAIL",
                    template=template.email_template,
                    params={**params, "link": link},
                    status="PENDING",
                    attempts=0,
                    next_attempt_at=now,
                    created_at=now,
                )
            )
        await s.flush()
        if in_app:
            await self.publisher.publish(
                user_id,
                {
                    "type": "notification",
                    "id": encode_id(Prefix.NOTIFICATION, row.id),
                    "event_type": event_type,
                    "title": title,
                    "deep_link": link,
                },
            )
        return row

    async def _family(
        self,
        s: AsyncSession,
        *,
        link_id: uuid.UUID | None = None,
        org_id: uuid.UUID | None = None,
        family_id: uuid.UUID | None = None,
    ) -> tuple[str, str] | None:
        """(link external ID, display name): the only family detail a notification carries."""
        if link_id is None:
            link_id = (
                await s.execute(
                    select(FamilyLink.id).where(
                        FamilyLink.org_id == org_id, FamilyLink.family_id == family_id
                    )
                )
            ).scalar_one_or_none()
        if link_id is None:
            return None
        name = (
            await s.execute(
                select(FamilySnapshot.display_name).where(FamilySnapshot.family_link_id == link_id)
            )
        ).scalar_one_or_none()
        return encode_id(Prefix.FAMILY_LINK, link_id), name or "A family"

    # ------------------------------------------------------------ event consumers (REQ-NOTIF-001)

    def consumers(self) -> list[Consumer]:  # noqa: PLR0915 - one handler per notification source
        async def on_assigned(event: Event, s: AsyncSession) -> None:
            user = event.data.get("user_id")
            if not user or event.org_id is None or user == event.data.get("assigned_by"):
                return
            fam = await self._family(s, link_id=uuid.UUID(str(event.data["link_id"])))
            if fam:
                await self.notify(
                    s,
                    event.org_id,
                    uuid.UUID(str(user)),
                    "FAMILY_ASSIGNED",
                    {"family_id": fam[0], "family_name": fam[1]},
                )

        async def on_consent(event: Event, s: AsyncSession) -> None:
            req = (
                await s.execute(
                    select(ConsentRequest).where(
                        ConsentRequest.id == uuid.UUID(str(event.data["consent_request_id"]))
                    )
                )
            ).scalar_one_or_none()
            if req is None:
                return
            fam = await self._family(s, link_id=req.family_link_id)
            if fam:
                kind = "CONSENT_DENIED" if event.type.endswith(".denied") else "CONSENT_APPROVED"
                await self.notify(
                    s, req.org_id, req.requested_by, kind, {"family_id": fam[0], "family_name": fam[1]}
                )

        async def on_responded(event: Event, s: AsyncSession) -> None:
            req = (
                await s.execute(
                    select(InformationRequest).where(
                        InformationRequest.id == uuid.UUID(str(event.data["request_id"]))
                    )
                )
            ).scalar_one_or_none()
            if req is None:
                return
            fam = await self._family(s, link_id=req.family_link_id)
            if fam is None:
                return
            kind = "REQUEST_COMPLETED" if event.data.get("to_status") == "SUBMITTED" else "DOCUMENT_RECEIVED"
            params = {
                "family_name": fam[1],
                "request_id": encode_id(Prefix.REQUEST, req.id),
                "request_no": request_no(req),
            }
            for user in {req.created_by, req.assigned_to} - {None}:
                await self.notify(s, req.org_id, user, kind, params)  # type: ignore[arg-type]

        async def on_grant(event: Event, s: AsyncSession) -> None:
            if event.org_id is None:
                return
            user = uuid.UUID(str(event.data["recipient_user_id"]))
            grant = (
                await s.execute(select(Grant).where(Grant.id == uuid.UUID(str(event.data["grant_id"]))))
            ).scalar_one_or_none()
            if grant is None:
                return
            if event.type == "partner.grant.revoked":
                # Live purge for open screens (REQ-REV-003), whatever the reason.
                await self.publisher.publish(
                    user,
                    {
                        "type": "access.revoked",
                        "share_ids": [
                            encode_id(Prefix.SHARE, uuid.UUID(x)) for x in event.data.get("share_ids", [])
                        ],
                        "permission_ids": [encode_id(Prefix.GRANT, grant.id)],
                    },
                )
                if event.data.get("reason") == "RELINQUISHED":
                    return  # the user did it themselves
            fam = await self._family(s, org_id=grant.org_id, family_id=grant.family_id)
            if fam is None:
                return
            if event.type == "partner.grant.revoked":
                await self.notify(s, event.org_id, user, "ACCESS_REVOKED", {"family_name": fam[1]})
            else:
                await self.notify(
                    s,
                    event.org_id,
                    user,
                    "ACCESS_EXPIRING",
                    {"family_name": fam[1], "window_hours": str(event.data.get("window_hours", 24))},
                )

        async def on_key(event: Event, s: AsyncSession) -> None:
            if event.org_id is not None:
                await self.notify(s, event.org_id, uuid.UUID(str(event.data["user_id"])), "NEW_DEVICE", {})

        async def on_session(event: Event, s: AsyncSession) -> None:
            if event.org_id is None:
                return
            user = uuid.UUID(str(event.data["user_id"]))
            await self.publisher.publish(
                user,
                {
                    "type": "session.revoked",
                    "session_id": encode_id(Prefix.SESSION, uuid.UUID(str(event.data["session_id"]))),
                },
            )
            if event.data.get("reason") not in SESSION_REASONS_SILENT:
                await self.notify(s, event.org_id, user, "SESSION_REVOKED", {})

        async def on_commission(event: Event, s: AsyncSession) -> None:
            if event.org_id is None:
                return
            for user in await capability_holders(s, event.org_id, "commission.read"):
                await self.notify(s, event.org_id, user, "COMMISSION_APPROVED", {})

        async def on_job(event: Event, s: AsyncSession) -> None:
            job = event.data.get("job")
            if job == DUE_JOB:
                await self.tasks_due(s)
            elif job == DELIVER_JOB:
                await self.deliver(s)

        return [
            Consumer("notifications.assigned", "partner.link.assigned", on_assigned),
            Consumer(
                "notifications.consent",
                "partner.consent.*",
                self._only(on_consent, "approved", "partially_approved", "denied"),
            ),
            Consumer("notifications.responded", "partner.request.responded", on_responded),
            Consumer("notifications.grant", "partner.grant.*", self._only(on_grant, "expiring", "revoked")),
            Consumer("notifications.key", "partner.key.registered", on_key),
            Consumer("notifications.session", "partner.session.revoked", on_session),
            Consumer("notifications.commission", "partner.commission.approved", on_commission),
            Consumer("notifications.jobs", "system.job.due", on_job),
        ]

    @staticmethod
    def _only(handler: Any, *suffixes: str) -> Any:
        async def handle(event: Event, s: AsyncSession) -> None:
            if event.type.rsplit(".", 1)[-1] in suffixes:
                await handler(event, s)

        return handle

    # ------------------------------------------------------------ jobs

    async def tasks_due(self, s: AsyncSession) -> int:
        """24 h ahead and on overdue, once each (REQ-TASK-005)."""
        await use_system(s)
        now = utcnow()
        rows = (
            await s.execute(
                select(Task.id, Task.org_id).where(
                    Task.status.in_(TaskStatus.ACTIVE),
                    Task.due_at <= now + timedelta(hours=24),
                    (Task.due_notified_at.is_(None))
                    | ((Task.due_at <= now) & Task.overdue_notified_at.is_(None)),
                )
            )
        ).all()
        sent = 0
        for task_id, org_id in rows:
            await use_org(s, org_id)
            task = (await s.execute(select(Task).where(Task.id == task_id).with_for_update())).scalar_one()
            if task.status not in TaskStatus.ACTIVE or task.owner_type != "PARTNER_USER":
                continue
            params = {"task_id": encode_id(Prefix.TASK, task.id)}
            if task.due_at <= now and task.overdue_notified_at is None:
                task.overdue_notified_at = now
                task.due_notified_at = task.due_notified_at or now
                await self.notify(s, org_id, task.owner_ref, "TASK_OVERDUE", params)
                sent += 1
            elif task.due_notified_at is None:
                task.due_notified_at = now
                await self.notify(s, org_id, task.owner_ref, "TASK_DUE", params)
                sent += 1
        return sent

    async def deliver(self, s: AsyncSession, *, limit: int = 100) -> dict[str, int]:
        """Send due email deliveries; exponential backoff, FAILED after MAX_ATTEMPTS."""
        await use_system(s)
        now = utcnow()
        due = (
            await s.execute(
                select(Delivery.id, Delivery.org_id)
                .where(Delivery.status == "PENDING", Delivery.next_attempt_at <= now)
                .order_by(Delivery.next_attempt_at)
                .limit(limit)
            )
        ).all()
        counts = {"sent": 0, "retried": 0, "failed": 0}
        for delivery_id, org_id in due:
            await use_org(s, org_id)
            d = (
                await s.execute(select(Delivery).where(Delivery.id == delivery_id).with_for_update())
            ).scalar_one()
            if d.status != "PENDING":
                continue
            user = (
                await s.execute(select(PartnerUser).where(PartnerUser.id == d.user_id))
            ).scalar_one_or_none()
            d.attempts += 1
            if user is None or user.status != UserStatus.ACTIVE:
                d.status, d.last_error = "FAILED", "RECIPIENT_INACTIVE"
                counts["failed"] += 1
                continue
            try:
                await self.email.send(
                    EmailMessage(user.email, d.template, {k: str(v) for k, v in d.params.items()})
                )
            except Exception as exc:
                d.last_error = type(exc).__name__[:200]
                if d.attempts >= MAX_ATTEMPTS:
                    d.status = "FAILED"
                    telemetry.instruments.notification_failures.add(1, {"channel": "email"})
                    counts["failed"] += 1
                else:
                    d.next_attempt_at = now + timedelta(minutes=2**d.attempts)
                    counts["retried"] += 1
                continue
            d.status, d.sent_at, d.next_attempt_at = "SENT", now, None
            counts["sent"] += 1
        return counts


async def capability_holders(s: AsyncSession, org_id: uuid.UUID, capability: str) -> list[uuid.UUID]:
    """Active users of the organisation whose current roles include ``capability``."""
    return list(
        (
            await s.execute(
                select(PartnerUser.id)
                .join(UserRole, UserRole.user_id == PartnerUser.id)
                .join(Role, Role.id == UserRole.role_id)
                .join(RoleCapability, RoleCapability.role_id == Role.id)
                .where(
                    PartnerUser.org_id == org_id,
                    PartnerUser.status == UserStatus.ACTIVE,
                    UserRole.revoked_at.is_(None),
                    RoleCapability.capability_code == capability,
                )
                .distinct()
                .order_by(PartnerUser.id)
            )
        ).scalars()
    )
