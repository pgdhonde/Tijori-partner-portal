"""Non-ZK uploaded files (T-016)."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import BigInteger, LargeBinary, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.models_base import Base, OrgScoped, UUIDv7PK


class FileStatus:
    AWAITING_UPLOAD = "AWAITING_UPLOAD"
    PENDING_SCAN = "PENDING_SCAN"
    CLEAN = "CLEAN"
    INFECTED = "INFECTED"
    REJECTED = "REJECTED"


class PartnerFile(UUIDv7PK, OrgScoped, Base):
    __tablename__ = "partner_files"

    purpose: Mapped[str] = mapped_column(Text)
    storage_key: Mapped[str] = mapped_column(Text, unique=True)
    content_type: Mapped[str] = mapped_column(Text)
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    sha256: Mapped[bytes | None] = mapped_column(LargeBinary)
    status: Mapped[str] = mapped_column(Text, default=FileStatus.AWAITING_UPLOAD)
    signature: Mapped[str | None] = mapped_column(Text)
    rejected_reason: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[uuid.UUID | None]
    created_at: Mapped[datetime]
    uploaded_at: Mapped[datetime | None]
    scanned_at: Mapped[datetime | None]
