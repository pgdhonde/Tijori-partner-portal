"""The frontend's OpenAPI snapshot must match the live partner API (T-022 contract check)."""

from __future__ import annotations

import io
import json
import pathlib
from contextlib import redirect_stdout

from app.tools.export_openapi import main

SNAPSHOT = pathlib.Path(__file__).resolve().parents[3] / "frontend" / "openapi" / "partner.json"


def test_frontend_openapi_snapshot_is_current() -> None:
    buffer = io.StringIO()
    with redirect_stdout(buffer):
        main(["export_openapi", "partner"])
    live = json.loads(buffer.getvalue())
    committed = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    assert committed == live, (
        "frontend/openapi/partner.json is stale. Regenerate it: "
        "cd backend && python -m app.tools.export_openapi partner > ../frontend/openapi/partner.json"
    )
