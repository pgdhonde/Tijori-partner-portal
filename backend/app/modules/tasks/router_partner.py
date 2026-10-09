"""Partner tasks API (T-105; design §13.3). Versioned updates need ``If-Match``."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Header, Query, Request, Response
from fastapi.responses import JSONResponse
from sqlalchemy import select

from app.authz.capabilities import Capability
from app.authz.guards import authorize, request_meta, services_of
from app.authz.pdp import Principal
from app.core.etag import etag, require_if_match
from app.core.ids import Prefix, decode_id
from app.modules.tasks import schemas as sc
from app.modules.tasks.models import Task, TaskStatus
from app.modules.tasks.service import task_out, visible_tasks

router = APIRouter(prefix="/partner", tags=["tasks"])


@router.get("/tasks")
async def list_tasks(
    request: Request,
    *,
    mine: bool = False,
    status: Annotated[
        str | None, Query(pattern=r"^(OPEN|IN_PROGRESS|WAITING|COMPLETED|CANCELLED|ACTIVE)$")
    ] = None,
    family_id: str | None = None,
    due_before: datetime | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
    principal: Principal = authorize(Capability.TASK_READ),
) -> sc.TaskList:
    svc: Any = services_of(request)
    async with svc.db.transaction(principal.ctx.rls) as s:
        q = select(Task).where(visible_tasks(principal)).order_by(Task.due_at).limit(limit)
        if mine:
            q = q.where(Task.owner_ref == principal.ctx.user_id)
        if status == "ACTIVE":
            q = q.where(Task.status.in_(TaskStatus.ACTIVE))
        elif status:
            q = q.where(Task.status == status)
        if family_id:
            lid = decode_id(Prefix.FAMILY_LINK, family_id)
            if lid is None:
                return sc.TaskList(data=[])
            q = q.where(Task.family_link_id == lid)
        if due_before:
            q = q.where(Task.due_at < due_before)
        return sc.TaskList(data=await task_out(s, list((await s.execute(q)).scalars())))


@router.post("/tasks", status_code=201)
async def create_task(
    body: sc.TaskCreate, request: Request, principal: Principal = authorize(Capability.TASK_MANAGE)
) -> Any:
    svc: Any = services_of(request)
    async with svc.db.transaction(principal.ctx.rls) as s:
        task = await svc.tasks.create(s, principal, body, request_meta(request))
        await s.refresh(task)
        [out] = await task_out(s, [task], history=True)
    return JSONResponse(out.model_dump(mode="json"), status_code=201, headers={"ETag": etag(out.version)})


@router.get("/tasks/{task_id}")
async def get_task(
    task_id: str, request: Request, response: Response, principal: Principal = authorize(Capability.TASK_READ)
) -> sc.TaskOut:
    svc: Any = services_of(request)
    async with svc.db.transaction(principal.ctx.rls) as s:
        task = await svc.tasks.get(s, principal, task_id)
        response.headers["ETag"] = etag(task.version)
        [out] = await task_out(s, [task], history=True)
        return out


@router.patch("/tasks/{task_id}")
async def update_task(  # noqa: PLR0917 - FastAPI parameters
    task_id: str,
    body: sc.TaskPatch,
    request: Request,
    response: Response,
    if_match: str | None = Header(default=None, alias="If-Match"),
    principal: Principal = authorize(Capability.TASK_MANAGE),
) -> sc.TaskOut:
    svc: Any = services_of(request)
    async with svc.db.transaction(principal.ctx.rls) as s:
        task = await svc.tasks.get(s, principal, task_id, lock=True)
        require_if_match(if_match, task.version)
        task = await svc.tasks.update(s, principal, task, body, request_meta(request))
        await s.refresh(task)
        response.headers["ETag"] = etag(task.version)
        [out] = await task_out(s, [task], history=True)
        return out
