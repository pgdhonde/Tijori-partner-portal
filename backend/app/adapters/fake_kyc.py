"""Deterministic KYC provider for tests and local development (T-052). Never used in staging/prod.

* Professional registrations have no automated registry check, so they go to manual review, as
  they will with the real integration.
* Values listed in ``reject`` are rejected; ``down`` simulates an outage.
* Every call is recorded by idempotency key, so tests can assert a retried check is not repeated.
"""

from __future__ import annotations

from app.ports.kyc import KycOutcome, KycResult, KycUnavailable


class FakeKyc:
    def __init__(self) -> None:
        self.down = False
        self.reject: set[str] = set()
        self.calls: list[tuple[str, str]] = []

    async def verify(self, kind: str, subject: dict[str, str], *, idempotency_key: str) -> KycResult:
        if self.down:
            raise KycUnavailable("fake provider down")
        self.calls.append((kind, idempotency_key))
        if kind == "PROFESSIONAL_REGISTRATION":
            return KycResult(KycOutcome.MANUAL_REVIEW, "fake")
        if any(value in self.reject for value in subject.values()):
            return KycResult(KycOutcome.REJECTED, "fake", f"fake-{idempotency_key[:8]}")
        return KycResult(KycOutcome.VERIFIED, "fake", f"fake-{idempotency_key[:8]}")
