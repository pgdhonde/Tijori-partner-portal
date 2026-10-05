"""PII and secret redaction for logs, audit details and error reports (T-005, PRIN-10, REQ-AUD-003).

Two layers:
1. Keys: values under sensitive keys are replaced entirely, whatever they contain.
2. Values: free text is scanned for sensitive patterns, which are masked in place.

Redaction is the default for everything that leaves the process as a log line or audit detail.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

REDACTED = "[REDACTED]"
MAX_DEPTH = 8

# Any key containing one of these substrings (case-insensitive) is fully redacted.
_KEY_SUBSTRINGS = (
    "password",
    "passwd",
    "secret",
    "token",
    "private",
    "authorization",
    "cookie",
    "aadhaar",
    "recovery",
    "ciphertext",
    "wrapped",
    "otp",
    "credential",
    "signature",
    "account_no",
    "account_number",
)
# Keys that are sensitive only as an exact name (substring matching would be too broad).
_EXACT_KEYS = frozenset(
    {"code", "pan", "gstin", "dek", "content", "body", "plaintext", "pin", "cvv", "ip", "email", "phone"}
)

_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]*")),
    ("bearer", re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]{8,}")),
    ("email", re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")),
    ("pan", re.compile(r"\b[A-Z]{5}[0-9]{4}[A-Z]\b")),
    ("aadhaar", re.compile(r"\b[2-9][0-9]{3}[ -]?[0-9]{4}[ -]?[0-9]{4}\b")),
    ("phone", re.compile(r"\+?\b(?:91[ -]?)?[6-9][0-9]{9}\b|\+[1-9][0-9]{9,14}\b")),
    # key=value / key: value where the key merely *contains* a sensitive word (refresh_token=, private_key:).
    (
        "kv_secret",
        re.compile(
            r"(?i)\b[\w-]*(?:password|passwd|secret|token|otp|code|private|dek|key|pin)[\w-]*\s*[=:]\s*\S+"
        ),
    ),
    ("blob", re.compile(r"[A-Za-z0-9+/_-]{64,}={0,2}")),
)


def _is_sensitive_key(key: str) -> bool:
    lowered = key.lower()
    return lowered in _EXACT_KEYS or any(s in lowered for s in _KEY_SUBSTRINGS)


def scrub_text(text: str) -> str:
    for kind, pattern in _PATTERNS:
        text = pattern.sub(f"[REDACTED:{kind}]", text)
    return text


def scrub(value: Any, _depth: int = 0) -> Any:
    """Return a redacted copy of ``value`` (dicts, lists, tuples and strings are traversed)."""
    if _depth > MAX_DEPTH:
        return REDACTED
    if isinstance(value, str):
        return scrub_text(value)
    if isinstance(value, Mapping):
        return {
            str(k): (REDACTED if _is_sensitive_key(str(k)) else scrub(v, _depth + 1))
            for k, v in value.items()
        }
    if isinstance(value, list | tuple | set | frozenset):
        return [scrub(v, _depth + 1) for v in value]
    if isinstance(value, bytes | bytearray | memoryview):
        return REDACTED
    return value


# Keys structlog itself adds; these are never sensitive and must stay intact.
_STRUCTLOG_KEYS = frozenset({"event", "level", "timestamp", "logger", "request_id", "trace_id", "route"})


def structlog_processor(_logger: Any, _method: str, event_dict: dict[str, Any]) -> dict[str, Any]:
    """structlog processor: redact every field, including rendered exceptions."""
    out: dict[str, Any] = {}
    for key, val in event_dict.items():
        if key in _STRUCTLOG_KEYS:
            out[key] = scrub_text(val) if isinstance(val, str) and key == "event" else val
        elif _is_sensitive_key(key):
            out[key] = REDACTED
        else:
            out[key] = scrub(val)
    return out
