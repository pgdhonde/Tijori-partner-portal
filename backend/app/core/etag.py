"""Optimistic concurrency with ETag / If-Match (design §13.1).

The ETag is the row's ``version``. Mutations of versioned resources must send ``If-Match``;
a missing header is 428 PRECONDITION_REQUIRED and a stale one is 409 CONFLICT_VERSION, so two
editors can never silently overwrite each other.
"""

from __future__ import annotations

from app.core.errors import DomainError, ErrorCode


def etag(version: int) -> str:
    return f'"{version}"'


def require_if_match(header: str | None, current_version: int) -> None:
    if not header:
        raise DomainError(ErrorCode.PRECONDITION_REQUIRED)
    candidates = {part.strip().removeprefix("W/") for part in header.split(",")}
    if etag(current_version) not in candidates:
        raise DomainError(ErrorCode.CONFLICT_VERSION)
