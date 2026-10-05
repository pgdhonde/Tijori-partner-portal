"""Authorisation matrix registry (T-049, REQ-TEST-002).

Every guarded route on the partner surface must appear here, or ``test_registry_is_complete``
fails. Add an entry in the same PR as the route.

kind:
* ``public``      no auth (login, reset...). Listed so nothing is unguarded by accident.
* ``session``     any live session; runs the session cases.
* ``capability``  runs the full 10-case matrix (REQ-TEST-002).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class Spec:
    kind: str  # public | session | capability
    allow_enrolment: bool = False
    body: dict[str, Any] | None = None
    path_param: str | None = None  # session routes: an own-resource path param filled per test
    capability: str | None = None


MATRIX: dict[tuple[str, str], Spec] = {
    ("POST", "/api/v1/partner/auth/login"): Spec("public"),
    ("POST", "/api/v1/partner/auth/mfa/verify"): Spec("public"),
    ("POST", "/api/v1/partner/auth/refresh"): Spec("public"),
    ("POST", "/api/v1/partner/auth/logout"): Spec("public"),
    ("POST", "/api/v1/partner/auth/password/forgot"): Spec("public"),
    ("POST", "/api/v1/partner/auth/password/reset"): Spec("public"),
    ("POST", "/api/v1/partner/auth/invitations/accept"): Spec("public"),
    ("POST", "/api/v1/partner/auth/step-up"): Spec("session", body={"method": "TOTP", "code": "000000"}),
    ("POST", "/api/v1/partner/auth/mfa/totp/enroll"): Spec("session", allow_enrolment=True),
    ("POST", "/api/v1/partner/auth/mfa/totp/confirm"): Spec(
        "session",
        allow_enrolment=True,
        body={"factor_id": "mfa_0000000000000000000000000Z", "code": "000000"},
    ),
    ("GET", "/api/v1/partner/auth/sessions"): Spec("session"),
    ("DELETE", "/api/v1/partner/auth/sessions/{session_id}"): Spec("session", path_param="session_id"),
    ("GET", "/api/v1/partner/me"): Spec("session", allow_enrolment=True),
}
