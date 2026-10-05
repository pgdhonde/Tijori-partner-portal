"""T-009: keyset pagination against real PostgreSQL."""

from __future__ import annotations

import base64
import uuid
from datetime import timedelta
from typing import Any

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from sqlalchemy import select

from app.bootstrap import Services
from app.core.clock import utcnow
from app.core.errors import DomainError, ErrorCode
from app.core.pagination import (
    MAX_LIMIT,
    CursorCodec,
    SortSpec,
    apply_keyset,
    build_page,
    clamp_limit,
    resolve_sort,
)
from app.modules.families.models import FamilyLink
from tests.support.factories import create_link, create_org

KEY = b"k" * 32
SORTS = {"created_at": SortSpec("created_at", FamilyLink.created_at)}


async def _walk(services: Services, org: uuid.UUID, *, sort_name: str, limit: int) -> list[uuid.UUID]:
    from app.core.config import Surface  # noqa: PLC0415
    from app.core.db import RlsContext  # noqa: PLC0415

    codec = CursorCodec([KEY])
    sort = resolve_sort(sort_name, SORTS, "created_at")
    seen: list[uuid.UUID] = []
    cursor: str | None = None
    while True:
        after = codec.decode(cursor, sort=sort.name, filters={}) if cursor else None
        async with services.db.transaction(RlsContext(Surface.PARTNER, org)) as s:
            q = apply_keyset(select(FamilyLink), sort=sort, id_column=FamilyLink.id, after=after, limit=limit)
            rows = list((await s.execute(q)).scalars())
        page = build_page(
            rows,
            limit=limit,
            codec=codec,
            sort=sort,
            sort_value=lambda r: r.created_at,
            row_id=lambda r: r.id,
            filters={},
        )
        seen += [r.id for r in page.items]
        if not page.has_more:
            return seen
        cursor = page.next_cursor


@pytest.mark.usefixtures("clean_db")
@pytest.mark.parametrize("sort_name", ["created_at", "-created_at"])
async def test_pages_cover_every_row_exactly_once_with_duplicate_sort_keys(
    services: Services, sort_name: str
) -> None:
    from sqlalchemy import text  # noqa: PLC0415

    from app.core.config import Surface  # noqa: PLC0415
    from app.core.db import RlsContext  # noqa: PLC0415

    org = await create_org(services)
    ids = [await create_link(services, org) for _ in range(23)]
    # Force many identical sort values, the case naive OFFSET or value-only cursors get wrong.
    async with services.db.transaction(RlsContext(Surface.PARTNER, org)) as s:
        base = utcnow()
        for i, link in enumerate(ids):
            await s.execute(
                text("UPDATE partner_family_links SET created_at = :t WHERE id = :id"),
                {"t": base + timedelta(seconds=i // 5), "id": link},
            )
    for limit in (1, 4, 5, 25):
        walked = await _walk(services, org, sort_name=sort_name, limit=limit)
        assert sorted(walked) == sorted(ids), limit
        assert len(walked) == len(set(walked))


def test_tampered_cursor_rejected() -> None:
    codec = CursorCodec([KEY])
    cursor = codec.encode(
        sort="created_at", value=utcnow(), last_id=uuid.uuid4(), filters={"status": "ACTIVE"}
    )
    raw = bytearray(base64.urlsafe_b64decode(cursor + "=="))
    raw[-3] ^= 1
    forged = base64.urlsafe_b64encode(bytes(raw)).rstrip(b"=").decode()
    for bad in (forged, "not-a-cursor", ""):
        with pytest.raises(DomainError) as caught:
            codec.decode(bad, sort="created_at", filters={"status": "ACTIVE"})
        assert caught.value.code is ErrorCode.INVALID_CURSOR


def test_cursor_bound_to_filters_and_sort() -> None:
    codec = CursorCodec([KEY])
    cursor = codec.encode(sort="created_at", value=1, last_id=uuid.uuid4(), filters={"branch": "b1"})
    for kwargs in (
        {"sort": "created_at", "filters": {"branch": "b2"}},
        {"sort": "-created_at", "filters": {"branch": "b1"}},
    ):
        with pytest.raises(DomainError):
            codec.decode(cursor, **kwargs)  # type: ignore[arg-type]
    assert codec.decode(cursor, sort="created_at", filters={"branch": "b1"})[0] == 1


def test_key_rotation_accepts_old_cursors() -> None:
    old, new = b"o" * 32, b"n" * 32
    cursor = CursorCodec([old]).encode(sort="s", value="x", last_id=uuid.uuid4(), filters={})
    assert CursorCodec([new, old]).decode(cursor, sort="s", filters={})[0] == "x"
    with pytest.raises(DomainError):
        CursorCodec([new]).decode(cursor, sort="s", filters={})


@settings(max_examples=60, suppress_health_check=[HealthCheck.too_slow])
@given(
    value=st.one_of(
        st.integers(min_value=-(2**63), max_value=2**63 - 1),
        st.text(max_size=20),
        st.datetimes(timezones=st.just(utcnow().tzinfo)),
    ),
    filters=st.dictionaries(st.text(min_size=1, max_size=5), st.text(max_size=5), max_size=3),
)
def test_property_roundtrip(value: Any, filters: dict[str, str]) -> None:
    codec = CursorCodec([KEY])
    last = uuid.uuid4()
    decoded, decoded_id = codec.decode(
        codec.encode(sort="s", value=value, last_id=last, filters=filters), sort="s", filters=filters
    )
    assert decoded == value
    assert decoded_id == last


def test_out_of_range_sort_value_rejected() -> None:
    with pytest.raises(ValueError, match="bigint"):
        CursorCodec([KEY]).encode(sort="s", value=2**64, last_id=uuid.uuid4(), filters={})


def test_limits_and_sort_whitelist() -> None:
    assert clamp_limit(None) == 25
    assert clamp_limit(0) == 1
    assert clamp_limit(10_000) == MAX_LIMIT
    with pytest.raises(DomainError):
        resolve_sort("password_hash", SORTS, "created_at")
    assert resolve_sort("-created_at", SORTS, "created_at").descending
