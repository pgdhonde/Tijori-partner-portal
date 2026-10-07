"""Consent request, decision and grant schemas (T-089–T-091, T-095, T-098; design §13.5)."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.modules.onboarding.schemas import Strict

Code = Annotated[str, StringConstraints(pattern=r"^[A-Za-z][A-Za-z0-9_.]{1,80}$")]
OpaqueRef = Annotated[str, StringConstraints(min_length=1, max_length=200, pattern=r"^[\x21-\x7e]+$")]
B64 = Annotated[str, StringConstraints(min_length=1, max_length=100_000, pattern=r"^[A-Za-z0-9_\-]+={0,2}$")]
ScopeLevel = Literal["FAMILY", "CATEGORY", "ASSET", "SECTION", "ATTRIBUTE", "DOCUMENT"]
PermType = Literal["VIEW", "DOWNLOAD", "COMMENT", "UPLOAD", "REQUEST", "EDIT"]
Duration = Literal["24H", "7D", "30D", "90D", "CUSTOM", "UNTIL_CASE_COMPLETION"]


class Out(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ScopeIn(Strict):
    scope_level: ScopeLevel
    category_code: Code | None = None
    asset_ref: OpaqueRef | None = None
    section_code: Code | None = None
    attribute_code: Code | None = None
    document_ref: OpaqueRef | None = None


class ConsentItemIn(ScopeIn):
    permission_types: Annotated[list[PermType], Field(min_length=1, max_length=6)]


class ConsentCreate(Strict):
    family_id: str
    items: Annotated[list[ConsentItemIn], Field(min_length=1, max_length=20)]
    purpose_code: Code
    purpose_detail: Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)] | None = None
    duration_type: Duration
    expires_at: datetime | None = None  # CUSTOM only
    start_at: datetime | None = None  # optional future start
    recipients: Annotated[list[str], Field(min_length=1, max_length=10)]


class ScopeOut(Out):
    scope_level: str
    category_code: str | None
    asset_ref: str | None
    section_code: str | None
    attribute_code: str | None
    document_ref: str | None


class ConsentItemOut(ScopeOut):
    id: str
    permission_types: list[str]
    decision: str


class ConsentOut(Out):
    id: str
    family_id: str
    status: str
    purpose_code: str
    purpose_detail: str | None
    duration_type: str
    requested_expires_at: datetime
    expires_at: datetime
    items: list[ConsentItemOut]
    recipients: list[str]
    warnings: list[str] = Field(default_factory=list)
    created_at: datetime
    decided_at: datetime | None


class ConsentList(Out):
    data: list[ConsentOut]


# ---------------------------------------------------------------- customer surface (T-090, T-091)


class RecipientKeyOut(Out):
    key_id: str
    suite: str
    enc_public_key: str
    sig_public_key: str
    fingerprint: str
    endorsement_type: str
    endorsed_by_key_id: str | None
    endorsement_sig: str | None
    created_at: datetime


class RecipientOut(Out):
    user_id: str
    full_name: str
    keys: list[RecipientKeyOut]


class OrgOut(Out):
    id: str
    display_name: str
    partner_type: str
    verified: bool


class CustomerConsentOut(Out):
    id: str
    family_ref: str  # the link ID this organisation knows the family by; bound into manifests and AAD
    status: str
    organisation: OrgOut
    purpose_code: str
    purpose_label: str
    purpose_detail: str | None
    duration_type: str
    requested_expires_at: datetime
    expires_at: datetime
    items: list[ConsentItemOut]
    recipients: list[RecipientOut]


class CustomerConsentList(Out):
    data: list[CustomerConsentOut]


class PrepareObject(Strict):
    object_kind: Literal["DOCUMENT", "FIELD_PROJECTION"]
    object_ref: OpaqueRef
    media_type: Literal[
        "application/pdf",
        "image/png",
        "image/jpeg",
        "image/heic",
        "text/plain",
        "text/csv",
        "application/json",
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ]
    ciphertext_length: Annotated[int, Field(gt=16, le=100 * 1024 * 1024)]
    inline: bool = False


class PrepareRequest(Strict):
    consent_request_id: str
    objects: Annotated[list[PrepareObject], Field(min_length=1, max_length=50)]


class PreparedShare(Out):
    share_id: str
    storage: Literal["S3", "INLINE"]
    upload_url: str | None
    upload_fields: dict[str, str] | None
    expires_in: int | None


class PrepareResponse(Out):
    schema_version: str  # bound into each share's AAD and manifest
    shares: list[PreparedShare]


class ApprovedSubset(Strict):
    attribute_codes: Annotated[list[Code], Field(max_length=100)] | None = None
    document_refs: Annotated[list[OpaqueRef], Field(max_length=100)] | None = None


class ItemDecision(Strict):
    item_id: str
    decision: Literal["APPROVED", "DENIED"]
    approved_subset: ApprovedSubset | None = None


class ContentMeta(Strict):
    nonce: B64
    tag: B64
    length: Annotated[int, Field(gt=0)]
    sha256: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]


class ShareIn(Strict):
    share_id: str
    item_ids: Annotated[list[str], Field(min_length=1, max_length=20)]
    manifest: dict[str, object]
    manifest_sig: B64
    content: ContentMeta
    inline_ciphertext: B64 | None = None


class WrappedKeyIn(Strict):
    share_id: str
    item_id: str
    recipient_key_id: str
    hpke_enc: B64
    wrapped_dek: B64
    hpke_info: B64


class DecisionRequest(Strict):
    decision: Literal["APPROVE", "DENY"]
    items: Annotated[list[ItemDecision], Field(max_length=20)] = Field(default_factory=list)
    approved_expires_at: datetime | None = None
    shares: Annotated[list[ShareIn], Field(max_length=50)] = Field(default_factory=list)
    wrapped_keys: Annotated[list[WrappedKeyIn], Field(max_length=1000)] = Field(default_factory=list)
    approval_sig: B64 | None = None
    issuer_customer_key_id: Annotated[str, StringConstraints(max_length=100)] | None = None


# ---------------------------------------------------------------- grants register (T-098)


class GrantOut(Out):
    id: str
    family_id: str
    recipient_user_id: str
    recipient_name: str | None
    scope: ScopeOut
    permission_type: str
    purpose_code: str
    status: str
    start_at: datetime
    expires_at: datetime
    seconds_remaining: int
    revoked_at: datetime | None
    revoked_reason: str | None


class GrantList(Out):
    data: list[GrantOut]


class CustomerGrantOut(GrantOut):
    organisation: OrgOut
    consent_request_id: str


class CustomerGrantList(Out):
    data: list[CustomerGrantOut]


class RevokeIn(Strict):
    reason: Literal["NO_LONGER_NEEDED", "WRONG_RECIPIENT", "CASE_COMPLETED", "OTHER"] = "NO_LONGER_NEEDED"


class RewrapOut(Out):
    id: str
    status: str
    share_id: str
    consent_item_id: str
    family_ref: str
    organisation_id: str
    recipient_user_id: str
    new_key: RecipientKeyOut
    endorsing_key_id: str | None
    chain: dict[str, object]
    created_at: datetime


class RewrapList(Out):
    data: list[RewrapOut]


class RewrapComplete(Strict):
    hpke_enc: B64
    wrapped_dek: B64
    hpke_info: B64
