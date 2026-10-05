"""Authenticated request context (T-036, design §6.2, §7.5).

Built per request from the verified access token *and* the live session row in PostgreSQL.
Nothing in it comes from client-supplied role, organisation or permission values
(REQ-AUTHZ-005); the org ID comes from the signed token and is re-checked against the session.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime

from app.audit.writer import RequestMeta
from app.core.config import Surface
from app.core.db import RlsContext


@dataclass(frozen=True)
class AuthContext:
    user_id: uuid.UUID
    org_id: uuid.UUID
    session_id: uuid.UUID
    device_id: uuid.UUID | None
    user_status: str
    org_status: str
    user_authz_version: int
    org_authz_version: int
    mfa_enrolment_only: bool
    step_up_at: datetime | None
    risk_score: int
    meta: RequestMeta = field(default_factory=RequestMeta)
    # A published agreement version requiring re-acceptance has not been accepted (T-054).
    agreement_required: bool = False

    @property
    def rls(self) -> RlsContext:
        return RlsContext(Surface.PARTNER, self.org_id)
