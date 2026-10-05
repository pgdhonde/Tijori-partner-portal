"""KYC verification port (T-015, T-052, REQ-ONB-003).

Adapters call an external provider (PAN, GSTIN, MCA, penny-drop) through the egress proxy. The
port takes the value to verify and returns only a decision and the provider's reference: we keep
the minimum (design §15.2), never the provider's full response.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol


class KycOutcome(StrEnum):
    VERIFIED = "VERIFIED"
    REJECTED = "REJECTED"
    MANUAL_REVIEW = "MANUAL_REVIEW"  # provider cannot decide; a Tijori reviewer must


@dataclass(frozen=True)
class KycResult:
    outcome: KycOutcome
    provider: str
    reference: str | None = None


class KycUnavailable(Exception):  # noqa: N818 - mirrors ScanUnavailable
    """Provider timeout or outage. The verification stays PENDING and the event is retried."""


class KycProvider(Protocol):
    async def verify(self, kind: str, subject: dict[str, str], *, idempotency_key: str) -> KycResult: ...
