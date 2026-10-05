"""Domain events: envelope, schema registry and the transactional outbox (T-012, design §14).

``emit`` inserts into ``outbox_events`` inside the caller's transaction, so an event exists if
and only if the business change it describes committed. Payloads carry IDs and codes only, never
plaintext, secrets or vault data; every event type has a JSON Schema with
``additionalProperties: false``, and a test rejects schemas that declare sensitive field names.
"""

from __future__ import annotations

import functools
import json
import pathlib
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

import orjson
from jsonschema import Draft202012Validator
from jsonschema.exceptions import ValidationError
from sqlalchemy import Integer, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from app.core.clock import utcnow
from app.core.ids import uuid7
from app.core.models_base import Base

SCHEMA_DIR = pathlib.Path(__file__).resolve().parents[1] / "events" / "schemas"


class OutboxEvent(Base):
    __tablename__ = "outbox_events"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    event_type: Mapped[str] = mapped_column(Text)
    event_version: Mapped[int] = mapped_column(Integer, default=1)
    aggregate_type: Mapped[str] = mapped_column(Text)
    aggregate_id: Mapped[uuid.UUID | None]
    aggregate_version: Mapped[int | None]
    org_id: Mapped[uuid.UUID | None]
    family_id: Mapped[uuid.UUID | None]
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    occurred_at: Mapped[datetime]
    published_at: Mapped[datetime | None]
    publish_attempts: Mapped[int] = mapped_column(Integer, default=0)


@dataclass(frozen=True)
class Event:
    """The wire envelope (design §14.1)."""

    id: uuid.UUID
    type: str
    version: int
    occurred_at: datetime
    aggregate_type: str
    aggregate_id: uuid.UUID | None
    aggregate_version: int | None
    org_id: uuid.UUID | None
    family_id: uuid.UUID | None
    data: dict[str, Any] = field(default_factory=dict)
    producer: str = "partner"

    def to_bytes(self) -> bytes:
        return orjson.dumps(
            {
                "id": str(self.id),
                "type": self.type,
                "version": self.version,
                "occurred_at": self.occurred_at.isoformat(),
                "producer": self.producer,
                "org_id": str(self.org_id) if self.org_id else None,
                "family_id": str(self.family_id) if self.family_id else None,
                "aggregate": {
                    "type": self.aggregate_type,
                    "id": str(self.aggregate_id) if self.aggregate_id else None,
                    "version": self.aggregate_version,
                },
                "data": self.data,
            }
        )

    @classmethod
    def from_bytes(cls, body: bytes) -> Event:
        raw = orjson.loads(body)
        agg = raw["aggregate"]
        return cls(
            id=uuid.UUID(raw["id"]),
            type=raw["type"],
            version=int(raw["version"]),
            occurred_at=datetime.fromisoformat(raw["occurred_at"]),
            aggregate_type=agg["type"],
            aggregate_id=uuid.UUID(agg["id"]) if agg["id"] else None,
            aggregate_version=agg["version"],
            org_id=uuid.UUID(raw["org_id"]) if raw["org_id"] else None,
            family_id=uuid.UUID(raw["family_id"]) if raw["family_id"] else None,
            data=raw["data"],
            producer=raw.get("producer", "partner"),
        )

    @classmethod
    def from_row(cls, row: OutboxEvent) -> Event:
        return cls(
            row.id,
            row.event_type,
            row.event_version,
            row.occurred_at,
            row.aggregate_type,
            row.aggregate_id,
            row.aggregate_version,
            row.org_id,
            row.family_id,
            row.payload,
        )


class EventSchemaError(ValueError):
    pass


@functools.cache
def _validator(event_type: str, version: int) -> Draft202012Validator:
    path = SCHEMA_DIR / f"{event_type}.v{version}.json"
    if not path.exists():
        raise EventSchemaError(f"no schema for {event_type} v{version}")
    schema = json.loads(path.read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema)


def validate(event_type: str, version: int, data: dict[str, Any]) -> None:
    try:
        _validator(event_type, version).validate(data)
    except ValidationError as exc:
        raise EventSchemaError(f"{event_type} v{version}: {exc.message}") from exc


def known_schemas() -> list[pathlib.Path]:
    return sorted(SCHEMA_DIR.glob("*.json"))


async def emit(
    session: AsyncSession,
    event_type: str,
    *,
    aggregate_type: str,
    aggregate_id: uuid.UUID | None,
    data: dict[str, Any],
    org_id: uuid.UUID | None = None,
    family_id: uuid.UUID | None = None,
    aggregate_version: int | None = None,
    version: int = 1,
) -> uuid.UUID:
    """Record an event in the caller's transaction. Invalid payloads raise before anything is written."""
    validate(event_type, version, data)
    event_id = uuid7()
    session.add(
        OutboxEvent(
            id=event_id,
            event_type=event_type,
            event_version=version,
            aggregate_type=aggregate_type,
            aggregate_id=aggregate_id,
            aggregate_version=aggregate_version,
            org_id=org_id,
            family_id=family_id,
            payload=data,
            occurred_at=utcnow(),
        )
    )
    return event_id
