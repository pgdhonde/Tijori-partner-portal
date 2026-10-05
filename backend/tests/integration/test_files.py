"""T-016: presigned uploads, quarantine, scanning and promotion."""

from __future__ import annotations

import asyncio
import base64
import json
import struct
import urllib.parse
from typing import Any

import pytest

from app.audit.writer import AuditWriter
from app.core.broker import InMemoryBroker
from app.core.config import Surface
from app.core.consumer import ConsumerRuntime
from app.core.db import Database, RlsContext
from app.core.errors import DomainError, ErrorCode
from app.core.kms import LocalAesGcmCipher
from app.core.relay import OutboxRelay
from app.core.storage import BucketClass, MemoryObjectStore, S3ObjectStore
from app.modules.files.models import FileStatus
from app.modules.files.service import FileService
from app.ports.antivirus import EICAR, ClamdAntivirus, FakeAntivirus, ScanUnavailable
from tests.support.factories import create_org

PDF = b"%PDF-1.7\n" + b"0" * 200
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 200


# ---------------------------------------------------------------- presigning (offline, real boto3)


def _s3() -> S3ObjectStore:
    import boto3  # noqa: PLC0415

    client = boto3.client(
        "s3",
        region_name="ap-south-1",
        aws_access_key_id="AKIATESTTESTTEST",
        aws_secret_access_key="test/secret",
        config=__import__("botocore.config").config.Config(signature_version="s3v4"),
    )
    return S3ObjectStore(prefix="tj-test", region="ap-south-1", client=client)


def test_upload_policy_pins_key_exact_size_and_type() -> None:
    upload = _s3().presign_upload(
        BucketClass.UPLOADS_QUARANTINE,
        "uploads-quarantine/org/2026/10/abc",
        size=1234,
        content_type="application/pdf",
    )
    policy = json.loads(base64.b64decode(upload.fields["policy"]))
    conditions = policy["conditions"]
    assert ["content-length-range", 1234, 1234] in conditions
    assert {"Content-Type": "application/pdf"} in conditions
    assert {"key": "uploads-quarantine/org/2026/10/abc"} in conditions
    assert {"bucket": "tj-test-uploads-quarantine"} in conditions
    assert upload.expires_in == 900


def test_download_url_is_short_lived_and_not_cacheable() -> None:
    url = _s3().presign_download(BucketClass.EVIDENCE, "evidence/x", filename='inv"oice\r\n.pdf')
    query = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
    assert query["X-Amz-Expires"] == ["60"]
    assert query["response-cache-control"] == ["no-store"]
    assert query["response-content-disposition"] == ['attachment; filename="invoice.pdf"']


# ---------------------------------------------------------------- pipeline (real PostgreSQL)


@pytest.fixture
async def pipeline(services: Any, worker_db: Database) -> dict[str, Any]:
    store, av = MemoryObjectStore(), FakeAntivirus()
    cipher = LocalAesGcmCipher({"k": b"k" * 32}, "k")
    app_files = FileService(store, av, AuditWriter(cipher, services.db))
    worker_files = FileService(store, av, AuditWriter(cipher, worker_db))
    broker = InMemoryBroker(max_deliveries=3)
    runtime = ConsumerRuntime(worker_db, broker)
    await runtime.register(worker_files.scanner_consumer())
    org = await create_org(services)
    return {
        "store": store,
        "av": av,
        "files": app_files,
        "db": services.db,
        "org": org,
        "relay": OutboxRelay(worker_db, broker),
        "broker": broker,
    }


async def _upload(
    p: dict[str, Any], data: bytes, *, declared: str = "application/pdf", size: int | None = None
) -> Any:
    async with p["db"].transaction(RlsContext(Surface.PARTNER, p["org"])) as s:
        row, upload = await p["files"].request_upload(
            s,
            org_id=p["org"],
            user_id=None,
            purpose="ONBOARDING_EVIDENCE",
            content_type=declared,
            size_bytes=size or len(data),
        )
    p["store"].put(BucketClass.UPLOADS_QUARANTINE, upload.key, data)
    async with p["db"].transaction(RlsContext(Surface.PARTNER, p["org"])) as s:
        row = await p["files"].mark_uploaded(s, row.id)
    await p["relay"].publish_batch()
    await p["broker"].drain()
    async with p["db"].transaction(RlsContext(Surface.PARTNER, p["org"])) as s:
        from app.modules.files.models import PartnerFile  # noqa: PLC0415

        return await s.get(PartnerFile, row.id, populate_existing=True)


async def _download(p: dict[str, Any], file_id: Any) -> str:
    async with p["db"].transaction(RlsContext(Surface.PARTNER, p["org"])) as s:
        url: str = await p["files"].download_url(s, file_id)
    return url


