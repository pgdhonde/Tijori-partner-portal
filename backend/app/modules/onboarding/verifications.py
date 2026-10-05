"""Partner verifications and the KYC workflow (T-052, REQ-ONB-003, REQ-ORG-006, design §15.2).

* A new or changed value (detected by keyed hash) puts its verification back to PENDING and asks
  the worker to check it. That is how a legal-identity change after approval forces
  re-verification (REQ-ORG-006).
* The worker calls the provider with an idempotency key derived from the verification and its
  attempt, so a redelivered event never runs a second paid check.
* Provider outage raises, so the event is retried; the verification stays PENDING and is never
  treated as VERIFIED (fail closed, design §20).
"""

from __future__ import annotations

import uuid

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit.writer import ActorType, AuditEntry, AuditWriter, RequestMeta, Result
from app.core import events
from app.core.clock import utcnow
from app.core.consumer import Consumer
from app.core.errors import DomainError, ErrorCode
from app.core.events import Event
from app.core.kms import FieldCipher
from app.modules.onboarding.models import Verification, VerificationStatus, VerificationType
from app.modules.onboarding.profile import ProfileCrypto, verification_subjects
from app.modules.organisations.models import Organisation
from app.ports.kyc import KycOutcome, KycProvider

V = VerificationStatus
PROFILE_TYPES = (
    VerificationType.PAN,
    VerificationType.GSTIN,
    VerificationType.CIN_LLPIN,
    VerificationType.PROFESSIONAL_REGISTRATION,
)

# Admin decisions (design §15.2). PENDING -> IN_REVIEW is also allowed so a reviewer can take a
# check the provider cannot do.
ADMIN_TRANSITIONS: dict[str, frozenset[str]] = {
    V.PENDING: frozenset({V.IN_REVIEW, V.VERIFIED, V.REJECTED}),
    V.IN_REVIEW: frozenset({V.VERIFIED, V.REJECTED}),
    V.VERIFIED: frozenset({V.EXPIRED}),
    V.REJECTED: frozenset({V.PENDING}),
    V.EXPIRED: frozenset({V.PENDING}),
}


async def _request_check(s: AsyncSession, row: Verification) -> None:
    await events.emit(
        s,
        "partner.verification.requested",
        aggregate_type="verification",
        aggregate_id=row.id,
        org_id=row.org_id,
        data={"verification_id": str(row.id), "type": row.type},
    )


async def ensure(
    s: AsyncSession,
    *,
    org_id: uuid.UUID,
    kind: str,
    subject: str | None,
    crypto: ProfileCrypto,
    audit: AuditWriter,
    actor_id: uuid.UUID | None,
    meta: RequestMeta,
) -> Verification | None:
    """Create, reset or remove the verification of ``kind`` so it matches ``subject``."""
    row = (
        await s.execute(
            select(Verification)
            .where(Verification.org_id == org_id, Verification.type == kind)
            .with_for_update()
        )
    ).scalar_one_or_none()
    if subject is None:
        if row is not None and row.status != V.VERIFIED:
            await s.delete(row)
        elif row is not None:
            # A verified value was removed: the old verification no longer describes the org.
            row.status, row.verified_at = V.PENDING, None
        return None
    digest = crypto.subject_hash(kind, subject)
    if row is None:
        row = Verification(
            org_id=org_id, type=kind, status=V.PENDING, subject_hash=digest, evidence_file_ids=[]
        )
        s.add(row)
        await s.flush()
        await _request_check(s, row)
        return row
    if row.subject_hash == digest:
        return row
    previous = row.status
    row.subject_hash, row.status = digest, V.PENDING
    row.verified_at = row.provider_ref = row.provider = row.reviewer_admin_id = None
    row.attempts = 0
    await audit.record(
        s,
        AuditEntry(
            "verification.reset",
            "reset",
            Result.ALLOWED,
            ActorType.PARTNER_USER,
            actor_id=actor_id,
            org_id=org_id,
            object_type="verification",
            object_id=row.id,
            reason_code="SUBJECT_CHANGED",
            details={"type": kind, "from": previous},
        ),
        meta,
    )
    await s.flush()
    await _request_check(s, row)
    return row


async def sync_profile(
    s: AsyncSession,
    org: Organisation,
    *,
    crypto: ProfileCrypto,
    audit: AuditWriter,
    actor_id: uuid.UUID | None,
    meta: RequestMeta,
) -> None:
    subjects = verification_subjects(org, crypto)
    for kind in PROFILE_TYPES:
        await ensure(
            s,
            org_id=org.id,
            kind=kind,
            subject=subjects[kind],
            crypto=crypto,
            audit=audit,
            actor_id=actor_id,
            meta=meta,
        )


async def list_for_org(s: AsyncSession, org_id: uuid.UUID) -> list[Verification]:
    return list(
        (
            await s.execute(
                select(Verification).where(Verification.org_id == org_id).order_by(Verification.type)
            )
        ).scalars()
    )


async def missing_for_approval(s: AsyncSession, org_id: uuid.UUID, required: tuple[str, ...]) -> list[str]:
    verified = set(
        (
            await s.execute(
                select(Verification.type).where(
                    Verification.org_id == org_id, Verification.status == V.VERIFIED
                )
            )
        ).scalars()
    )
    return [kind for kind in required if kind not in verified]


