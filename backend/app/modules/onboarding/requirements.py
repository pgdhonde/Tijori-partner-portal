"""Per-partner-type onboarding requirements (T-051, REQ-ONB-004), loaded from requirements.v1.json."""

from __future__ import annotations

import functools
import json
import pathlib
from dataclasses import dataclass

PATH = pathlib.Path(__file__).with_name("requirements.v1.json")


@dataclass(frozen=True)
class Requirements:
    sections: tuple[str, ...]
    verifications: tuple[str, ...]
    requires_gstin: bool
    requires_cin_llpin: bool
    registration_bodies: tuple[str, ...]


@functools.cache
def _raw() -> dict[str, object]:
    data: dict[str, object] = json.loads(PATH.read_text(encoding="utf-8"))
    return data


@functools.cache
def for_type(partner_type: str) -> Requirements:
    raw = _raw()
    merged = dict(raw["default"])  # type: ignore[call-overload]
    merged.update(raw["partner_types"].get(partner_type, {}))  # type: ignore[attr-defined]
    return Requirements(
        sections=tuple(merged["sections"]),
        verifications=tuple(merged["verifications"]),
        requires_gstin=bool(merged.get("requires_gstin", False)),
        requires_cin_llpin=bool(merged.get("requires_cin_llpin", False)),
        registration_bodies=tuple(merged.get("registration_bodies", [])),
    )
