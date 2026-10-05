"""Identity API schemas (design §13.4). Inputs reject unknown fields and are length-limited."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field


class StrictInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


MfaMethod = Literal["TOTP", "RECOVERY_CODE"]


class LoginRequest(StrictInput):
    email: EmailStr = Field(max_length=254)
    password: str = Field(min_length=1, max_length=128)


class LoginResponse(BaseModel):
    mfa_required: bool
    challenge_id: str | None = None
    methods: list[str] = []
    expires_in: int | None = None
    # Present only when the user has no MFA factor yet: an enrolment-only session.
    access_token: str | None = None
    token_type: Literal["Bearer"] | None = None
    session_id: str | None = None
    mfa_enrolment_required: bool = False


class MfaVerifyRequest(StrictInput):
    challenge_id: str = Field(min_length=10, max_length=200)
    method: MfaMethod
    code: str = Field(min_length=6, max_length=16)


class TokenResponse(BaseModel):
    access_token: str
    token_type: Literal["Bearer"] = "Bearer"  # noqa: S105 - OAuth token type, not a secret
    expires_in: int
    session_id: str
    mfa_enrolment_required: bool = False


class StepUpRequest(StrictInput):
    method: MfaMethod
    code: str = Field(min_length=6, max_length=16)


class StepUpResponse(BaseModel):
    step_up_valid_until: datetime


class TotpEnrolResponse(BaseModel):
    factor_id: str
    secret: str
    otpauth_uri: str


class TotpConfirmRequest(StrictInput):
    factor_id: str = Field(min_length=10, max_length=40)
    code: str = Field(min_length=6, max_length=8)


class TotpConfirmResponse(BaseModel):
    recovery_codes: list[str]


class SessionOut(BaseModel):
    id: str
    device_label: str | None
    ip_prefix: str | None
    created_at: datetime
    last_seen_at: datetime
    current: bool


class SessionList(BaseModel):
    data: list[SessionOut]


class ForgotPasswordRequest(StrictInput):
    email: EmailStr = Field(max_length=254)


class ResetPasswordRequest(StrictInput):
    token: str = Field(min_length=10, max_length=200)
    password: str = Field(min_length=1, max_length=128)


class AcceptInvitationRequest(StrictInput):
    token: str = Field(min_length=10, max_length=200)
    full_name: str | None = Field(default=None, min_length=1, max_length=120)
    password: str = Field(min_length=1, max_length=128)


class RoleOut(BaseModel):
    code: str
    scope_type: str


class OrganisationOut(BaseModel):
    id: str
    display_name: str
    status: str


class MeSessionOut(BaseModel):
    id: str
    idle_timeout_s: int
    mfa_enrolment_required: bool
    step_up_valid_until: datetime | None
    # The signed-in device; device keys are registered against it (T-065).
    device_id: str | None = None


class MeResponse(BaseModel):
    id: str
    full_name: str
    email: str
    organisation: OrganisationOut
    roles: list[RoleOut]
    # For UI rendering only; the server re-evaluates every request (PRIN-06).
    capabilities: list[str]
    session: MeSessionOut