async def admin_decide(
    s: AsyncSession,
    audit: AuditWriter,
    *,
    verification_id: uuid.UUID,
    status: str,
    notes: str | None,
    admin_id: uuid.UUID,
    meta: RequestMeta,
) -> Verification:
    row = (
        await s.execute(select(Verification).where(Verification.id == verification_id).with_for_update())
    ).scalar_one_or_none()
    if row is None:
        raise DomainError(ErrorCode.RESOURCE_NOT_FOUND)
    if status not in ADMIN_TRANSITIONS.get(row.status, frozenset()):
        raise DomainError(ErrorCode.CONFLICT_STATE)
    previous = row.status
    row.status, row.method, row.reviewer_admin_id = status, "MANUAL", admin_id
    if notes is not None:
        row.notes = notes
    row.verified_at = utcnow() if status == V.VERIFIED else None
    await audit.record(
        s,
        AuditEntry(
            "verification.decided",
            "decide",
            Result.ALLOWED,
            ActorType.ADMIN,
            actor_id=admin_id,
            org_id=row.org_id,
            object_type="verification",
            object_id=row.id,
            details={"type": row.type, "from": previous, "to": status},
        ),
        meta,
    )
    if status == V.PENDING:
        await _request_check(s, row)
    else:
        await _completed(s, row)
    if row.type == VerificationType.BANK_ACCOUNT:
        await _sync_bank_status(s, row)
    return row


async def _completed(s: AsyncSession, row: Verification) -> None:
    await events.emit(
        s,
        "partner.verification.completed",
        aggregate_type="verification",
        aggregate_id=row.id,
        org_id=row.org_id,
        data={"verification_id": str(row.id), "type": row.type, "status": row.status},
    )


async def _sync_bank_status(s: AsyncSession, row: Verification) -> None:
    bank_status = {V.VERIFIED: "VERIFIED", V.REJECTED: "REJECTED"}.get(row.status, "PENDING_VERIFICATION")
    await s.execute(
        text(
            "UPDATE partner_bank_accounts SET status = :st "
            "WHERE verification_id = :vid AND status <> 'REPLACED'"
        ),
        {"st": bank_status, "vid": row.id},
    )


# ---------------------------------------------------------------- worker (runs as partner_worker)


class KycWorker:
    def __init__(
        self, provider: KycProvider, crypto: ProfileCrypto, cipher: FieldCipher, audit: AuditWriter
    ) -> None:
        self._provider = provider
        self._crypto = crypto
        self._cipher = cipher
        self._audit = audit

    async def _subject(self, s: AsyncSession, row: Verification) -> dict[str, str] | None:
        org = (await s.execute(select(Organisation).where(Organisation.id == row.org_id))).scalar_one()
        if row.type == VerificationType.BANK_ACCOUNT:
            bank = (
                (
                    await s.execute(
                        text(
                            "SELECT id, account_no_enc, ifsc, account_holder FROM partner_bank_accounts "
                            "WHERE verification_id = :vid AND status <> 'REPLACED'"
                        ),
                        {"vid": row.id},
                    )
                )
                .mappings()
                .first()
            )
            if bank is None:
                return None
            account = self._cipher.decrypt(
                bank["account_no_enc"], context=f"bank-account:{bank['id']}".encode()
            )
            subject = {
                "account_number": account.decode(),
                "ifsc": bank["ifsc"],
                "name": bank["account_holder"],
            }
            value = f"{bank['ifsc']}:{account.decode()}"
        else:
            value_or_none = verification_subjects(org, self._crypto)[row.type]
            if value_or_none is None:
                return None
            value = value_or_none
            subject = {"value": value, "name": org.legal_name}
        if self._crypto.subject_hash(row.type, value) != row.subject_hash:
            return None  # changed since this check was requested; the newer event will handle it
        return subject

    async def check(self, s: AsyncSession, verification_id: uuid.UUID) -> str:
        row = (
            await s.execute(select(Verification).where(Verification.id == verification_id).with_for_update())
        ).scalar_one_or_none()
        if row is None or row.status != V.PENDING:
            return row.status if row else "MISSING"
        subject = await self._subject(s, row)
        if subject is None:
            return row.status
        # Same key for redeliveries of this attempt; a reset (new subject) starts a new key.
        key = f"{row.id}:{row.subject_hash.hex()[:16]}"
        result = await self._provider.verify(row.type, subject, idempotency_key=key)
        row.attempts += 1
        row.provider, row.provider_ref = result.provider, result.reference
        row.method = "PROVIDER"
        row.status = {
            KycOutcome.VERIFIED: V.VERIFIED,
            KycOutcome.REJECTED: V.REJECTED,
            KycOutcome.MANUAL_REVIEW: V.IN_REVIEW,
        }[result.outcome]
        row.verified_at = utcnow() if row.status == V.VERIFIED else None
        await self._audit.record(
            s,
            AuditEntry(
                "verification.checked",
                "kyc_check",
                Result.ALLOWED,
                ActorType.SYSTEM,
                org_id=row.org_id,
                object_type="verification",
                object_id=row.id,
                reason_code=result.outcome.value,
                details={"type": row.type, "provider": result.provider},
            ),
            RequestMeta(),
        )
        await _completed(s, row)
        if row.type == VerificationType.BANK_ACCOUNT:
            await _sync_bank_status(s, row)
        return row.status

    def consumer(self) -> Consumer:
        async def handle(event: Event, s: AsyncSession) -> None:
            await self.check(s, uuid.UUID(event.data["verification_id"]))

        return Consumer("onboarding.kyc", "partner.verification.requested", handle)
