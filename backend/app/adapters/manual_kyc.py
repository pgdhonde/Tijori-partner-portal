"""KYC adapter used until a provider contract exists: every check goes to a Tijori reviewer.

It never auto-verifies anything, so a missing integration can only slow onboarding down, never
let an unverified partner through.
"""

from __future__ import annotations

from app.ports.kyc import KycOutcome, KycResult


class ManualReviewKyc:
    async def verify(self, kind: str, subject: dict[str, str], *, idempotency_key: str) -> KycResult:
        return KycResult(KycOutcome.MANUAL_REVIEW, "manual")
