"""Family, readiness, checklist and activity schemas (T-071–T-079, design §13.4).

Every response model is an explicit allow-list (``extra="forbid"``): a field that is not declared
here cannot reach a partner, and a test asserts that no vault-like field name is ever declared
(REQ-FAM-005).
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, StringConstraints

from app.modules.onboarding.schemas import Phone, Strict, Text120

PURPOSES = Literal["ONBOARDING_SUPPORT", "READINESS_REVIEW", "SUCCESSION_PLANNING", "GENERAL_ADVISORY"]


class Out(BaseModel):
    model_config = ConfigDict(extra="forbid")


# ---------------------------------------------------------------- invitations (partner)


class InvitationCreate(Strict):
    display_name: Text120
    email: EmailStr | None = None
    phone: Phone | None = None
    message: Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)] | None = None
    purpose_code: PURPOSES = "ONBOARDING_SUPPORT"


class InvitationOut(Out):
    id: str
    display_name: str | None
    contact: str | None  # masked
    status: str
    created_at: datetime
    expires_at: datetime | None


class InvitationList(Out):
    data: list[InvitationOut]


# ---------------------------------------------------------------- list and summary


class AdvisorRef(Out):
    id: str
    name: str


class NextAction(Out):
    code: str
    due_at: datetime | None


class FamilyRow(Out):
    id: str
    display_name: str
    primary_contact: str | None
    plan: str | None
    city: str | None
    assigned_advisor: AdvisorRef | None
    readiness_score: int | None
    onboarding_status: str | None
    open_tasks: int
    missing_information_count: int
    last_interaction_at: datetime
    next_action: NextAction | None
    permission_status: str
    link_status: str
    redacted: list[str]


class PageInfo(Out):
    next_cursor: str | None
    has_more: bool


class FamilyList(Out):
    data: list[FamilyRow]
    page: PageInfo


class LinkInfo(Out):
    origin: str
    since: datetime | None
    summary_scope: dict[str, bool]
    branch_id: str | None
    team_id: str | None


class FamilySummary(Out):
    """The safe summary (REQ-FAM-004). No vault values, document names or asset identifiers."""

    id: str
    display_name: str
    primary_contact: str | None
    members_count: int | None
    readiness_score: int | None
    categories_completed: list[str] | None
    onboarding_status: str | None
    open_requests: int
    active_permissions: int
    assigned_advisor: AdvisorRef | None
    link: LinkInfo
    redacted: list[str]


class AssignmentPut(Strict):
    branch_id: str | None = None
    team_id: str | None = None
    advisor_id: str | None = None


# ---------------------------------------------------------------- readiness


class MissingItemOut(Out):
    item_code: str
    label: str
    kind: Literal["FIELD", "DOCUMENT"]


class CategoryOut(Out):
    code: str
    label: str
    score: int
    missing: list[MissingItemOut]


class ReadinessOut(Out):
    family_id: str
    status: Literal["AVAILABLE", "NOT_SHARED", "NOT_YET_COMPUTED"]
    computed_at: datetime | None = None
    overall: int | None = None
    dimensions: dict[str, int | None] | None = None
    categories: list[CategoryOut] = Field(default_factory=list)


class ReadinessPoint(Out):
    computed_at: datetime
    overall: int


class ReadinessHistoryOut(Out):
    family_id: str
    status: Literal["AVAILABLE", "NOT_SHARED"]
    points: list[ReadinessPoint]


# ---------------------------------------------------------------- checklist


class CommentOut(Out):
    id: str
    author_id: str
    body: str
    created_at: datetime


class ChecklistItemOut(Out):
    id: str
    item_code: str
    label: str
    source: Literal["SYSTEM_SIGNAL", "PARTNER_REVIEW"]
    status: Literal["PENDING", "DONE", "REVIEWED"]
    due_at: datetime | None
    assigned_to: str | None
    completed_at: datetime | None
    reviewed_at: datetime | None
    can_remind_after: datetime | None
    comments: list[CommentOut]


class ChecklistOut(Out):
    family_id: str
    template_version: int | None
    onboarding_status: str | None
    items: list[ChecklistItemOut]


class ChecklistItemPatch(Strict):
    assigned_to: str | None = None
    status: Literal["PENDING", "DONE", "REVIEWED"] | None = None


class CommentCreate(Strict):
    body: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]


# ---------------------------------------------------------------- activity


class ActivityItem(Out):
    id: str
    occurred_at: datetime
    event_type: str
    label: str
    actor_type: str
    actor_name: str | None


class ActivityList(Out):
    data: list[ActivityItem]
    page: PageInfo


# ---------------------------------------------------------------- customer surface


class OrganisationPublic(Out):
    id: str
    display_name: str
    partner_type: str
    verified: bool


class CustomerLinkOut(Out):
    id: str
    status: str
    origin: str
    organisation: OrganisationPublic
    message: str | None
    purpose_code: str | None
    summary_scope: dict[str, bool] | None
    created_at: datetime
    expires_at: datetime | None


class CustomerLinkList(Out):
    data: list[CustomerLinkOut]


class AcceptLink(Strict):
    summary_scope: dict[str, bool]


class ClaimLink(Strict):
    token: Annotated[str, StringConstraints(min_length=10, max_length=200)]