@pytest.mark.usefixtures("clean_db")
async def test_clean_file_is_promoted_and_quarantine_emptied(pipeline: dict[str, Any]) -> None:
    row = await _upload(pipeline, PDF)
    assert row.status == FileStatus.CLEAN
    store = pipeline["store"]
    assert await store.head(BucketClass.EVIDENCE, row.storage_key) == len(PDF)
    assert await store.head(BucketClass.UPLOADS_QUARANTINE, row.storage_key) is None
    assert "ttl=60" in await _download(pipeline, row.id)


@pytest.mark.usefixtures("clean_db")
@pytest.mark.parametrize(
    ("data", "declared", "expected"),
    [
        (b"%PDF-1.4 " + EICAR, "application/pdf", FileStatus.INFECTED),
        (b"MZ\x90\x00 an executable renamed to .png", "image/png", FileStatus.REJECTED),
        (PNG, "application/pdf", FileStatus.REJECTED),
    ],
    ids=["eicar", "renamed-executable", "type-mismatch"],
)
async def test_bad_files_are_never_served(
    pipeline: dict[str, Any], data: bytes, declared: str, expected: str
) -> None:
    row = await _upload(pipeline, data, declared=declared)
    assert row.status == expected
    assert pipeline["store"].objects == {}  # deleted from quarantine, never promoted
    with pytest.raises(DomainError) as caught:
        await _download(pipeline, row.id)
    assert caught.value.code is ErrorCode.CONFLICT_STATE


@pytest.mark.usefixtures("clean_db")
async def test_size_mismatch_rejected_at_upload(pipeline: dict[str, Any]) -> None:
    row = await _upload(pipeline, PDF, size=len(PDF) + 10)
    assert row.status == FileStatus.REJECTED
    assert row.rejected_reason == "SIZE_MISMATCH"


@pytest.mark.usefixtures("clean_db")
async def test_scanner_outage_keeps_file_pending_and_unservable(pipeline: dict[str, Any]) -> None:
    pipeline["av"].down = True
    row = await _upload(pipeline, PDF)
    assert row.status == FileStatus.PENDING_SCAN
    assert len(pipeline["broker"].dead_letters["files.scanner"]) == 1  # retried, then parked for replay
    with pytest.raises(DomainError):
        await _download(pipeline, row.id)


@pytest.mark.usefixtures("clean_db")
async def test_upload_request_validation(pipeline: dict[str, Any]) -> None:
    async with pipeline["db"].transaction(RlsContext(Surface.PARTNER, pipeline["org"])) as s:
        for kwargs, code in (
            ({"content_type": "application/x-msdownload", "size_bytes": 10}, ErrorCode.VALIDATION_FAILED),
            (
                {"content_type": "application/pdf", "size_bytes": 11 * 1024 * 1024},
                ErrorCode.PAYLOAD_TOO_LARGE,
            ),
            ({"content_type": "application/pdf", "size_bytes": 0}, ErrorCode.PAYLOAD_TOO_LARGE),
        ):
            with pytest.raises(DomainError) as caught:
                await pipeline["files"].request_upload(
                    s, org_id=pipeline["org"], user_id=None, purpose="ONBOARDING_EVIDENCE", **kwargs
                )
            assert caught.value.code is code


# ---------------------------------------------------------------- clamd adapter (protocol-level fake)


async def _fake_clamd(reply_for: dict[bool, bytes]) -> tuple[asyncio.Server, int]:
    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        assert await reader.readexactly(10) == b"zINSTREAM\0"
        data = b""
        while True:
            (n,) = struct.unpack(">I", await reader.readexactly(4))
            if n == 0:
                break
            data += await reader.readexactly(n)
        writer.write(reply_for[EICAR in data])
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    return server, server.sockets[0].getsockname()[1]


async def test_clamd_adapter_speaks_instream() -> None:
    server, port = await _fake_clamd({True: b"stream: Eicar-Test-Signature FOUND\0", False: b"stream: OK\0"})
    async with server:
        av = ClamdAntivirus("127.0.0.1", port)
        assert (await av.scan(b"x" * 200_000)).clean  # spans several 64 KiB chunks
        verdict = await av.scan(b"head " + EICAR)
        assert not verdict.clean
        assert verdict.signature == "Eicar-Test-Signature"


async def test_clamd_adapter_fails_closed() -> None:
    with pytest.raises(ScanUnavailable):
        await ClamdAntivirus("127.0.0.1", 1, timeout_s=2).scan(b"x")
    server, port = await _fake_clamd({True: b"garbage\0", False: b"INSTREAM size limit exceeded. ERROR\0"})
    async with server:
        with pytest.raises(ScanUnavailable):
            await ClamdAntivirus("127.0.0.1", port).scan(b"x")
