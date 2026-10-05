"""Payout bank account (T-058, REQ-ORG-004).

* The account number is encrypted with a context bound to the row, and its column is not even
  readable by the API database roles (migration 0010): only the payout worker (P2) and the KYC
  worker can decrypt it. Every API response shows ``last4`` only.
* Setting or replacing the account needs ``org.bank.manage`` with a fresh step-up, creates a
  BANK_ACCOUNT verification (penny drop via the KYC port) and emails every Owner.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import ForeignKey, LargeBinary, Text, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from app.audit.writer import ActorType, AuditEntry, AuditWriter, RequestMeta, Result
from app.authz.pdp import Principal
from app.authz.roles import BuiltinRole, builtin_role_id
from app.core import events
from app.core.clock import utcnow
from app.core.ids import uuid7
from app.core.models_base import Base, OrgScoped, UUIDv7PK
from app.modules.onboarding import verifications
from app.modules.onboarding.models import VerificationType
from app.modules.onboarding.profile import ProfileCrypto
from app.modules.team.models import PartnerUser, UserRole, UserStatus
from app.ports.email import EmailMessage, EmailSender


class BankAccount(UUIDv7PK, OrgScoped, Base):
    """ORM mapping for migrations and the workers. API code must use ``PUBLIC_COLUMNS``: the API
    database role cannot read ``account_no_enc``, so selecting the whole entity fails."""

    __tablename__ = "partner_bank_accounts"

    account_holder: Mapped[str] = mapped_column(Text)
    account_no_enc: Mapped[bytes] = mapped_column(LargeBinary)
    ifsc: Mapped[str] = mapped_column(Text)
    last4: Mapped[str] = mapped_column(Text)
    verification_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("partner_verifications.id"))
    status: Mapped[str] = mapped_column(Text)
    created_by: Mapped[uuid.UUID]
    created_at: Mapped[datetime]
    replaced_at: Mapped[datetime | None]


PUBLIC_COLUMNS = (
    BankAccount.id,
    BankAccount.account_holder,
    BankAccount.ifsc,
    BankAccount.last4,
    BankAccount.status,
    BankAccount.created_at,
)


@dataclass(frozen=True)
class MaskedBankAccount:
    id: uuid.UUID
    account_holder: str
    ifsc: str
    last4: str
    status: str
    created_at: datetime


async def current(s: AsyncSession, org_id: uuid.UUID) -> MaskedBankAccount | None:
    row = (
        await s.execute(
            select(*PUBLIC_COLUMNS).where(BankAccount.org_id == org_id, BankAccount.status != "REPLACED")
        )
    ).first()
    return MaskedBankAccount(*row) if row else None


async def replace(
    s: AsyncSession,
    *,
    principal: Principal,
    account_holder: str,
    account_number: str,
    ifsc: str,
    crypto: ProfileCrypto,
    audit: AuditWriter,
    meta: RequestMeta,
) -> tuple[MaskedBankAccount, list[str]]:
    """Returns the new masked account and the Owner emails to notify after commit."""
    ctx = principal.ctx
    now = utcnow()
    verification = await verifications.ensure(
        s,
        org_id=ctx.org_id,
        kind=VerificationType.BANK_ACCOUNT,
        subject=f"{ifsc}:{account_number}",
        crypto=crypto,
        audit=audit,
        actor_id=ctx.user_id,
        meta=meta,
    )
    assert verification is not None  # noqa: S101 - ensure() returns a row for a non-empty subject
    await s.execute(
        update(BankAccount)
        .where(BankAccount.org_id == ctx.org_id, BankAccount.status != "REPLACED")
        .values(status="REPLACED", replaced_at=now)
    )
    account_id = uuid7()
    s.add(
        BankAccount(
            id=account_id,
            org_id=ctx.org_id,
            account_holder=account_holder,
            account_no_enc=crypto.cipher.encrypt(
                account_number.encode(), context=f"bank-account:{account_id}".encode()
            ),
            ifsc=ifsc,
            last4=account_number[-4:],
            verification_id=verification.id,
            status="VERIFIED" if verification.status == "VERIFIED" else "PENDING_VERIFICATION",
            created_by=ctx.user_id,
            created_at=now,
        )
    )
    await s.flush()
    await audit.record(
        s,
        AuditEntry(
            "org.bank_account_changed",
            "replace",
            Result.ALLOWED,
            ActorType.PARTNER_USER,
            actor_id=ctx.user_id,
            org_id=ctx.org_id,
            actor_roles=principal.role_codes,
            object_type="bank_account",
            object_id=account_id,
            session_id=ctx.session_id,
            details={"last4": account_number[-4:]},
        ),
        meta,
    )
    await events.emit(
        s,
        "partner.bank_account.changed",
        aggregate_type="organisation",
        aggregate_id=ctx.org_id,
        org_id=ctx.org_id,
        data={
            "bank_account_id": str(account_id),
            "verification_id": str(verification.id),
            "changed_by": str(ctx.user_id),
        },
    )
    owners = list(
        (
            await s.execute(
                select(PartnerUser.email)
                .join(UserRole, UserRole.user_id == PartnerUser.id)
                .where(
                    UserRole.role_id == builtin_role_id(BuiltinRole.PARTNER_OWNER),
                    UserRole.revoked_at.is_(None),
                    PartnerUser.status == UserStatus.ACTIVE,
                )
            )
        ).scalars()
    )
    masked = await current(s, ctx.org_id)
    assert masked is not None  # noqa: S101
    return masked, owners


async def notify_owners(email: EmailSender, owners: list[str], last4: str) -> None:
    for address in owners:
        await email.send(EmailMessage(address, "bank_account_changed", {"last4": last4}))
