"""Object storage (T-016, REQ-SEC-010, REQ-ZK-009, design §8.9).

Clients never upload through the API: they receive a presigned S3 POST policy that pins the
exact object key (server-generated), the exact byte size and the content type. Downloads use
presigned GETs that expire in 60 s and carry ``Cache-Control: no-store``.

``ObjectStore`` is the port; ``S3ObjectStore`` uses boto3 (AWS or MinIO); ``MemoryObjectStore``
backs tests and local development.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any, Protocol

from app.core.clock import utcnow
from app.core.ids import uuid7

UPLOAD_TTL_S = 15 * 60
DOWNLOAD_TTL_S = 60


class BucketClass(StrEnum):
    """One bucket per data class (design §4), each with its own KMS key and policy."""

    SHARES = "shares"  # ZK ciphertext only
    UPLOADS_QUARANTINE = "uploads-quarantine"  # non-ZK uploads awaiting antivirus scan
    EVIDENCE = "evidence"  # scanned onboarding evidence
    EXPORTS = "exports"
    PUSHES = "pushes"  # ZK ciphertext only
    AUDIT_WORM = "audit-worm"  # object lock, compliance mode


@dataclass(frozen=True)
class PresignedUpload:
    key: str
    url: str
    fields: dict[str, str]  # form fields the client must send with the file
    expires_in: int


class ObjectStore(Protocol):
    def bucket(self, cls: BucketClass) -> str: ...
    def presign_upload(
        self, cls: BucketClass, key: str, *, size: int, content_type: str
    ) -> PresignedUpload: ...
    def presign_download(
        self, cls: BucketClass, key: str, *, filename: str | None = None, ttl_s: int = DOWNLOAD_TTL_S
    ) -> str: ...
    async def write(
        self,
        cls: BucketClass,
        key: str,
        data: bytes,
        *,
        content_type: str,
        retain_until: datetime | None = None,
    ) -> None: ...
    async def head(self, cls: BucketClass, key: str) -> int | None: ...
    async def read(self, cls: BucketClass, key: str) -> bytes: ...
    async def copy(self, src: BucketClass, dst: BucketClass, key: str) -> None: ...
    async def delete(self, cls: BucketClass, key: str) -> None: ...


def new_key(cls: BucketClass, org_id: uuid.UUID | None) -> str:
    """Server-generated, unguessable, never derived from user input (no path traversal, no PII)."""
    now = utcnow()
    owner = str(org_id) if org_id else "system"
    return f"{cls.value}/{owner}/{now:%Y/%m}/{uuid7()}"


class S3ObjectStore:  # boto3 calls run in a thread: boto3 is synchronous
    def __init__(
        self, *, prefix: str, region: str, endpoint_url: str | None = None, client: Any = None
    ) -> None:
        import boto3  # noqa: PLC0415
        from botocore.config import Config  # noqa: PLC0415

        self._prefix = prefix
        self._s3 = client or boto3.client(
            "s3",
            region_name=region,
            endpoint_url=endpoint_url,
            config=Config(signature_version="s3v4", retries={"max_attempts": 3}),
        )

    def bucket(self, cls: BucketClass) -> str:
        return f"{self._prefix}-{cls.value}"

    def presign_upload(self, cls: BucketClass, key: str, *, size: int, content_type: str) -> PresignedUpload:
        post = self._s3.generate_presigned_post(
            Bucket=self.bucket(cls),
            Key=key,
            Fields={"Content-Type": content_type},
            Conditions=[
                ["content-length-range", size, size],  # exactly the declared size
                {"Content-Type": content_type},
                {"key": key},
            ],
            ExpiresIn=UPLOAD_TTL_S,
        )
        return PresignedUpload(key=key, url=post["url"], fields=dict(post["fields"]), expires_in=UPLOAD_TTL_S)

    def presign_download(
        self, cls: BucketClass, key: str, *, filename: str | None = None, ttl_s: int = DOWNLOAD_TTL_S
    ) -> str:
        params: dict[str, Any] = {"Bucket": self.bucket(cls), "Key": key, "ResponseCacheControl": "no-store"}
        if filename:
            safe = "".join(ch for ch in filename if ch.isalnum() or ch in "._- ")[:100] or "download"
            params["ResponseContentDisposition"] = f'attachment; filename="{safe}"'
        url: str = self._s3.generate_presigned_url("get_object", Params=params, ExpiresIn=ttl_s)
        return url

    async def write(
        self,
        cls: BucketClass,
        key: str,
        data: bytes,
        *,
        content_type: str,
        retain_until: datetime | None = None,
    ) -> None:
        """Server-side write (exports, audit seals). ``retain_until`` sets an Object Lock
        COMPLIANCE retention: nobody, including the root account, can delete it before then."""
        import asyncio  # noqa: PLC0415

        extra: dict[str, Any] = {}
        if retain_until is not None:
            extra = {"ObjectLockMode": "COMPLIANCE", "ObjectLockRetainUntilDate": retain_until}
        await asyncio.to_thread(
            self._s3.put_object,
            Bucket=self.bucket(cls),
            Key=key,
            Body=data,
            ContentType=content_type,
            ServerSideEncryption="aws:kms",
            **extra,
        )

    async def head(self, cls: BucketClass, key: str) -> int | None:
        import asyncio  # noqa: PLC0415

        from botocore.exceptions import ClientError  # noqa: PLC0415

        try:
            meta = await asyncio.to_thread(self._s3.head_object, Bucket=self.bucket(cls), Key=key)
        except ClientError:
            return None
        return int(meta["ContentLength"])

    async def read(self, cls: BucketClass, key: str) -> bytes:
        import asyncio  # noqa: PLC0415

        obj = await asyncio.to_thread(self._s3.get_object, Bucket=self.bucket(cls), Key=key)
        body: bytes = await asyncio.to_thread(obj["Body"].read)
        return body

    async def copy(self, src: BucketClass, dst: BucketClass, key: str) -> None:
        import asyncio  # noqa: PLC0415

        await asyncio.to_thread(
            self._s3.copy_object,
            Bucket=self.bucket(dst),
            Key=key,
            CopySource={"Bucket": self.bucket(src), "Key": key},
        )

    async def delete(self, cls: BucketClass, key: str) -> None:
        import asyncio  # noqa: PLC0415

        await asyncio.to_thread(self._s3.delete_object, Bucket=self.bucket(cls), Key=key)


class MemoryObjectStore:
    """In-memory store for tests and local development. ``put`` simulates a client upload."""

    def __init__(self, prefix: str = "tj") -> None:
        self._prefix = prefix
        self.objects: dict[tuple[str, str], bytes] = {}
        self.retention: dict[tuple[str, str], datetime] = {}  # simulated Object Lock

    def bucket(self, cls: BucketClass) -> str:
        return f"{self._prefix}-{cls.value}"

    def presign_upload(self, cls: BucketClass, key: str, *, size: int, content_type: str) -> PresignedUpload:
        return PresignedUpload(
            key, f"memory://{self.bucket(cls)}", {"key": key, "Content-Type": content_type}, UPLOAD_TTL_S
        )

    def presign_download(
        self, cls: BucketClass, key: str, *, filename: str | None = None, ttl_s: int = DOWNLOAD_TTL_S
    ) -> str:
        return f"memory://{self.bucket(cls)}/{key}?ttl={ttl_s}"

    async def write(
        self,
        cls: BucketClass,
        key: str,
        data: bytes,
        *,
        content_type: str,
        retain_until: datetime | None = None,
    ) -> None:
        where = (self.bucket(cls), key)
        if where in self.retention and self.retention[where] > utcnow():
            raise PermissionError("object is under retention")  # Object Lock refuses overwrites
        self.objects[where] = data
        if retain_until is not None:
            self.retention[where] = retain_until

    def put(self, cls: BucketClass, key: str, data: bytes) -> None:
        self.objects[(self.bucket(cls), key)] = data

    async def head(self, cls: BucketClass, key: str) -> int | None:
        data = self.objects.get((self.bucket(cls), key))
        return None if data is None else len(data)

    async def read(self, cls: BucketClass, key: str) -> bytes:
        return self.objects[(self.bucket(cls), key)]

    async def copy(self, src: BucketClass, dst: BucketClass, key: str) -> None:
        self.objects[(self.bucket(dst), key)] = self.objects[(self.bucket(src), key)]

    async def delete(self, cls: BucketClass, key: str) -> None:
        where = (self.bucket(cls), key)
        if where in self.retention and self.retention[where] > utcnow():
            raise PermissionError("object is under retention")  # as S3 Object Lock COMPLIANCE
        self.objects.pop(where, None)
