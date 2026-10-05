"""Partner device keys (T-065, design §8.3). Public keys only; private keys never leave the device."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import ForeignKey, Integer, LargeBinary, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.models_base import Base, OrgScoped, UUIDv7PK


class KeyStatus:
    PENDING_ATTESTATION = "PENDING_ATTESTATION"
    ACTIVE = "ACTIVE"
    REVOKED = "REVOKED"


class Endorsement:
    FIRST_DEVICE = "FIRST_DEVICE"
    CROSS_SIGN = "CROSS_SIGN"
    ADMIN_ATTESTATION = "ADMIN_ATTESTATION"
    ALL = (FIRST_DEVICE, CROSS_SIGN, ADMIN_ATTESTATION)


class UserKey(UUIDv7PK, OrgScoped, Base):
    __tablename__ = "partner_user_keys"

    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("partner_users.id"))
    device_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("partner_devices.id"))
    suite: Mapped[str] = mapped_column(Text)
    enc_public_key: Mapped[bytes] = mapped_column(LargeBinary)
    sig_public_key: Mapped[bytes] = mapped_column(LargeBinary)
    fingerprint: Mapped[str] = mapped_column(Text, unique=True)
    key_version: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(Text)
    endorsement_type: Mapped[str] = mapped_column(Text)
    endorsed_by_key_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("partner_user_keys.id"))
    endorsement_sig: Mapped[bytes | None] = mapped_column(LargeBinary)
    attested_by_user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("partner_users.id"))
    created_at: Mapped[datetime]
    activated_at: Mapped[datetime | None]
    revoked_at: Mapped[datetime | None]
    revoked_reason: Mapped[str | None] = mapped_column(Text)
    revoked_by: Mapped[uuid.UUID | None]


class KeyChallenge(UUIDv7PK, OrgScoped, Base):
    __tablename__ = "partner_key_challenges"

    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("partner_users.id"))
    session_id: Mapped[uuid.UUID]
    challenge_hash: Mapped[bytes] = mapped_column(LargeBinary)
    created_at: Mapped[datetime]
    expires_at: Mapped[datetime]
    consumed_at: Mapped[datetime | None]


class KeyPairing(UUIDv7PK, OrgScoped, Base):
    """A new device's public keys, waiting to be cross-signed by one of the user's existing devices."""

    __tablename__ = "partner_key_pairings"

    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("partner_users.id"))
    code_hash: Mapped[bytes] = mapped_column(LargeBinary)
    suite: Mapped[str] = mapped_column(Text)
    enc_public_key: Mapped[bytes] = mapped_column(LargeBinary)
    sig_public_key: Mapped[bytes] = mapped_column(LargeBinary)
    fingerprint: Mapped[str] = mapped_column(Text)
    endorsed_by_key_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("partner_user_keys.id"))
    endorsement_sig: Mapped[bytes | None] = mapped_column(LargeBinary)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime]
    expires_at: Mapped[datetime]
