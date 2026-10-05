"""Error-code registry and domain errors (T-008, design §13.2).

Every error the API returns uses a code from ``ErrorCode``. ``docs/api/errors.md`` is generated
from this enum (``python -m app.tools.gen_error_docs``), so the docs cannot drift.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class ErrorCode(Enum):
    def __init__(self, status: int, title: str) -> None:
        self.status = status
        self.title = title

    # 400
    INVALID_CURSOR = (400, "The pagination cursor is invalid.")
    INVALID_ID_FORMAT = (400, "The identifier is malformed.")
    # 401
    AUTH_REQUIRED = (401, "Authentication is required.")
    AUTH_INVALID_CREDENTIALS = (401, "The email or password is incorrect.")
    AUTH_MFA_REQUIRED = (401, "Multi-factor authentication is required.")
    AUTH_MFA_INVALID = (401, "The verification code is incorrect.")
    AUTH_CHALLENGE_EXPIRED = (401, "The sign-in attempt has expired. Please sign in again.")
    AUTH_SESSION_EXPIRED = (401, "Your session has expired. Please sign in again.")
    AUTH_SESSION_REVOKED = (401, "Your session has ended. Please sign in again.")
    AUTH_STEP_UP_REQUIRED = (401, "Please confirm it is you to continue.")
    AUTH_TOKEN_INVALID = (401, "The link is invalid or has expired.")
    # 403
    AUTH_ACCOUNT_LOCKED = (403, "This account is temporarily locked.")
    AUTH_EMAIL_UNVERIFIED = (403, "Please verify your email address.")
    AUTH_MFA_ENROLMENT_REQUIRED = (403, "Please set up multi-factor authentication to continue.")
    AUTH_CSRF_FAILED = (403, "The request could not be verified.")
    AUTHZ_FORBIDDEN = (403, "You do not have permission to perform this action.")
    ORG_NOT_ACTIVE = (403, "Your organisation does not have access to this feature.")
    AGREEMENT_ACCEPTANCE_REQUIRED = (403, "Your organisation must accept the latest agreement.")
    PERMISSION_EXPIRED = (403, "This permission has expired.")
    PERMISSION_REVOKED = (403, "This permission has been revoked.")
    PERMISSION_NOT_STARTED = (403, "This permission is not active yet.")
    KEY_NOT_AUTHORISED = (403, "This device key is not authorised for this request.")
    KEY_REVOKED = (403, "This device key has been revoked.")
    KEY_PENDING_ATTESTATION = (403, "This device key is awaiting approval.")
    TIER_LIMIT_REACHED = (403, "Your partner tier limit has been reached.")
    CERTIFICATION_REQUIRED = (403, "A training certification is required.")
    # 404 / 405
    RESOURCE_NOT_FOUND = (404, "The requested resource was not found.")
    METHOD_NOT_ALLOWED = (405, "Method not allowed.")
    # 409
    CONFLICT_STATE = (409, "This action is not allowed in the current state.")
    CONFLICT_VERSION = (409, "This record was changed by someone else. Reload and try again.")
    DUPLICATE_RESOURCE = (409, "This resource already exists.")
    # 413
    PAYLOAD_TOO_LARGE = (413, "Request body is too large.")
    # 422
    VALIDATION_FAILED = (422, "Request validation failed.")
    IDEMPOTENCY_KEY_REUSED = (422, "This Idempotency-Key was used with a different request.")
    PURPOSE_NOT_ALLOWED = (422, "This purpose is not allowed for your organisation.")
    DURATION_EXCEEDS_PURPOSE_MAX = (422, "The duration exceeds the maximum for this purpose.")
    OPEN_REQUEST_LIMIT_REACHED = (422, "Too many open requests for this family.")
    # 428 / 429
    PRECONDITION_REQUIRED = (428, "A required precondition header is missing.")
    RATE_LIMITED = (429, "Too many requests. Please try again later.")
    # 500 / 503
    INTERNAL_ERROR = (500, "An unexpected error occurred.")
    SERVICE_UNAVAILABLE = (503, "The service is temporarily unavailable.")


@dataclass(frozen=True)
class FieldError:
    field: str
    code: str
    message: str


@dataclass
class DomainError(Exception):
    """Raise anywhere in request handling; rendered as problem+json by the app factory."""

    code: ErrorCode
    errors: list[FieldError] = field(default_factory=list)
    headers: dict[str, str] = field(default_factory=dict)

    def __str__(self) -> str:
        return self.code.name


def not_found() -> DomainError:
    return DomainError(ErrorCode.RESOURCE_NOT_FOUND)


def forbidden() -> DomainError:
    return DomainError(ErrorCode.AUTHZ_FORBIDDEN)


def unavailable() -> DomainError:
    return DomainError(ErrorCode.SERVICE_UNAVAILABLE)
