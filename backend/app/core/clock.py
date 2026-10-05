"""Single source of 'now' for the application (UTC, timezone-aware).

Security decisions (session idle timeout, token expiry, grant windows) compare against this
clock; tests move it with ``time-machine``.
"""

from __future__ import annotations

from datetime import UTC, datetime


def utcnow() -> datetime:
    return datetime.now(UTC)
