"""Audit writer (T-013, REQ-AUD-001–004, design §17.1).

* ``record`` writes in the caller's transaction, so the audit row commits or rolls back with the
  business change it describes.
* ``record_denial`` writes in its own short transaction, so a denial is kept even though the
  request's own transaction is rolled back.
* ``details`` is redacted; IPs are stored as a prefix plus a KMS-encrypted full value; user
  agents are hashed. Each row carries ``row_hash`` for the seal chain (T-127).
"""

from __future__ import annotations

import hashlib
import ipaddress
import uuid
from dataclasses import dataclass, field
from typing import Any

import orjson
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit.models import AuditEvent
from app.core import telemetry
from app.core.clock import utcnow
from app.core.config import Surface
from app.core.db import Database, RlsContext
from app.core.ids import uuid7
from app.core.kms import FieldCipher
from app.core.logging import get_logger
from app.core.redaction import scrub

log = get_logger(__name__)
MAX_DETAILS_BYTES = 4096


class Result:
    ALLOWED = "ALLOWED"
    DENIED = "DENIED"
    FAILED = "FAILED"


class ActorType:
    PARTNER_USER = "PARTNER_USER"
    CUSTOMER = "CUSTOMER"
    ADMIN = "ADMIN"
    SYSTEM = "SYSTEM"
    ANONYMOUS = "ANONYMOUS"


@dataclass(frozen=True)
class RequestMeta:
    """Per-request network metadata. Built once from the HTTP request."""

    request_id: str | None = None
    ip: str | None = None
    user_agent: str | None = None


@dataclass(frozen=True)
class AuditEntry:
    event_type: str
    action: str
    result: str
    actor_type: str
    actor_id: uuid.UUID | None = None
    org_id: uuid.UUID | None = None
    actor_roles: tuple[str, ...] | None = None
    family_id: uuid.UUID | None = None
    object_type: str | None = None
    object_id: uuid.UUID | None = None
    purpose_code: str | None = None
    permission_id: uuid.UUID | None = None
    session_id: uuid.UUID | None = None
    device_id: uuid.UUID | None = None
    risk_score: int | None = None
    reason_code: str | None = None
    details: dict[str, Any] = field(default_factory=dict)


def ip_prefix(ip: str | None) -> str | None:
    if not ip:
        return None
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return None
    bits = 24 if addr.version == 4 else 48
    return str(ipaddress.ip_network(f"{addr}/{bits}", strict=False))


class AuditWriter:
    def __init__(self, cipher: FieldCipher, database: Database) -> None:
        self._cipher = cipher
        self._db = database

    def _build(self, entry: AuditEntry, meta: RequestMeta) -> AuditEvent:
        details = scrub(entry.details) if entry.details else None
        if details is not None and len(orjson.dumps(details)) > MAX_DETAILS_BYTES:
            details = {"truncated": True}
        event_id, occurred_at = uuid7(), utcnow()
        ua_hash = hashlib.sha256(meta.user_agent.encode()).digest() if meta.user_agent else None
        ip_enc = (
            self._cipher.encrypt(meta.ip.encode(), context=f"audit-ip:{event_id}".encode())
            if meta.ip
            else None
        )
        row = AuditEvent(
            id=event_id,
            occurred_at=occurred_at,
            event_type=entry.event_type,
            actor_type=entry.actor_type,
            actor_id=entry.actor_id,
            org_id=entry.org_id,
            actor_roles=list(entry.actor_roles) if entry.actor_roles is not None else None,
            family_id=entry.family_id,
            object_type=entry.object_type,
            object_id=entry.object_id,
            action=entry.action,
            purpose_code=entry.purpose_code,
            permission_id=entry.permission_id,
            session_id=entry.session_id,
            device_id=entry.device_id,
            ip_prefix=ip_prefix(meta.ip),
            ip_enc=ip_enc,
            ua_hash=ua_hash,
            risk_score=entry.risk_score,
            result=entry.result,
            reason_code=entry.reason_code,
            request_id=meta.request_id,
            details=details,
        )
        row.row_hash = _row_hash(row)
        return row

    async def record(self, session: AsyncSession, entry: AuditEntry, meta: RequestMeta) -> uuid.UUID:
        row = self._build(entry, meta)
        session.add(row)
        try:
            await session.flush()
        except Exception:
            # The caller's transaction rolls back, so the action fails with its audit (fail closed).
            telemetry.instruments.audit_write_failures.add(1, {"event_type": entry.event_type})
            raise
        return row.id

    async def record_denial(
        self, entry: AuditEntry, meta: RequestMeta, surface: Surface = Surface.PARTNER
    ) -> None:
        """Separate transaction; never raises (a failure is logged and counted, design §17.1)."""
        try:
            async with self._db.transaction(RlsContext(surface, entry.org_id)) as session:
                session.add(self._build(entry, meta))
        except Exception:
            log.exception("audit_write_failed", event_type=entry.event_type)
            telemetry.instruments.audit_write_failures.add(1, {"event_type": entry.event_type})


def _row_hash(row: AuditEvent) -> bytes:
    canonical = {
        "id": str(row.id),
        "occurred_at": row.occurred_at.isoformat(),
        "event_type": row.event_type,
        "actor_type": row.actor_type,
        "actor_id": str(row.actor_id) if row.actor_id else None,
        "org_id": str(row.org_id) if row.org_id else None,
        "family_id": str(row.family_id) if row.family_id else None,
        "object": [row.object_type, str(row.object_id) if row.object_id else None],
        "action": row.action,
        "purpose_code": row.purpose_code,
        "permission_id": str(row.permission_id) if row.permission_id else None,
        "session_id": str(row.session_id) if row.session_id else None,
        "result": row.result,
        "reason_code": row.reason_code,
        "request_id": row.request_id,
        "details": row.details,
    }
    return hashlib.sha256(orjson.dumps(canonical, option=orjson.OPT_SORT_KEYS)).digest()
