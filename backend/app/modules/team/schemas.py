"""Team and role schemas (T-060, design §13.3)."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field

from app.modules.onboarding.schemas import Phone, Strict, Text120

ScopeLiteral = Literal["ORG", "BRANCH", "TEAM", "ASSIGNED", "NONE"]


class RoleAssignmentIn(Strict):
    role_code: Annotated[str, Field(pattern=r"^[A-Z][A-Z_]{1,40}$")]
    scope_type: ScopeLiteral
    scope_id: str | None = None


class InvitationRequest(Strict):
    email: EmailStr
    full_name: Text120
    roles: Annotated[list[RoleAssignmentIn], Field(max_length=5, default_factory=list)]


class RolesPut(Strict):
    roles: Annotated[list[RoleAssignmentIn], Field(max_length=5)]


class UserPatch(Strict):
    full_name: Text120 | None = None
    phone: Phone | None = None
    primary_branch_id: str | None = None
    status: Literal["ACTIVE", "DISABLED"] | None = None


class RoleAssignmentOut(BaseModel):
    role_code: str
    role_name: str
    scope_type: str
    scope_id: str | None


class TeamMemberOut(BaseModel):
    id: str
    email: str
    full_name: str
    phone: str | None
    status: str
    roles: list[RoleAssignmentOut]
    mfa_enrolled: bool
    key_status: Literal["NONE", "PENDING_ATTESTATION", "ACTIVE"]
    teams: list[str]
    primary_branch_id: str | None
    created_at: datetime
    version: int


class TeamList(BaseModel):
    data: list[TeamMemberOut]


class RoleOut(BaseModel):
    code: str
    name: str
    default_scope_type: str
    capabilities: list[str]
    assignable: bool


class RoleList(BaseModel):
    data: list[RoleOut]


# ---------------------------------------------------------------- offboarding (T-125)


class FamilyMove(BaseModel):
    model_config = ConfigDict(extra="forbid")
    family_link_id: str
    to_user_id: str


class RequestMove(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: str
    to_user_id: str


class TaskMove(BaseModel):
    model_config = ConfigDict(extra="forbid")
    task_id: str
    to_user_id: str


class Reassignments(BaseModel):
    model_config = ConfigDict(extra="forbid")
    families: list[FamilyMove] = Field(default_factory=list, max_length=5000)
    requests: list[RequestMove] = Field(default_factory=list, max_length=5000)
    tasks: list[TaskMove] = Field(default_factory=list, max_length=5000)


class OffboardIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reassignments: Reassignments = Field(default_factory=Reassignments)
    reason: str | None = Field(default=None, pattern=r"^[A-Z][A-Z_]{2,40}$")


class Unresolved(BaseModel):
    type: str  # FAMILY | REQUEST | TASK
    id: str
    reason: str  # NOT_REASSIGNED | INVALID_RECEIVER


class FollowUp(BaseModel):
    """A family whose access was withdrawn: offer it a consent request to the replacement."""

    family_id: str
    replacement_user_id: str


class OffboardOut(BaseModel):
    offboarding_id: str | None
    status: str  # COMPLETED | BLOCKED
    unresolved: list[Unresolved]
    follow_up: list[FollowUp]
