"""Partner tasks (T-105; REQ-TASK-001/002/004, design §15.7).

* P1 owners are partner users of the same organisation; other owner types are refused with 422
  until P2 delivers them to the customer client.
* A task is visible to its owner and its creator, and to anyone who may see its family under
  ``task.read``. Everything else is a 404.
* Every change writes one history row listing each changed field's old and new value.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit.writer import ActorType, AuditEntry, AuditWriter, RequestMeta, Result
from app.authz.capabilities import Capability
from app.authz.pdp import Principal
from app.authz.visibility import get_visible_link, scoped_link_ids
from app.core import events
from app.core.clock import utcnow
from app.core.errors import DomainError, ErrorCode, FieldError
from app.core.ids import Prefix, decode_id, encode_id
from app.modules.families.models import FamilySnapshot
from app.modules.requests.models import InformationRequest
from app.modules.tasks import schemas as sc
from app.modules.tasks.models import OwnerType, Task, TaskHistory, TaskStatus
from app.modules.team.models import PartnerUser, UserStatus

S = TaskStatus
TRANSITIONS: dict[str, frozenset[str]] = {
    S.OPEN: frozenset({S.IN_PROGRESS, S.COMPLETED, S.CANCELLED}),
    S.IN_PROGRESS: frozenset({S.WAITING, S.COMPLETED, S.CANCELLED}),
    S.WAITING: frozenset({S.IN_PROGRESS, S.CANCELLED}),
    S.COMPLETED: frozenset({S.OPEN}),  # reopen, within REOPEN_WINDOW
    S.CANCELLED: frozenset(),
}
REOPEN_WINDOW = timedelta(days=7)


def _bad(field: str, message: str, code: str = "invalid") -> DomainError:
    return DomainError(ErrorCode.VALIDATION_FAILED, [FieldError(field, code, message)])


def visible_tasks(principal: Principal) -> Any:
    """Owner, creator, or a family the caller may see for tasks."""
    me = principal.ctx.user_id
    return or_(
        Task.owner_ref == me,
        Task.created_by == me,
        Task.family_link_id.in_(scoped_link_ids(principal, Capability.TASK_READ)),
    )


class TaskService:
    def __init__(self, audit: AuditWriter) -> None:
        self.audit = audit

    async def _owner(self, s: AsyncSession, owner: sc.OwnerIn, field: str = "owner") -> uuid.UUID:
        if owner.type not in OwnerType.P1:
            raise _bad(
                f"{field}.type",
                "Tasks for families and other parties arrive in a later phase.",
                "unavailable",
            )
        uid = decode_id(Prefix.USER, owner.id)
        user = (
            (await s.execute(select(PartnerUser).where(PartnerUser.id == uid))).scalar_one_or_none()
            if uid
            else None
        )
        if user is None or user.status != UserStatus.ACTIVE:
            raise _bad(f"{field}.id", "Choose an active member of your organisation.", "unknown")
        return user.id

    async def _links(
        self, s: AsyncSession, principal: Principal, family_id: str | None, request_id: str | None
    ) -> tuple[uuid.UUID | None, uuid.UUID | None]:
        link_id = None
        if family_id:
            link = await get_visible_link(
                s, principal, decode_id(Prefix.FAMILY_LINK, family_id), Capability.TASK_MANAGE
            )
            link_id = link.id
        req_id = None
        if request_id:
            req_id = decode_id(Prefix.REQUEST, request_id)
            req = (
                (
                    await s.execute(select(InformationRequest).where(InformationRequest.id == req_id))
                ).scalar_one_or_none()
                if req_id
                else None
            )
            if req is None or (link_id is not None and req.family_link_id != link_id):
                raise _bad("request_id", "Choose a request for this family.", "unknown")
            link_id = link_id or req.family_link_id
        return link_id, req_id

    async def create(
        self, s: AsyncSession, principal: Principal, body: sc.TaskCreate, meta: RequestMeta
    ) -> Task:
        owner = await self._owner(s, body.owner)
        if body.due_at <= utcnow():
            raise _bad("due_at", "Choose a due date in the future.")
        link_id, req_id = await self._links(s, principal, body.family_id, body.request_id)
        task = Task(
            org_id=principal.ctx.org_id,
            family_link_id=link_id,
            title=body.title,
            description=body.description,
            owner_type=body.owner.type,
            owner_ref=owner,
            asset_ref=body.asset_ref,
            request_id=req_id,
            due_at=body.due_at,
            priority=body.priority,
            status=S.OPEN,
            created_by=principal.ctx.user_id,
        )
        s.add(task)
        await s.flush()
        await self._history(s, task, principal.ctx.user_id, {"status": [None, S.OPEN]})
        await self._audit(s, principal, task, "task.created", meta)
        await self._emit(s, task, "partner.task.created")
        return task

    async def get(self, s: AsyncSession, principal: Principal, task_id: str, *, lock: bool = False) -> Task:
        tid = decode_id(Prefix.TASK, task_id)
        q = select(Task).where(Task.id == tid, visible_tasks(principal))
        task = (await s.execute(q.with_for_update() if lock else q)).scalar_one_or_none() if tid else None
        if task is None:
            raise DomainError(ErrorCode.RESOURCE_NOT_FOUND)
        return task

    async def update(
        self, s: AsyncSession, principal: Principal, task: Task, body: sc.TaskPatch, meta: RequestMeta
    ) -> Task:
        me = principal.ctx.user_id
        changes: dict[str, list[Any]] = {}

        def change(field: str, new: Any) -> None:
            old = getattr(task, field)
            if new != old:
                changes[field] = [_plain(old), _plain(new)]
                setattr(task, field, new)

        if task.status == S.CANCELLED:
            raise DomainError(ErrorCode.CONFLICT_STATE)
        if body.status is not None and body.status != task.status:
            if body.status not in TRANSITIONS[task.status]:
                raise DomainError(ErrorCode.CONFLICT_STATE)
            if task.status == S.COMPLETED:  # reopen
                if me not in (task.owner_ref, task.created_by):
                    raise DomainError(ErrorCode.AUTHZ_FORBIDDEN)
                if task.completed_at and utcnow() - task.completed_at > REOPEN_WINDOW:
                    raise DomainError(ErrorCode.CONFLICT_STATE)
            change("status", body.status)
            change("completed_at", utcnow() if body.status == S.COMPLETED else None)
        for field in ("title", "description", "priority", "due_at"):
            value = getattr(body, field)
            if value is not None:
                change(field, value)
        if body.owner is not None:
            change("owner_ref", await self._owner(s, body.owner))
        if not changes:
            return task
        task.updated_at = utcnow()
        await s.flush()
        await self._history(s, task, me, changes)
        await self._audit(s, principal, task, "task.updated", meta, fields=sorted(changes))
        await self._emit(s, task, "partner.task.updated")
        return task

    @staticmethod
    async def _emit(s: AsyncSession, task: Task, event_type: str) -> None:
        await events.emit(
            s,
            event_type,
            aggregate_type="task",
            aggregate_id=task.id,
            org_id=task.org_id,
            data={
                "task_id": str(task.id),
                "family_link_id": str(task.family_link_id) if task.family_link_id else None,
                "status": task.status,
            },
        )

    async def _history(
        self, s: AsyncSession, task: Task, actor: uuid.UUID | None, changes: dict[str, Any]
    ) -> None:
        s.add(TaskHistory(org_id=task.org_id, task_id=task.id, actor_id=actor, at=utcnow(), changes=changes))
        await s.flush()

    async def _audit(
        self, s: AsyncSession, principal: Principal, task: Task, event: str, meta: RequestMeta, **details: Any
    ) -> None:
        await self.audit.record(
            s,
            AuditEntry(
                event,
                event.split(".", 1)[1],
                Result.ALLOWED,
                ActorType.PARTNER_USER,
                actor_id=principal.ctx.user_id,
                org_id=task.org_id,
                object_type="task",
                object_id=task.id,
                details=details,
            ),
            meta,
        )


def _plain(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, uuid.UUID):
        return str(value)
    return value


async def task_out(s: AsyncSession, tasks: list[Task], *, history: bool = False) -> list[sc.TaskOut]:
    if not tasks:
        return []
    owners = {t.owner_ref for t in tasks}
    names = dict(
        (await s.execute(select(PartnerUser.id, PartnerUser.full_name).where(PartnerUser.id.in_(owners))))
        .tuples()
        .all()
    )
    links = {t.family_link_id for t in tasks if t.family_link_id}
    families = (
        dict(
            (
                await s.execute(
                    select(FamilySnapshot.family_link_id, FamilySnapshot.display_name).where(
                        FamilySnapshot.family_link_id.in_(links)
                    )
                )
            )
            .tuples()
            .all()
        )
        if links
        else {}
    )
    hist: dict[uuid.UUID, list[sc.HistoryEntry]] = {}
    if history:
        for h in (
            await s.execute(
                select(TaskHistory)
                .where(TaskHistory.task_id.in_([t.id for t in tasks]))
                .order_by(TaskHistory.at)
            )
        ).scalars():
            hist.setdefault(h.task_id, []).append(
                sc.HistoryEntry(
                    at=h.at,
                    actor_id=encode_id(Prefix.USER, h.actor_id) if h.actor_id else None,
                    changes=h.changes,
                )
            )
    now = utcnow()
    return [
        sc.TaskOut(
            id=encode_id(Prefix.TASK, t.id),
            title=t.title,
            description=t.description,
            owner=sc.OwnerOut(
                type=t.owner_type, id=encode_id(Prefix.USER, t.owner_ref), name=names.get(t.owner_ref)
            ),
            family=sc.FamilyRef(
                id=encode_id(Prefix.FAMILY_LINK, t.family_link_id),
                display_name=families.get(t.family_link_id),
            )
            if t.family_link_id
            else None,
            request_id=encode_id(Prefix.REQUEST, t.request_id) if t.request_id else None,
            asset_ref=t.asset_ref,
            due_at=t.due_at,
            priority=t.priority,
            status=t.status,
            overdue=t.status in S.ACTIVE and t.due_at < now,
            created_by=encode_id(Prefix.USER, t.created_by),
            created_at=t.created_at,
            completed_at=t.completed_at,
            version=t.version,
            history=hist.get(t.id, []),
        )
        for t in tasks
    ]
