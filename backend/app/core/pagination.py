"""Keyset pagination with signed, filter-bound cursors (T-009, REQ-FAM-003, ADR-11).

A cursor encodes the sort values and ID of the last row returned, plus a hash of the active
filters. It is HMAC-signed, so a client cannot forge a position, and reusing a cursor with
different filters is rejected rather than silently returning a mixed page.

Sorting is on a whitelisted column plus ``id`` as tie-breaker, which makes every page stable
even when many rows share a sort value.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import orjson
from sqlalchemy import ColumnElement, Select, and_, or_
from sqlalchemy.orm import InstrumentedAttribute

from app.core.errors import DomainError, ErrorCode

DEFAULT_LIMIT = 25
MAX_LIMIT = 100
_VERSION = 1


@dataclass(frozen=True)
class SortSpec:
    """A whitelisted sort: public name -> column, with direction."""

    name: str
    column: InstrumentedAttribute[Any]
    descending: bool = False


@dataclass(frozen=True)
class Page[T]:
    items: list[T]
    next_cursor: str | None

    @property
    def has_more(self) -> bool:
        return self.next_cursor is not None

    def envelope(self, data: list[Any]) -> dict[str, Any]:
        return {"data": data, "page": {"next_cursor": self.next_cursor, "has_more": self.has_more}}


_INT64 = (-(2**63), 2**63 - 1)


def _encode_value(value: Any) -> Any:
    """Sort values come from database columns: str, bool, 64-bit int, float, datetime, UUID."""
    if isinstance(value, int) and not isinstance(value, bool) and not _INT64[0] <= value <= _INT64[1]:
        raise ValueError("sort value outside the bigint range")
    if isinstance(value, datetime):
        return {"t": "dt", "v": value.isoformat()}
    if isinstance(value, uuid.UUID):
        return {"t": "uuid", "v": str(value)}
    return value


def _decode_value(value: Any) -> Any:
    if isinstance(value, dict) and value.get("t") == "dt":
        return datetime.fromisoformat(value["v"])
    if isinstance(value, dict) and value.get("t") == "uuid":
        return uuid.UUID(value["v"])
    return value


def filter_hash(filters: dict[str, Any]) -> str:
    canonical = orjson.dumps(
        {k: v for k, v in filters.items() if v is not None}, option=orjson.OPT_SORT_KEYS, default=str
    )
    return hashlib.sha256(canonical).hexdigest()[:16]


class CursorCodec:
    """Signs with the first key; verifies with any key, so the HMAC key can rotate."""

    def __init__(self, keys: list[bytes]) -> None:
        if not keys or any(len(k) < 32 for k in keys):
            raise ValueError("cursor keys must be at least 32 bytes")
        self._keys = keys

    def encode(self, *, sort: str, value: Any, last_id: uuid.UUID, filters: dict[str, Any]) -> str:
        payload = orjson.dumps(
            {
                "v": _VERSION,
                "s": sort,
                "k": _encode_value(value),
                "i": str(last_id),
                "f": filter_hash(filters),
            }
        )
        mac = hmac.new(self._keys[0], payload, hashlib.sha256).digest()[:16]
        return base64.urlsafe_b64encode(mac + payload).rstrip(b"=").decode()

    def decode(self, cursor: str, *, sort: str, filters: dict[str, Any]) -> tuple[Any, uuid.UUID]:
        try:
            raw = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4))
            mac, payload = raw[:16], raw[16:]
            if not any(
                hmac.compare_digest(mac, hmac.new(k, payload, hashlib.sha256).digest()[:16])
                for k in self._keys
            ):
                raise ValueError("bad signature")
            data = orjson.loads(payload)
            if data["v"] != _VERSION or data["s"] != sort or data["f"] != filter_hash(filters):
                raise ValueError("cursor does not match this query")
            return _decode_value(data["k"]), uuid.UUID(data["i"])
        except (ValueError, KeyError, TypeError, orjson.JSONDecodeError) as exc:
            raise DomainError(ErrorCode.INVALID_CURSOR) from exc


def clamp_limit(limit: int | None) -> int:
    if limit is None:
        return DEFAULT_LIMIT
    return max(1, min(MAX_LIMIT, limit))


def apply_keyset(
    query: Select[Any],
    *,
    sort: SortSpec,
    id_column: InstrumentedAttribute[Any],
    after: tuple[Any, uuid.UUID] | None,
    limit: int,
) -> Select[Any]:
    """Order by (sort column, id) and continue strictly after the cursor position.

    Fetches ``limit + 1`` rows; the caller uses the extra row only to know whether more exist.
    """
    col, id_col = sort.column, id_column
    if after is not None:
        value, last_id = after
        position: ColumnElement[bool]
        if sort.descending:
            position = or_(col < value, and_(col == value, id_col < last_id))
        else:
            position = or_(col > value, and_(col == value, id_col > last_id))
        query = query.where(position)
    order = (col.desc(), id_col.desc()) if sort.descending else (col.asc(), id_col.asc())
    return query.order_by(*order).limit(limit + 1)


def build_page[T](
    rows: list[T],
    *,
    limit: int,
    codec: CursorCodec,
    sort: SortSpec,
    sort_value: Any,
    row_id: Any,
    filters: dict[str, Any],
) -> Page[T]:
    """``sort_value``/``row_id`` are callables extracting the sort value and ID from a row."""
    has_more = len(rows) > limit
    items = rows[:limit]
    cursor = None
    if has_more and items:
        last = items[-1]
        cursor = codec.encode(sort=sort.name, value=sort_value(last), last_id=row_id(last), filters=filters)
    return Page(items, cursor)


def resolve_sort(requested: str | None, allowed: dict[str, SortSpec], default: str) -> SortSpec:
    """``?sort=-last_interaction_at`` -> SortSpec. Unknown sorts are a validation error."""
    name = requested or default
    spec = allowed.get(name.lstrip("-"))
    if spec is None:
        raise DomainError(ErrorCode.VALIDATION_FAILED)
    return SortSpec(name, spec.column, descending=name.startswith("-"))
