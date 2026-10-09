"""Task schemas (T-105, design §13.3)."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.modules.onboarding.schemas import Strict

Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Description = Annotated[str, StringConstraints(strip_whitespace=True, max_length=4000)]
Priority = Literal["LOW", "NORMAL", "HIGH", "URGENT"]
Status = Literal["OPEN", "IN_PROGRESS", "WAITING", "COMPLETED", "CANCELLED"]
OwnerKind = Literal["CUSTOMER", "FAMILY_MEMBER", "PARTNER_USER", "TIJORI_COORDINATOR", "EXTERNAL_PARTY"]


class Out(BaseModel):
    model_config = ConfigDict(extra="forbid")


class OwnerIn(Strict):
    type: OwnerKind
    id: Annotated[str, StringConstraints(min_length=4, max_length=80)]


class TaskCreate(Strict):
    title: Title
    description: Description | None = None
    owner: OwnerIn
    family_id: str | None = None
    request_id: str | None = None
    asset_ref: Annotated[str, StringConstraints(min_length=1, max_length=200)] | None = None
    due_at: datetime
    priority: Priority = "NORMAL"


class TaskPatch(Strict):
    title: Title | None = None
    description: Description | None = None
    owner: OwnerIn | None = None
    due_at: datetime | None = None
    priority: Priority | None = None
    status: Status | None = None


class OwnerOut(Out):
    type: str
    id: str
    name: str | None


class FamilyRef(Out):
    id: str
    display_name: str | None


class HistoryEntry(Out):
    at: datetime
    actor_id: str | None
    changes: dict[str, list[object]]


class TaskOut(Out):
    id: str
    title: str
    description: str | None
    owner: OwnerOut
    family: FamilyRef | None
    request_id: str | None
    asset_ref: str | None
    due_at: datetime
    priority: str
    status: str
    overdue: bool
    created_by: str
    created_at: datetime
    completed_at: datetime | None
    version: int
    history: list[HistoryEntry] = Field(default_factory=list)


class TaskList(Out):
    data: list[TaskOut]
