"""T-005: redaction of logs and audit details (PRIN-10, REQ-AUD-003, REQ-OBS-002)."""

from __future__ import annotations

import io
import logging
from collections.abc import Iterator

import orjson
import pytest
import structlog
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from app.core import redaction
from app.core.logging import configure_logging, get_logger


@pytest.mark.parametrize(
    ("text", "secret"),
    [
        ("token eyJhbGciOiJFUzI1NiJ9.eyJzdWIiOiJ4In0.c2lnbmF0dXJl here", "eyJhbGciOiJFUzI1NiJ9"),
        ("Authorization: Bearer abcdef0123456789xyz", "abcdef0123456789xyz"),
        ("contact asha.rao@firm.in please", "asha.rao@firm.in"),
        ("PAN ABCDE1234F on file", "ABCDE1234F"),
        ("aadhaar 2345 6789 0123", "2345 6789 0123"),
        ("call +919876543210", "9876543210"),
        ("login failed password=hunter2", "hunter2"),
        ("otp: 123456", "123456"),
        ("blob " + "A" * 80, "A" * 80),
    ],
)
def test_value_patterns_are_masked(text: str, secret: str) -> None:
    assert secret not in redaction.scrub_text(text)


@pytest.mark.parametrize(
    "key",
    [
        "password",
        "new_password",
        "totp_secret",
        "refresh_token",
        "private_key",
        "Authorization",
        "recovery_codes",
        "wrapped_dek",
        "code",
        "pan",
        "dek",
        "content",
        "email",
        "account_number",
    ],
)
def test_sensitive_keys_fully_redacted(key: str) -> None:
    assert redaction.scrub({key: "anything-at-all"}) == {key: redaction.REDACTED}


def test_nested_structures_and_bytes() -> None:
    data = {"outer": [{"password": "x"}, ("ok", b"raw-bytes")], "count": 3}
    assert redaction.scrub(data) == {
        "outer": [{"password": redaction.REDACTED}, ["ok", redaction.REDACTED]],
        "count": 3,
    }


def test_non_sensitive_values_kept() -> None:
    data = {"org_id": "org_01J9Z3", "status": 403, "route": "/api/v1/partner/families/{id}"}
    assert redaction.scrub(data) == data


def test_depth_limit() -> None:
    deep: dict[str, object] = {}
    node = deep
    for _ in range(20):
        child: dict[str, object] = {}
        node["n"] = child
        node = child
    node["password"] = "x"
    assert "x" not in orjson.dumps(redaction.scrub(deep)).decode()


@pytest.fixture
def captured_logs() -> Iterator[io.StringIO]:
    configure_logging(json=True)
    stream = io.StringIO()
    handler = logging.getLogger().handlers[0]
    assert isinstance(handler, logging.StreamHandler)
    original = handler.setStream(stream)
    yield stream
    handler.setStream(original)
    structlog.contextvars.clear_contextvars()


_secret = st.text(alphabet="abcdefghijklmnopqrstuvwxyz0123456789", min_size=12, max_size=24)


# The test clears the captured stream itself on every example.
@settings(max_examples=50, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(secret=_secret, key=st.sampled_from(["password", "otp", "refresh_token", "private_key", "dek"]))
def test_property_secrets_never_reach_log_output(captured_logs: io.StringIO, secret: str, key: str) -> None:
    log = get_logger("test")
    log.info("login_attempt", **{key: secret, "org": "org_1"})
    log.info("free text", detail=f"{key}={secret}")
    try:
        raise ValueError(f"boom {key}={secret}")
    except ValueError:
        log.exception("failed")
    output = captured_logs.getvalue()
    assert secret not in output
    captured_logs.truncate(0)
    captured_logs.seek(0)


def test_log_lines_are_json_with_request_context(captured_logs: io.StringIO) -> None:
    structlog.contextvars.bind_contextvars(request_id="req_abc")
    get_logger("test").info("hello", status=200)
    line = orjson.loads(captured_logs.getvalue().splitlines()[-1])
    assert line["event"] == "hello"
    assert line["request_id"] == "req_abc"
    assert line["status"] == 200
    assert line["level"] == "info"


def test_stdlib_loggers_are_redacted_too(captured_logs: io.StringIO) -> None:
    logging.getLogger("some.library").warning("connect failed password=sw0rdfish99")
    assert "sw0rdfish99" not in captured_logs.getvalue()
