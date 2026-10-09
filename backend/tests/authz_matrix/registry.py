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
    # ---------------------------------------------------------------- M2: onboarding (T-050-T-055)
    ("POST", "/api/v1/public/partner-applications"): Spec("public"),
    ("GET", "/api/v1/partner/onboarding"): Spec("capability", capability="org.read"),
    ("PATCH", "/api/v1/partner/onboarding/sections/{section}"): Spec("capability", capability="org.update"),
    ("POST", "/api/v1/partner/onboarding/submit"): Spec("capability", capability="org.update"),
    ("POST", "/api/v1/partner/onboarding/evidence/uploads"): Spec("capability", capability="org.update"),
    ("POST", "/api/v1/partner/onboarding/evidence/{file_id}/complete"): Spec(
        "capability", capability="org.update"
    ),
    ("GET", "/api/v1/partner/onboarding/evidence/{file_id}/download"): Spec(
        "capability", capability="org.update"
    ),
    ("GET", "/api/v1/partner/agreements"): Spec("capability", capability="org.read"),
    ("POST", "/api/v1/partner/agreements/{template_id}/accept"): Spec(
        "capability", capability="org.agreement.accept"
    ),
    # ---------------------------------------------------------------- M2: organisation (T-058, T-059)
    ("GET", "/api/v1/partner/organisation"): Spec("capability", capability="org.read"),
    ("PATCH", "/api/v1/partner/organisation"): Spec("capability", capability="org.update"),
    ("GET", "/api/v1/partner/organisation/bank-account"): Spec("capability", capability="payout.read"),
    ("PUT", "/api/v1/partner/organisation/bank-account"): Spec("capability", capability="org.bank.manage"),
    ("GET", "/api/v1/partner/organisation/branches"): Spec("capability", capability="org.read"),
    ("POST", "/api/v1/partner/organisation/branches"): Spec("capability", capability="branch.manage"),
    ("PATCH", "/api/v1/partner/organisation/branches/{branch_id}"): Spec(
        "capability", capability="branch.manage"
    ),
    ("GET", "/api/v1/partner/organisation/teams"): Spec("capability", capability="org.read"),
    ("POST", "/api/v1/partner/organisation/teams"): Spec("capability", capability="team.manage"),
    ("PATCH", "/api/v1/partner/organisation/teams/{team_id}"): Spec("capability", capability="team.manage"),
    ("GET", "/api/v1/partner/organisation/teams/{team_id}/members"): Spec(
        "capability", capability="org.read"
    ),
    ("POST", "/api/v1/partner/organisation/teams/{team_id}/members"): Spec(
        "capability", capability="team.manage"
    ),
    ("DELETE", "/api/v1/partner/organisation/teams/{team_id}/members/{user_id}"): Spec(
        "capability", capability="team.manage"
    ),
    # ---------------------------------------------------------------- M2: team (T-060)
    ("GET", "/api/v1/partner/team"): Spec("capability", capability="user.read"),
    ("POST", "/api/v1/partner/team/invitations"): Spec("capability", capability="user.invite"),
    ("PATCH", "/api/v1/partner/team/{user_id}"): Spec("capability", capability="user.update"),
    ("PUT", "/api/v1/partner/team/{user_id}/roles"): Spec("capability", capability="role.assign"),
    ("GET", "/api/v1/partner/roles"): Spec("capability", capability="user.read"),
    # ---------------------------------------------------------------- M2: device keys (T-065, T-067)
    ("POST", "/api/v1/partner/keys/challenge"): Spec("session"),
    ("GET", "/api/v1/partner/keys"): Spec("session"),
    ("POST", "/api/v1/partner/keys"): Spec("session"),
    ("POST", "/api/v1/partner/keys/{key_id}/revoke"): Spec("session"),
    ("POST", "/api/v1/partner/keys/pairings"): Spec("session"),
    ("GET", "/api/v1/partner/keys/pairings/lookup"): Spec("session"),
    ("POST", "/api/v1/partner/keys/pairings/{pairing_id}/endorse"): Spec("session"),
    ("GET", "/api/v1/partner/keys/pairings/{pairing_id}"): Spec("session"),
    ("GET", "/api/v1/partner/team/{user_id}/keys"): Spec("capability", capability="user.read"),
    ("POST", "/api/v1/partner/team/{user_id}/keys/{key_id}/attest"): Spec(
        "capability", capability="key.attest"
    ),
    # ---------------------------------------------------------------- M3: families (T-071-T-079)
    ("GET", "/api/v1/partner/families"): Spec("capability", capability="family.read"),
    ("GET", "/api/v1/partner/families/invitations"): Spec("capability", capability="family.invite"),
    ("POST", "/api/v1/partner/families/invitations"): Spec("capability", capability="family.invite"),
    ("POST", "/api/v1/partner/families/invitations/{link_id}/cancel"): Spec(
        "capability", capability="family.invite"
    ),
    ("GET", "/api/v1/partner/families/{link_id}"): Spec("capability", capability="family.read"),
    ("PUT", "/api/v1/partner/families/{link_id}/assignment"): Spec("capability", capability="family.assign"),
    ("GET", "/api/v1/partner/families/{link_id}/activity"): Spec("capability", capability="family.read"),
    ("GET", "/api/v1/partner/families/{link_id}/checklist"): Spec("capability", capability="checklist.read"),
    ("PATCH", "/api/v1/partner/families/{link_id}/checklist/items/{item_id}"): Spec(
        "capability", capability="checklist.manage"
    ),
    ("POST", "/api/v1/partner/families/{link_id}/checklist/items/{item_id}/remind"): Spec(
        "capability", capability="checklist.manage"
    ),
    ("POST", "/api/v1/partner/families/{link_id}/checklist/items/{item_id}/comments"): Spec(
        "capability", capability="checklist.manage"
    ),
    ("GET", "/api/v1/partner/readiness/{link_id}"): Spec("capability", capability="readiness.read"),
    ("GET", "/api/v1/partner/readiness/{link_id}/history"): Spec("capability", capability="readiness.read"),
    # ---------------------------------------------------------------- M4: consents, grants, shares (T-089-T-098)
    ("POST", "/api/v1/partner/permissions/request"): Spec("capability", capability="consent.request.create"),
    ("GET", "/api/v1/partner/permissions/requests"): Spec("capability", capability="consent.request.create"),
    ("GET", "/api/v1/partner/permissions/requests/{consent_id}"): Spec(
        "capability", capability="consent.request.create"
    ),
    ("POST", "/api/v1/partner/permissions/requests/{consent_id}/cancel"): Spec(
        "capability", capability="consent.request.create"
    ),
    ("GET", "/api/v1/partner/permissions"): Spec("capability", capability="grant.read"),
    ("GET", "/api/v1/partner/permissions/mine"): Spec("capability", capability="grant.use"),
    ("GET", "/api/v1/partner/permissions/{grant_id}"): Spec("capability", capability="grant.read"),
    ("POST", "/api/v1/partner/permissions/{grant_id}/relinquish"): Spec("capability", capability="grant.use"),
    ("GET", "/api/v1/partner/shares/{share_id}"): Spec("capability", capability="grant.use"),
    ("GET", "/api/v1/partner/shares/{share_id}/key"): Spec("capability", capability="grant.use"),
    ("POST", "/api/v1/partner/shares/{share_id}/events"): Spec(
        "capability", capability="grant.use", body={"event": "VIEWED"}
    ),
    ("GET", "/api/v1/partner/documents/shared"): Spec("capability", capability="grant.use"),
    # ---------------------------------------------------------------- M4: requests (T-086-T-088)
    ("POST", "/api/v1/partner/requests"): Spec("capability", capability="request.create"),
    ("GET", "/api/v1/partner/requests"): Spec("capability", capability="request.read"),
    ("POST", "/api/v1/partner/documents/requests"): Spec("capability", capability="request.create"),
    ("GET", "/api/v1/partner/documents/requests"): Spec("capability", capability="request.read"),
    ("GET", "/api/v1/partner/requests/{request_id}"): Spec("capability", capability="request.read"),
    ("PATCH", "/api/v1/partner/requests/{request_id}"): Spec("capability", capability="request.update"),
    ("POST", "/api/v1/partner/requests/{request_id}/send"): Spec("capability", capability="request.update"),
    ("POST", "/api/v1/partner/requests/{request_id}/cancel"): Spec("capability", capability="request.update"),
    ("POST", "/api/v1/partner/requests/{request_id}/review"): Spec("capability", capability="request.review"),
    ("POST", "/api/v1/partner/requests/{request_id}/comments"): Spec(
        "capability", capability="request.update", body={"body": "x"}
    ),
    ("GET", "/api/v1/partner/catalog"): Spec("capability", capability="request.read"),
    # ---------------------------------------------------------------- M4b: tasks, notifications, dashboard
    ("GET", "/api/v1/partner/tasks"): Spec("capability", capability="task.read"),
    ("POST", "/api/v1/partner/tasks"): Spec("capability", capability="task.manage"),
    ("GET", "/api/v1/partner/tasks/{task_id}"): Spec("capability", capability="task.read"),
    ("PATCH", "/api/v1/partner/tasks/{task_id}"): Spec("capability", capability="task.manage"),
    ("GET", "/api/v1/partner/notifications"): Spec("session"),
    ("POST", "/api/v1/partner/notifications/read"): Spec("session", body={"all": True}),
    ("GET", "/api/v1/partner/notifications/preferences"): Spec("session"),
    ("PUT", "/api/v1/partner/notifications/preferences"): Spec(
        "session", body={"data": [{"event_type": "TASK_DUE", "in_app": True, "email": False}]}
    ),
    ("GET", "/api/v1/partner/events/stream"): Spec("session"),
    ("GET", "/api/v1/partner/dashboard"): Spec("capability", capability="dashboard.read"),
    # ---------------------------------------------------------------- M6: offboarding, audit
    ("POST", "/api/v1/partner/team/{user_id}/offboard"): Spec(
        "capability", capability="user.offboard", body={"reassignments": {}}
    ),
    ("GET", "/api/v1/partner/audit"): Spec("capability", capability="audit.read"),
    ("POST", "/api/v1/partner/audit/exports"): Spec("capability", capability="audit.export", body={}),
    ("GET", "/api/v1/partner/audit/exports/{export_id}"): Spec("capability", capability="audit.export"),
    # ---------------------------------------------------------------- M5: referrals, commissions
    ("POST", "/api/v1/public/referrals/click"): Spec("public"),
    ("GET", "/api/v1/partner/referrals"): Spec("capability", capability="referral.read"),
    ("GET", "/api/v1/partner/referrals/links"): Spec("capability", capability="referral.read"),
    ("POST", "/api/v1/partner/referrals/links"): Spec(
        "capability", capability="referral.manage", body={"kind": "USER", "label": "Mine"}
    ),
    ("GET", "/api/v1/partner/referrals/links/{referral_link_id}/qr"): Spec(
        "capability", capability="referral.read"
    ),
    ("GET", "/api/v1/partner/commissions"): Spec("capability", capability="commission.read"),
    ("GET", "/api/v1/partner/commissions/summary"): Spec("capability", capability="commission.read"),
}
