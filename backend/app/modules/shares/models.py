"""Zero-knowledge share envelopes and wrapped keys (T-091, T-094, T-096; design §8.4–8.8).

Ciphertext, nonces, tags, hashes and HPKE-wrapped data keys only. The server cannot unwrap a
data key: the matching private key never leaves the partner's device (REQ-ZK-002).
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, ForeignKey, LargeBinary, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.models_base import Base, OrgScoped, UUIDv7PK

INLINE_MAX_BYTES = 65536


class ShareEnvelope(UUIDv7PK, OrgScoped, Base):
    __tablename__ = "partner_share_envelopes"

    family_id: Mapped[uuid.UUID]
    consent_request_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("partner_consent_requests.id"))
    object_kind: Mapped[str] = mapped_column(Text)  # DOCUMENT | FIELD_PROJECTION
    object_ref: Mapped[str] = mapped_column(Text)  # opaque vault reference
    media_type: Mapped[str | None] = mapped_column(Text)
    crypto_version: Mapped[str] = mapped_column(Text)
    schema_version: Mapped[str] = mapped_column(Text)
    nonce: Mapped[bytes | None] = mapped_column(LargeBinary)
    auth_tag: Mapped[bytes | None] = mapped_column(LargeBinary)
    content_length: Mapped[int | None] = mapped_column(BigInteger)
    content_sha256: Mapped[bytes | None] = mapped_column(LargeBinary)
    storage: Mapped[str] = mapped_column(Text)  # S3 | INLINE
    storage_key: Mapped[str | None] = mapped_column(Text)
    inline_ciphertext: Mapped[bytes | None] = mapped_column(LargeBinary)
    manifest: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    manifest_sig: Mapped[bytes | None] = mapped_column(LargeBinary)
    issuer_customer_key_id: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, default="PREPARED")
    created_at: Mapped[datetime]


class ShareGrant(Base):
    """Which grants a share was approved under (REQ-GRANT-007: coverage as of the manifest)."""

    __tablename__ = "partner_share_grants"

    share_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("partner_share_envelopes.id"), primary_key=True)
    permission_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("partner_permissions.id"), primary_key=True)
    org_id: Mapped[uuid.UUID] = mapped_column(index=True)
    family_id: Mapped[uuid.UUID]


class WrappedKey(UUIDv7PK, OrgScoped, Base):
    __tablename__ = "partner_wrapped_keys"

    family_id: Mapped[uuid.UUID]
    share_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("partner_share_envelopes.id"))
    grant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("partner_permissions.id"))
    recipient_key_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("partner_user_keys.id"))
    recipient_user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("partner_users.id"))
    crypto_version: Mapped[str] = mapped_column(Text)
    hpke_enc: Mapped[bytes] = mapped_column(LargeBinary)
    wrapped_dek: Mapped[bytes] = mapped_column(LargeBinary)
    hpke_info: Mapped[bytes] = mapped_column(LargeBinary)
    status: Mapped[str] = mapped_column(Text, default="ACTIVE")
    expires_at: Mapped[datetime]
    created_at: Mapped[datetime]
    revoked_at: Mapped[datetime | None]


class RewrapRequest(UUIDv7PK, OrgScoped, Base):
    """Deliver an existing share to a user's new device (design §8.8)."""

    __tablename__ = "partner_rewrap_requests"

    family_id: Mapped[uuid.UUID]
    permission_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("partner_permissions.id"))
    share_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("partner_share_envelopes.id"))
    new_key_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("partner_user_keys.id"))
    endorsing_key_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("partner_user_keys.id"))
    chain: Mapped[dict[str, Any]] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(Text, default="PENDING")
    created_at: Mapped[datetime]
    completed_at: Mapped[datetime | None]
