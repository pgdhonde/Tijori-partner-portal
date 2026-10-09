"""Audit seals: a hash chain over the audit trail (T-127; REQ-AUD-005, design §17.1).

Every five minutes the seal job takes the next window of ``partner_audit_events`` (all
organisations), recomputes each row's canonical hash, and builds a Merkle root over them in
``(occurred_at, id)`` order. The seal is

    seal_hash = SHA-256("tj-audit-seal-v1" ‖ seq ‖ window_start ‖ window_end ‖ row_count ‖ root ‖ prev_hash)

chained to the previous seal, stored in ``partner_audit_seals`` and written to the WORM bucket
under Object Lock (COMPLIANCE mode, retained for the audit retention period). Changing,
deleting or inserting a sealed row changes that window's root; changing a seal breaks every
later ``prev_hash``; and the WORM copies cannot be altered even by an administrator.

Windows end ``SEAL_LAG`` before now, so transactions still in flight when the window closes
have committed before it is hashed. The verifier recomputes every seal from the rows and the
chain, records the result, and counts mismatches in ``audit_seal_failures_total``.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit.models import AuditEvent, AuditSeal
from app.audit.writer import _row_hash
from app.core import telemetry
from app.core.clock import utcnow
from app.core.consumer import Consumer
from app.core.db import use_system
from app.core.events import Event
from app.core.logging import get_logger
from app.core.storage import BucketClass, ObjectStore

log = get_logger(__name__)
SEAL_JOB = "audit.seal"
VERIFY_JOB = "audit.verify_seals"
WINDOW = timedelta(minutes=5)
SEAL_LAG = timedelta(minutes=2)
MAX_WINDOWS_PER_RUN = 48  # catch up at most four hours per run
GENESIS = b"\x00" * 32
EPOCH = datetime.fromisoformat("2026-01-01T00:00:00+00:00")
WORM_RETENTION = timedelta(days=2922)  # 8 years (REQ-AUD-008)


def merkle_root(leaves: list[bytes]) -> bytes:
    """Binary Merkle tree with domain-separated leaves and nodes; odd nodes are promoted."""
    if not leaves:
        return hashlib.sha256(b"tj-audit-empty").digest()
    level = [hashlib.sha256(b"\x00" + leaf).digest() for leaf in leaves]
    while len(level) > 1:
        nxt = [
            hashlib.sha256(b"\x01" + level[i] + level[i + 1]).digest() for i in range(0, len(level) - 1, 2)
        ]
        if len(level) % 2:
            nxt.append(level[-1])
        level = nxt
    return level[0]


def seal_hash(  # noqa: PLR0917 - the seal's fields, in their hashed order
    seq: int, start: datetime, end: datetime, count: int, root: bytes, prev: bytes
) -> bytes:
    material = f"tj-audit-seal-v1|{seq}|{start.isoformat()}|{end.isoformat()}|{count}|".encode()
    return hashlib.sha256(material + root + prev).digest()


@dataclass(frozen=True)
class WindowDigest:
    count: int
    root: bytes
    tampered_rows: int  # rows whose stored row_hash no longer matches their content


async def digest_window(s: AsyncSession, start: datetime, end: datetime) -> WindowDigest:
    rows = (
        await s.execute(
            select(AuditEvent)
            .where(AuditEvent.occurred_at >= start, AuditEvent.occurred_at < end)
            .order_by(AuditEvent.occurred_at, AuditEvent.id)
        )
    ).scalars()
    leaves: list[bytes] = []
    tampered = 0
    for row in rows:
        recomputed = _row_hash(row)  # from the content, not the stored hash
        tampered += recomputed != row.row_hash
        leaves.append(recomputed)
    return WindowDigest(len(leaves), merkle_root(leaves), tampered)


class AuditSealer:
    def __init__(self, store: ObjectStore) -> None:
        self.store = store

    async def seal_due(self, s: AsyncSession, now: datetime | None = None) -> int:
        """Seal every complete window up to ``now - SEAL_LAG``. Returns how many were sealed."""
        await use_system(s)
        now = now or utcnow()
        last = (
            await s.execute(select(AuditSeal).order_by(AuditSeal.seq.desc()).limit(1))
        ).scalar_one_or_none()
        start = last.window_end if last else EPOCH
        prev, seq = (last.seal_hash, last.seq) if last else (GENESIS, 0)
        if last is None:  # the first seal starts at the first event's window, not at EPOCH
            first = (
                await s.execute(select(AuditEvent.occurred_at).order_by(AuditEvent.occurred_at).limit(1))
            ).scalar()
            if first is None:
                return 0
            start = EPOCH + ((first - EPOCH) // WINDOW) * WINDOW
        sealed = 0
        while start + WINDOW <= now - SEAL_LAG and sealed < MAX_WINDOWS_PER_RUN:
            end = start + WINDOW
            digest = await digest_window(s, start, end)
            seq += 1
            this = seal_hash(seq, start, end, digest.count, digest.root, prev)
            key = f"audit-seals/{start:%Y/%m/%d}/{seq:012d}.json"
            s.add(
                AuditSeal(
                    seq=seq,
                    window_start=start,
                    window_end=end,
                    row_count=digest.count,
                    merkle_root=digest.root,
                    prev_hash=prev,
                    seal_hash=this,
                    created_at=utcnow(),
                )
            )
            await s.flush()
            await self.store.write(
                BucketClass.AUDIT_WORM,
                key,
                json.dumps(
                    {
                        "seq": seq,
                        "window_start": start.isoformat(),
                        "window_end": end.isoformat(),
                        "row_count": digest.count,
                        "merkle_root": digest.root.hex(),
                        "prev_hash": prev.hex(),
                        "seal_hash": this.hex(),
                    },
                    sort_keys=True,
                ).encode(),
                content_type="application/json",
                retain_until=end + WORM_RETENTION,
            )
            await s.execute(
                AuditSeal.__table__.update().where(AuditSeal.seq == seq).values(worm_key=key)  # type: ignore[attr-defined]
            )
            prev, start = this, end
            sealed += 1
        return sealed

    async def verify(self, s: AsyncSession, *, since_seq: int = 0) -> list[int]:
        """Recompute every seal from its rows and the chain. Returns the seqs that do not match."""
        await use_system(s)
        bad: list[int] = []
        prev = GENESIS
        seals = (
            await s.execute(select(AuditSeal).where(AuditSeal.seq > since_seq).order_by(AuditSeal.seq))
        ).scalars()
        first = True
        for seal in seals:
            if first and since_seq:
                prev = seal.prev_hash  # trust the chain up to the starting point
            first = False
            digest = await digest_window(s, seal.window_start, seal.window_end)
            expected = seal_hash(
                seal.seq, seal.window_start, seal.window_end, digest.count, digest.root, prev
            )
            ok = (
                digest.tampered_rows == 0
                and digest.count == seal.row_count
                and digest.root == seal.merkle_root
                and seal.prev_hash == prev
                and expected == seal.seal_hash
            )
            if not ok:
                bad.append(seal.seq)
                telemetry.instruments.audit_seal_failures.add(1)
                log.error("audit_seal_mismatch", seq=seal.seq, window_start=seal.window_start.isoformat())
            else:
                await s.execute(
                    AuditSeal.__table__.update().where(AuditSeal.seq == seal.seq).values(verified_at=utcnow())  # type: ignore[attr-defined]
                )
            prev = seal.seal_hash
        return bad

    def consumer(self) -> Consumer:
        async def handle(event: Event, s: AsyncSession) -> None:
            job = event.data.get("job")
            if job == SEAL_JOB:
                await self.seal_due(s)
            elif job == VERIFY_JOB:
                await self.verify(s)

        return Consumer("audit.seals", "system.job.due", handle)
