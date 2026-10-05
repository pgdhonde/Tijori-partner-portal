"""Generate docs/api/errors.md from the error-code registry (T-008).

Usage: python -m app.tools.gen_error_docs
"""

from __future__ import annotations

import pathlib

from app.core.errors import ErrorCode

TARGET = pathlib.Path(__file__).resolve().parents[3] / "docs" / "api" / "errors.md"


def render() -> str:
    lines = [
        "# API error codes",
        "",
        "Generated from `backend/app/core/errors.py` by `python -m app.tools.gen_error_docs`. Do not edit.",
        "",
        "Every error response is `application/problem+json` (RFC 9457) with a `code` from this table.",
        "",
        "| HTTP | Code | Title |",
        "|---|---|---|",
    ]
    lines += [f"| {c.status} | `{c.name}` | {c.title} |" for c in sorted(ErrorCode, key=lambda c: c.status)]
    return "\n".join(lines) + "\n"


def main() -> int:
    TARGET.parent.mkdir(parents=True, exist_ok=True)
    TARGET.write_text(render(), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
