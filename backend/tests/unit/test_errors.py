"""T-008: error registry and problem+json rendering."""

from __future__ import annotations

import pathlib

import pytest
from fastapi import APIRouter
from fastapi.testclient import TestClient
from pydantic import BaseModel, ConfigDict, Field

from app.core.app_factory import create_app
from app.core.config import Environment, Settings, Surface
from app.core.errors import DomainError, ErrorCode, FieldError
from app.tools.gen_error_docs import render

DOCS = pathlib.Path(__file__).resolve().parents[3] / "docs" / "api" / "errors.md"


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    email: str = Field(max_length=10)
    count: int


def _client() -> TestClient:
    router = APIRouter()

    @router.post("/things")
    async def create(body: Body) -> dict[str, str]:
        return {"ok": body.email}

    @router.get("/conflict")
    async def conflict() -> None:
        raise DomainError(
            ErrorCode.CONFLICT_STATE,
            [FieldError("status", "invalid_transition", "Cannot close a draft.")],
            {"Retry-After": "5"},
        )

    app = create_app(Surface.PARTNER, Settings(env=Environment.CI), routers=[router])
    return TestClient(app)


def test_validation_errors_map_to_fields_without_echoing_input() -> None:
    response = _client().post(
        "/api/v1/things", json={"email": "marker-xyz-very-long", "count": "7", "role": "OWNER"}
    )
    assert response.status_code == 422
    body = response.json()
    assert body["code"] == "VALIDATION_FAILED"
    fields = {e["field"]: e["code"] for e in body["errors"]}
    assert fields == {"email": "string_too_long", "count": "int_type", "role": "extra_forbidden"}
    assert "marker-xyz" not in response.text


def test_domain_error_rendering() -> None:
    response = _client().get("/api/v1/conflict")
    assert response.status_code == 409
    assert response.headers["retry-after"] == "5"
    body = response.json()
    assert body["code"] == "CONFLICT_STATE"
    assert body["type"].endswith("/CONFLICT_STATE")
    assert body["errors"] == [
        {"field": "status", "code": "invalid_transition", "message": "Cannot close a draft."}
    ]


@pytest.mark.parametrize("code", list(ErrorCode))
def test_every_code_has_valid_status_and_title(code: ErrorCode) -> None:
    assert 400 <= code.status <= 599
    assert code.title.endswith(".")


def test_error_docs_are_up_to_date() -> None:
    assert DOCS.read_text(encoding="utf-8") == render(), "run: python -m app.tools.gen_error_docs"
