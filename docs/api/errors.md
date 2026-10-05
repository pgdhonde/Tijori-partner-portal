# API error codes

Generated from `backend/app/core/errors.py` by `python -m app.tools.gen_error_docs`. Do not edit.

Every error response is `application/problem+json` (RFC 9457) with a `code` from this table.

| HTTP | Code | Title |
|---|---|---|
| 400 | `INVALID_CURSOR` | The pagination cursor is invalid. |
| 400 | `INVALID_ID_FORMAT` | The identifier is malformed. |
| 401 | `AUTH_REQUIRED` | Authentication is required. |
| 401 | `AUTH_INVALID_CREDENTIALS` | The email or password is incorrect. |
| 401 | `AUTH_MFA_REQUIRED` | Multi-factor authentication is required. |
| 401 | `AUTH_MFA_INVALID` | The verification code is incorrect. |
| 401 | `AUTH_CHALLENGE_EXPIRED` | The sign-in attempt has expired. Please sign in again. |
| 401 | `AUTH_SESSION_EXPIRED` | Your session has expired. Please sign in again. |
| 401 | `AUTH_SESSION_REVOKED` | Your session has ended. Please sign in again. |
| 401 | `AUTH_STEP_UP_REQUIRED` | Please confirm it is you to continue. |
| 401 | `AUTH_TOKEN_INVALID` | The link is invalid or has expired. |
| 403 | `AUTH_ACCOUNT_LOCKED` | This account is temporarily locked. |
| 403 | `AUTH_EMAIL_UNVERIFIED` | Please verify your email address. |
| 403 | `AUTH_MFA_ENROLMENT_REQUIRED` | Please set up multi-factor authentication to continue. |
| 403 | `AUTH_CSRF_FAILED` | The request could not be verified. |
| 403 | `AUTHZ_FORBIDDEN` | You do not have permission to perform this action. |
| 403 | `ORG_NOT_ACTIVE` | Your organisation does not have access to this feature. |
| 403 | `AGREEMENT_ACCEPTANCE_REQUIRED` | Your organisation must accept the latest agreement. |
| 403 | `PERMISSION_EXPIRED` | This permission has expired. |
| 403 | `PERMISSION_REVOKED` | This permission has been revoked. |
| 403 | `PERMISSION_NOT_STARTED` | This permission is not active yet. |
| 403 | `KEY_NOT_AUTHORISED` | This device key is not authorised for this request. |
| 403 | `KEY_REVOKED` | This device key has been revoked. |
| 403 | `KEY_PENDING_ATTESTATION` | This device key is awaiting approval. |
| 403 | `TIER_LIMIT_REACHED` | Your partner tier limit has been reached. |
| 403 | `CERTIFICATION_REQUIRED` | A training certification is required. |
| 404 | `RESOURCE_NOT_FOUND` | The requested resource was not found. |
| 405 | `METHOD_NOT_ALLOWED` | Method not allowed. |
| 409 | `CONFLICT_STATE` | This action is not allowed in the current state. |
| 409 | `CONFLICT_VERSION` | This record was changed by someone else. Reload and try again. |
| 409 | `DUPLICATE_RESOURCE` | This resource already exists. |
| 413 | `PAYLOAD_TOO_LARGE` | Request body is too large. |
| 422 | `VALIDATION_FAILED` | Request validation failed. |
| 422 | `IDEMPOTENCY_KEY_REUSED` | This Idempotency-Key was used with a different request. |
| 422 | `PURPOSE_NOT_ALLOWED` | This purpose is not allowed for your organisation. |
| 422 | `DURATION_EXCEEDS_PURPOSE_MAX` | The duration exceeds the maximum for this purpose. |
| 422 | `OPEN_REQUEST_LIMIT_REACHED` | Too many open requests for this family. |
| 428 | `PRECONDITION_REQUIRED` | A required precondition header is missing. |
| 429 | `RATE_LIMITED` | Too many requests. Please try again later. |
| 500 | `INTERNAL_ERROR` | An unexpected error occurred. |
| 503 | `SERVICE_UNAVAILABLE` | The service is temporarily unavailable. |
