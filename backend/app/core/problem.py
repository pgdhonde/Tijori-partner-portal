"""RFC 9457 problem+json responses (T-004, T-008)."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import orjson
from starlette.responses import Response

from app.core.errors import ErrorCode, FieldError

PROBLEM_CONTENT_TYPE = "application/problem+json"
ERROR_DOCS_BASE = "https://docs.tijori.ai/errors/"


def problem_body(
    code: ErrorCode, request_id: str | None, errors: Sequence[FieldError] = ()
) -> dict[str, Any]:
    return {
        "type": f"{ERROR_DOCS_BASE}{code.name}",
        "title": code.title,
        "status": code.status,
        "code": code.name,
        "request_id": request_id,
        "errors": [{"field": e.field, "code": e.code, "message": e.message} for e in errors],
    }


def problem_response(
    code: ErrorCode,
    request_id: str | None,
    errors: Sequence[FieldError] = (),
    headers: dict[str, str] | None = None,
) -> Response:
    return Response(
        content=orjson.dumps(problem_body(code, request_id, errors)),
        status_code=code.status,
        media_type=PROBLEM_CONTENT_TYPE,
        headers=headers,
    )
