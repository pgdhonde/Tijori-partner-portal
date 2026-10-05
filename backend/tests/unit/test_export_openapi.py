"""The OpenAPI exporter feeds frontend client generation (T-022)."""

from __future__ import annotations

import json

import pytest

from app.tools.export_openapi import main


@pytest.mark.parametrize("surface", ["partner", "customer", "admin"])
def test_exports_openapi_per_surface(surface: str, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["export_openapi", surface]) == 0
    document = json.loads(capsys.readouterr().out)
    assert document["openapi"].startswith("3.")
    assert document["info"]["title"] == f"Tijori {surface} API"
    # Health endpoints are infrastructure, not API contract.
    assert "/healthz" not in document.get("paths", {})
