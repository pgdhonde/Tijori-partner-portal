"""Authentication models: challenges, MFA factors, sessions, refresh tokens, devices, email tokens
(T-033–T-041, design §6, §12.5)."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import Boolean, ForeignKey, Integer, LargeBinary, SmallInteger, Text
from sqlalchemy.dialects.postgresql import ARRAY, INET
from sqlalchemy.orm import Mapped, mapped_column

from app.core.models_base import Base, OrgScoped, UUIDv7PK


class ChallengePurpose:
    LOGIN_MFA = "LOGIN_MFA"
    STEP_UP = "STEP_UP"
    KEY_REG = "KEY_REG"
    RISK_APPROVAL = "RISK_APPROVAL"


class SessionStatus:
    ACTIVE = "ACTIVE"
    REVOKED = "REVOKED"
    EXPIRED = "EXPIRED"


class FactorType:
    TOTP = "TOTP"
    WEBAUTHN = "WEBAUTHN"
    RECOVERY_CODES = "RECOVERY_CODES"


class EmailTokenPurpose:
    EMAIL_VERIFY = "EMAIL_VERIFY"
    PASSWORD_RESET = "PASSWORD_RESET"  # noqa: S105 - purpose name, not a secret
    INVITATION = "INVITATION"
    RISK_APPROVAL = "RISK_APPROVAL"


class AuthChallenge(UUIDv7PK, OrgScoped, Base):
    __tablename__ = "partner_auth_challenges"

    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("partner_users.id"))
    purpose: Mapped[str] = mapped_column(Text)
    secret_hash: Mapped[bytes] = mapped_column(LargeBinary)
    session_id: Mapped[uuid.UUID | None]
    device_id: Mapped[uuid.UUID | None]
    risk_score: Mapped[int] = mapped_column(SmallInteger, default=0)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime]
    expires_at: Mapped[datetime]
    consumed_at: Mapped[datetime | None]


class MfaFactor(UUIDv7PK, OrgScoped, Base):
    __tablename__ = "partner_mfa_factors"

    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("partner_users.id"))
    type: Mapped[str] = mapped_column(Text)
    label: Mapped[str | None] = mapped_column(Text)
    confirmed: Mapped[bool] = mapped_column(Boolean, default=False)
    secret_enc: Mapped[bytes | None] = mapped_column(LargeBinary)  # TOTP secret, KMS-encrypted
    last_used_step: Mapped[int | None] = mapped_column(Integer)
    credential_id: Mapped[bytes | None] = mapped_column(LargeBinary, unique=True)  # WebAuthn
    public_key: Mapped[bytes | None] = mapped_column(LargeBinary)
    sign_count: Mapped[int | None] = mapped_column(Integer)
    transports: Mapped[list[str] | None] = mapped_column(ARRAY(Text))
    code_hashes: Mapped[list[str] | None] = mapped_column(ARRAY(Text))  # recovery codes, Argon2id
    created_at: Mapped[datetime]
    last_used_at: Mapped[datetime | None]
    removed_at: Mapped[datetime | None]


class Device(UUIDv7PK, OrgScoped, Base):
    __tablename__ = "partner_devices"

    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("partner_users.id"))
    device_cookie_hash: Mapped[bytes] = mapped_column(LargeBinary)
    label: Mapped[str | None] = mapped_column(Text)
    first_seen_at: Mapped[datetime]
    last_seen_at: Mapped[datetime]
    revoked_at: Mapped[datetime | None]


class PartnerSession(UUIDv7PK, OrgScoped, Base):
    __tablename__ = "partner_sessions"

    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("partner_users.id"))
    device_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("partner_devices.id"))
    status: Mapped[str] = mapped_column(Text, default=SessionStatus.ACTIVE)
    created_at: Mapped[datetime]
    last_seen_at: Mapped[datetime]
    absolute_expires_at: Mapped[datetime]
    idle_timeout_s: Mapped[int] = mapped_column(Integer)
    step_up_at: Mapped[datetime | None]
    mfa_enrolment_only: Mapped[bool] = mapped_column(Boolean, default=False)
    risk_score: Mapped[int] = mapped_column(SmallInteger, default=0)
    ip_prefix: Mapped[str | None] = mapped_column(INET)
    geo_country: Mapped[str | None] = mapped_column(Text)
    ua_hash: Mapped[bytes | None] = mapped_column(LargeBinary)
    device_label: Mapped[str | None] = mapped_column(Text)
    revoked_at: Mapped[datetime | None]
    revoked_reason: Mapped[str | None] = mapped_column(Text)


class RefreshToken(UUIDv7PK, OrgScoped, Base):
    __tablename__ = "partner_refresh_tokens"

    session_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("partner_sessions.id"))
    token_hash: Mapped[bytes] = mapped_column(LargeBinary, unique=True)
    issued_at: Mapped[datetime]
    rotated_at: Mapped[datetime | None]
    revoked_at: Mapped[datetime | None]


class EmailToken(UUIDv7PK, OrgScoped, Base):
    __tablename__ = "partner_email_tokens"

    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("partner_users.id"))
    purpose: Mapped[str] = mapped_column(Text)
    token_hash: Mapped[bytes] = mapped_column(LargeBinary, unique=True)
    created_at: Mapped[datetime]
    expires_at: Mapped[datetime]
    consumed_at: Mapped[datetime | None]
