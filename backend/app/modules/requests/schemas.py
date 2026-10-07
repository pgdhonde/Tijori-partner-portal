"""Information and document request schemas (T-086–T-088, T-097; design §13.3, §13.5).

Free text is length-limited and stored as plain text; clients render it escaped (REQ-IREQ-009).
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import Field, StringConstraints

from app.modules.consents.schemas import Code, Duration, OpaqueRef, Out, PermType
from app.modules.onboarding.schemas import Strict

Text500 = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
Text4000 = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]
Comment = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
Priority = Literal["LOW", "NORMAL", "HIGH", "URGENT"]
Format = Literal["PDF", "PNG", "JPEG", "HEIC", "DOCX", "XLSX", "CSV", "TXT"]


class FieldItemIn(Strict):
    kind: Literal["FIELD"]
    field_code: Code


class DocumentItemIn(Strict):
    kind: Literal["DOCUMENT"]
    document_type_code: Code
    period_from: date | None = None
    period_to: date | None = None
    accepted_formats: Annotated[list[Format], Field(min_length=1, max_length=8)] = Field(
        default_factory=lambda: list[Format](["PDF"])
    )
    notes: Annotated[str, StringConstraints(strip_whitespace=True, max_length=1000)] | None = None


class ConsentOptions(Strict):
    """The consent request created when the request is sent (REQ-IREQ-003)."""

    permission_types: Annotated[list[PermType], Field(min_length=1, max_length=4)] = Field(
        default_factory=lambda: list[PermType](["VIEW"])
    )
    duration_type: Duration = "30D"
    expires_at: datetime | None = None
    recipients: Annotated[list[str], Field(min_length=1, max_length=10)]


class RequestCreate(Strict):
    family_id: str
    kind: Literal["INFORMATION", "DOCUMENT", "MIXED"] | None = None  # derived from items when omitted
    category_code: Code
    asset_ref: OpaqueRef | None = None
    items: Annotated[
        list[Annotated[FieldItemIn | DocumentItemIn, Field(discriminator="kind")]],
        Field(min_length=1, max_length=20),
    ]
    purpose_code: Code
    purpose_detail: Text500 | None = None
    due_at: datetime
    priority: Priority = "NORMAL"
    message: Text4000 | None = None
    linked_case_id: str | None = None
    assigned_to: str | None = None
    consent: ConsentOptions


class RequestPatch(Strict):
    due_at: datetime | None = None
    priority: Priority | None = None
    message: Text4000 | None = None
    status: Literal["CLOSED"] | None = None


class ItemReview(Strict):
    item_id: str
    decision: Literal["ACCEPTED", "NEEDS_CLARIFICATION", "WAIVED"]
    comment: Comment | None = None


class ReviewIn(Strict):
    items: Annotated[list[ItemReview], Field(min_length=1, max_length=20)]


class CommentIn(Strict):
    body: Comment
    item_id: str | None = None


class DocumentDetails(Out):
    document_type_code: str
    period_from: date | None
    period_to: date | None
    accepted_formats: list[str]
    notes: str | None


class ResponseOut(Out):
    share_id: str
    responded_at: datetime


class ItemOut(Out):
    id: str
    position: int
    kind: str
    field_code: str | None
    section_code: str | None
    label: str
    status: str
    document: DocumentDetails | None
    responses: list[ResponseOut]


class CommentOut(Out):
    id: str
    item_id: str | None
    author_type: str
    author_name: str | None
    body: str
    created_at: datetime


class RequestOut(Out):
    id: str
    request_no: str
    family_id: str
    kind: str
    category_code: str
    asset_ref: str | None
    purpose_code: str
    purpose_detail: str | None
    due_at: datetime
    priority: str
    message: str | None
    status: str
    consent_request_id: str | None
    created_by: str
    assigned_to: str | None
    created_at: datetime
    sent_at: datetime | None
    viewed_at: datetime | None
    closed_at: datetime | None
    version: int
    items: list[ItemOut]
    comments: list[CommentOut] = Field(default_factory=list)


class RequestSummary(Out):
    id: str
    request_no: str
    family_id: str
    kind: str
    category_code: str
    status: str
    priority: str
    due_at: datetime
    items_total: int
    items_done: int
    created_at: datetime


class RequestList(Out):
    data: list[RequestSummary]


# ---------------------------------------------------------------- customer surface (T-097)


class RespondItem(Strict):
    item_id: str
    share_id: str


class RespondIn(Strict):
    items: Annotated[list[RespondItem], Field(min_length=1, max_length=40)]


class CustomerRequestOut(Out):
    id: str
    request_no: str
    organisation_name: str
    kind: str
    category_code: str
    purpose_code: str
    purpose_detail: str | None
    due_at: datetime
    priority: str
    message: str | None
    status: str
    consent_request_id: str | None
    items: list[ItemOut]
    comments: list[CommentOut]


class CustomerRequestList(Out):
    data: list[CustomerRequestOut]


# ---------------------------------------------------------------- catalog for composers


class CatalogEntry(Out):
    code: str
    label: str
    category_code: str


class CategoryOut(Out):
    code: str
    label: str


class PurposeOut(Out):
    code: str
    label: str
    description: str
    max_duration_days: int


class Catalog(Out):
    schema_version: str
    categories: list[CategoryOut]
    fields: list[CatalogEntry]
    document_types: list[CatalogEntry]
    purposes: list[PurposeOut]
    durations: list[str]
