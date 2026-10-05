"""Antivirus port (T-016). Used only for non-ZK uploads; ZK ciphertext cannot be scanned (§8.9)."""

from __future__ import annotations

import asyncio
import struct
from dataclasses import dataclass
from typing import Protocol

EICAR = b"X5O!P%@AP[4\\PZX54(P^)7CC)7}$EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*"
CHUNK = 64 * 1024


@dataclass(frozen=True)
class ScanResult:
    clean: bool
    signature: str | None = None


class ScanUnavailable(Exception):  # noqa: N818
    """The scanner could not give a verdict. The file stays PENDING, never served (design §20)."""


class Antivirus(Protocol):
    async def scan(self, data: bytes) -> ScanResult: ...


class ClamdAntivirus:
    """clamd INSTREAM over TCP: chunks prefixed with a 4-byte big-endian length, then a zero chunk."""

    def __init__(self, host: str, port: int, *, timeout_s: float = 30) -> None:
        self._host, self._port, self._timeout = host, port, timeout_s

    async def scan(self, data: bytes) -> ScanResult:
        try:
            return await asyncio.wait_for(self._scan(data), self._timeout)
        except (OSError, TimeoutError, asyncio.IncompleteReadError) as exc:
            raise ScanUnavailable(str(exc)) from exc

    async def _scan(self, data: bytes) -> ScanResult:
        reader, writer = await asyncio.open_connection(self._host, self._port)
        try:
            writer.write(b"zINSTREAM\0")
            for i in range(0, len(data), CHUNK):
                chunk = data[i : i + CHUNK]
                writer.write(struct.pack(">I", len(chunk)) + chunk)
            writer.write(struct.pack(">I", 0))
            await writer.drain()
            reply = (await reader.readuntil(b"\0")).rstrip(b"\0").decode(errors="replace")
        finally:
            writer.close()
            await writer.wait_closed()
        # "stream: OK" | "stream: <Signature> FOUND" | "INSTREAM size limit exceeded. ERROR"
        if reply.endswith(" OK"):
            return ScanResult(True)
        if reply.endswith(" FOUND"):
            return ScanResult(False, reply.removeprefix("stream: ").removesuffix(" FOUND"))
        raise ScanUnavailable(f"unexpected clamd reply: {reply[:80]}")


class FakeAntivirus:
    """Flags the EICAR test string, like any real engine. ``down`` simulates an outage."""

    def __init__(self) -> None:
        self.down = False

    async def scan(self, data: bytes) -> ScanResult:
        if self.down:
            raise ScanUnavailable("scanner down")
        return ScanResult(False, "Eicar-Test-Signature") if EICAR in data else ScanResult(True)
