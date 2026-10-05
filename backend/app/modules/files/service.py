"""Upload, quarantine, scan, promote (T-016, REQ-ONB-011, REQ-SEC-010).

Lifecycle: AWAITING_UPLOAD -> (client uploads to quarantine) -> PENDING_SCAN -> CLEAN | INFECTED
| REJECTED. A file is downloadable only when CLEAN. A scanner outage leaves files PENDING_SCAN
and the scan is retried; nothing is ever served unscanned (design §20).
"""

from __future__ import annotations

import hashlib
import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit.writer import ActorType, AuditEntry, AuditWriter, RequestMeta, Result
from app.core import events
from app.core.clock import utcnow
from app.core.consumer import Consumer
from app.core.errors import DomainError, ErrorCode, FieldError
from app.core.events import Event
from app.core.ids import uuid7
from app.core.storage import BucketClass, ObjectStore, PresignedUpload, new_key
from app.modules.files.models import FileStatus, PartnerFile
from app.ports.antivirus import Antivirus

MIB = 1024 * 1024
_MAGIC = {
    "application/pdf": (b"%PDF-",),
    "image/png": (b"\x89PNG\r\n\x1a\n",),
    "image/jpeg": (b"\xff\xd8\xff",),
}


@dataclass(frozen=True)
class Policy:
    content_types: frozenset[str]
    max_bytes: int
    destination: BucketClass


POLICIES: dict[str, Policy] = {
    "ONBOARDING_EVIDENCE": Policy(
        frozenset({"application/pdf", "image/png", "image/jpeg"}), 10 * MIB, BucketClass.EVIDENCE
    ),
    "SUPPORT_ATTACHMENT": Policy(
        frozenset({"application/pdf", "image/png", "image/jpeg"}), 10 * MIB, BucketClass.EVIDENCE
    ),
}


def _content_matches(content_type: str, data: bytes) -> bool:
    return any(data.startswith(sig) for sig in _MAGIC.get(content_type, ()))


class FileService:
    def __init__(self, store: ObjectStore, antivirus: Antivirus, audit: AuditWriter) -> None:
        self._store = store
        self._av = antivirus
        self._audit = audit

    async def request_upload(
        self,
        s: AsyncSession,
        *,
        org_id: uuid.UUID,
        user_id: uuid.UUID | None,
        purpose: str,
        content_type: str,
        size_bytes: int,
    ) -> tuple[PartnerFile, PresignedUpload]:
        policy = POLICIES.get(purpose)
        if policy is None:
            raise DomainError(
                ErrorCode.VALIDATION_FAILED, [FieldError("purpose", "unknown", "Unknown purpose.")]
            )
        if content_type not in policy.content_types:
            raise DomainError(
                ErrorCode.VALIDATION_FAILED,
                [FieldError("content_type", "not_allowed", "Upload a PDF, PNG or JPEG file.")],
            )
        if not 0 < size_bytes <= policy.max_bytes:
            raise DomainError(ErrorCode.PAYLOAD_TOO_LARGE)
        key = new_key(BucketClass.UPLOADS_QUARANTINE, org_id)
        row = PartnerFile(
            id=uuid7(),
            org_id=org_id,
            purpose=purpose,
            storage_key=key,
            content_type=content_type,
            size_bytes=size_bytes,
            status=FileStatus.AWAITING_UPLOAD,
            created_by=user_id,
            created_at=utcnow(),
        )
        s.add(row)
        upload = self._store.presign_upload(
            BucketClass.UPLOADS_QUARANTINE, key, size=size_bytes, content_type=content_type
        )
        return row, upload

    async def mark_uploaded(self, s: AsyncSession, file_id: uuid.UUID) -> PartnerFile:
        """Client (or the S3 event) reports the upload. The object must exist at the declared size."""
        row = (
            await s.execute(select(PartnerFile).where(PartnerFile.id == file_id).with_for_update())
        ).scalar_one_or_none()
        if row is None:
            raise DomainError(ErrorCode.RESOURCE_NOT_FOUND)
        if row.status != FileStatus.AWAITING_UPLOAD:
            raise DomainError(ErrorCode.CONFLICT_STATE)
        size = await self._store.head(BucketClass.UPLOADS_QUARANTINE, row.storage_key)
        if size is None:
            raise DomainError(ErrorCode.CONFLICT_STATE)
        if size != row.size_bytes:
            row.status, row.rejected_reason = FileStatus.REJECTED, "SIZE_MISMATCH"
            await self._store.delete(BucketClass.UPLOADS_QUARANTINE, row.storage_key)
            return row
        row.status, row.uploaded_at = FileStatus.PENDING_SCAN, utcnow()
        await events.emit(
            s,
            "partner.file.uploaded",
            aggregate_type="file",
            aggregate_id=row.id,
            org_id=row.org_id,
            data={"file_id": str(row.id), "purpose": row.purpose},
        )
        return row

    async def scan(self, s: AsyncSession, file_id: uuid.UUID) -> str:
        """Scanner worker step. Raises ScanUnavailable on scanner outage (the event is retried)."""
        row = (
            await s.execute(select(PartnerFile).where(PartnerFile.id == file_id).with_for_update())
        ).scalar_one_or_none()
        if row is None or row.status != FileStatus.PENDING_SCAN:
            return row.status if row else "MISSING"  # duplicate or late delivery: nothing to do
        data = await self._store.read(BucketClass.UPLOADS_QUARANTINE, row.storage_key)
        verdict = await self._av.scan(data)
        row.scanned_at = utcnow()
        row.sha256 = hashlib.sha256(data).digest()
        policy = POLICIES[row.purpose]
        if not verdict.clean:
            row.status, row.signature = FileStatus.INFECTED, verdict.signature
        elif len(data) != row.size_bytes or not _content_matches(row.content_type, data):
            row.status, row.rejected_reason = FileStatus.REJECTED, "CONTENT_TYPE_MISMATCH"
        else:
            await self._store.copy(BucketClass.UPLOADS_QUARANTINE, policy.destination, row.storage_key)
            row.status = FileStatus.CLEAN
        await self._store.delete(BucketClass.UPLOADS_QUARANTINE, row.storage_key)
        await self._audit.record(
            s,
            AuditEntry(
                "file.scanned",
                "scan",
                Result.ALLOWED if row.status == FileStatus.CLEAN else Result.DENIED,
                ActorType.SYSTEM,
                org_id=row.org_id,
                object_type="file",
                object_id=row.id,
                reason_code=row.status,
                details={"signature": row.signature} if row.signature else {},
            ),
            RequestMeta(),
        )
        await events.emit(
            s,
            "partner.file.scanned",
            aggregate_type="file",
            aggregate_id=row.id,
            org_id=row.org_id,
            data={"file_id": str(row.id), "status": row.status},
        )
        return row.status

    async def download_url(self, s: AsyncSession, file_id: uuid.UUID, *, filename: str | None = None) -> str:
        row = (await s.execute(select(PartnerFile).where(PartnerFile.id == file_id))).scalar_one_or_none()
        if row is None:
            raise DomainError(ErrorCode.RESOURCE_NOT_FOUND)
        if row.status != FileStatus.CLEAN:
            raise DomainError(ErrorCode.CONFLICT_STATE)  # never served before a clean scan
        return self._store.presign_download(
            POLICIES[row.purpose].destination, row.storage_key, filename=filename
        )

    def scanner_consumer(self) -> Consumer:
        async def handle(event: Event, s: AsyncSession) -> None:
            await self.scan(s, uuid.UUID(event.data["file_id"]))

        return Consumer("files.scanner", "partner.file.uploaded", handle)
