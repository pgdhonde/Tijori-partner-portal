"""Built-in role identifiers (T-031). Stable UUIDv5s, so they are identical in every environment."""

from __future__ import annotations

import uuid

ROLE_NAMESPACE = uuid.UUID("6b1f0c1e-7a52-4d0b-9a8e-2f6c1d0e7a11")


class BuiltinRole:
    PARTNER_OWNER = "PARTNER_OWNER"
    PARTNER_ADMIN = "PARTNER_ADMIN"
    RELATIONSHIP_MANAGER = "RELATIONSHIP_MANAGER"
    ADVISOR = "ADVISOR"
    CASE_MANAGER = "CASE_MANAGER"
    DOCUMENT_EXECUTIVE = "DOCUMENT_EXECUTIVE"
    REFERRAL_EXECUTIVE = "REFERRAL_EXECUTIVE"
    FINANCE_USER = "FINANCE_USER"
    VIEWER = "VIEWER"
    AUDITOR = "AUDITOR"


def builtin_role_id(code: str) -> uuid.UUID:
    return uuid.uuid5(ROLE_NAMESPACE, f"builtin:{code}")
