"""Organisation profile sections: storage, masking and completeness (T-051, T-059, REQ-ORG-002/003).

Section data lives in the organisation's own columns (PAN and GSTIN encrypted, with blind indexes
for uniqueness); answers with no column (the commercial section) live in the application row.
Both the onboarding wizard and ``PATCH /partner/organisation`` write through ``apply_section``,
so validation and re-verification behave the same everywhere.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any

from pydantic import BaseModel

from app.core.errors import DomainError, ErrorCode, FieldError
from app.core.kms import BlindIndex, FieldCipher
from app.modules.onboarding import validators
from app.modules.onboarding.models import OnboardingApplication, VerificationType
from app.modules.onboarding.requirements import Requirements
from app.modules.organisations.models import Organisation

LEGAL_IDENTITY_FIELDS = frozenset({"legal_name", "pan", "gstin", "cin_llpin"})
SECTION_FIELDS: dict[str, tuple[str, ...]] = {
    "organisation": (
        "legal_name",
        "display_name",
        "pan",
        "gstin",
        "cin_llpin",
        "registration_no",
        "registered_address",
        "website",
    ),
    "contacts": ("primary_contact", "phone", "email"),
    "professional": ("professional_registrations", "expertise", "years_experience", "languages"),
    "locations": ("office_locations", "cities_served"),
    "commercial": ("client_base_desc", "expected_families", "referral_interest", "heard_about_us"),
}


def mask(value: str | None) -> str | None:
    if not value:
        return None
    return "*" * max(0, len(value) - 4) + value[-4:]


def _json(value: Any) -> Any:
    """Pydantic models/dates to plain JSON values for JSONB columns."""
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json")
    if isinstance(value, list):
        return [_json(v) for v in value]
    if isinstance(value, date):
        return value.isoformat()
    return value


@dataclass(frozen=True)
class ProfileCrypto:
    cipher: FieldCipher
    blind_index: BlindIndex

    def seal(self, org_id: object, field: str, value: str) -> tuple[bytes, bytes]:
        enc = self.cipher.encrypt(value.encode(), context=f"org-{field}:{org_id}".encode())
        return enc, self.blind_index.compute(value, domain=f"org-{field}")

    def open(self, org: Organisation, field: str) -> str | None:
        blob: bytes | None = getattr(org, f"{field}_enc")
        if blob is None:
            return None
        return self.cipher.decrypt(blob, context=f"org-{field}:{org.id}".encode()).decode()

    def subject_hash(self, kind: str, value: str) -> bytes:
        return self.blind_index.compute(value, domain=f"verification:{kind}")


def section_values(
    org: Organisation, app: OnboardingApplication, crypto: ProfileCrypto
) -> dict[str, dict[str, Any]]:
    """Current values for display. PAN and GSTIN are masked: re-enter them to change them."""
    commercial = dict(app.sections.get("commercial", {}))
    return {
        "organisation": {
            "legal_name": org.legal_name,
            "display_name": org.display_name,
            "pan": mask(crypto.open(org, "pan")),
            "gstin": mask(crypto.open(org, "gstin")),
            "cin_llpin": org.cin_llpin,
            "registration_no": org.registration_no,
            "registered_address": org.registered_address,
            "website": org.website,
        },
        "contacts": {"primary_contact": org.primary_contact, "phone": org.phone, "email": org.email},
        "professional": {
            "professional_registrations": org.professional_registrations,
            "expertise": org.expertise,
            "years_experience": org.years_experience,
            "languages": org.languages,
        },
        "locations": {"office_locations": org.office_locations, "cities_served": org.cities_served},
        "commercial": {k: commercial.get(k) for k in SECTION_FIELDS["commercial"]},
    }


def _missing(org: Organisation, app: OnboardingApplication, req: Requirements) -> dict[str, list[str]]:
    commercial = app.sections.get("commercial", {})
    missing: dict[str, list[str]] = {name: [] for name in SECTION_FIELDS}
    org_missing = missing["organisation"]
    for field, present in (
        ("legal_name", bool(org.legal_name)),
        ("display_name", bool(org.display_name)),
        ("pan", org.pan_bidx is not None),
        ("registered_address", bool(org.registered_address)),
        ("gstin", org.gstin_bidx is not None or not req.requires_gstin),
        ("cin_llpin", bool(org.cin_llpin) or not req.requires_cin_llpin),
    ):
        if not present:
            org_missing.append(field)
    for field, present in (
        ("primary_contact", bool(org.primary_contact)),
        ("phone", bool(org.phone)),
        ("email", bool(org.email)),
    ):
        if not present:
            missing["contacts"].append(field)
    if org.years_experience is None:
        missing["professional"].append("years_experience")
    if req.registration_bodies:
        bodies = {r.get("body") for r in org.professional_registrations or []}
        if not bodies & set(req.registration_bodies):
            missing["professional"].append("professional_registrations")
    if not org.office_locations:
        missing["locations"].append("office_locations")
    for field in ("client_base_desc", "expected_families"):
        if not commercial.get(field):
            missing["commercial"].append(field)
    return missing


def section_status(
    org: Organisation, app: OnboardingApplication, req: Requirements
) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for name, fields in _missing(org, app, req).items():
        out[name] = {
            "status": "INCOMPLETE" if fields else "COMPLETE",
            "required": name in req.sections,
            "missing": fields,
        }
    return out


def incomplete_required(status: dict[str, dict[str, Any]]) -> list[FieldError]:
    return [
        FieldError(f"sections.{name}.{field}", "required", "This information is required before you submit.")
        for name, item in status.items()
        if item["required"]
        for field in item["missing"]
    ]


def apply_section(
    org: Organisation,
    app: OnboardingApplication,
    section: str,
    data: BaseModel,
    crypto: ProfileCrypto,
) -> set[str]:
    """Write the fields the client sent (``model_fields_set``); return the names that changed."""
    sent = data.model_fields_set
    changed: set[str] = set()
    if section == "commercial":
        current = dict(app.sections.get("commercial", {}))
        for field in sent:
            value = _json(getattr(data, field))
            if current.get(field) != value:
                current[field] = value
                changed.add(field)
        if changed:
            app.sections = {**app.sections, "commercial": current}
        return changed

    new_pan = getattr(data, "pan", None) if "pan" in sent else crypto.open(org, "pan")
    new_gstin = getattr(data, "gstin", None) if "gstin" in sent else crypto.open(org, "gstin")
    if new_pan and new_gstin and not validators.gstin_matches_pan(new_gstin, new_pan):
        raise DomainError(
            ErrorCode.VALIDATION_FAILED,
            [FieldError("gstin", "pan_mismatch", "The GSTIN does not belong to this PAN.")],
        )
    for field in sent:
        value = getattr(data, field)
        if field in ("pan", "gstin"):
            current_bidx = getattr(org, f"{field}_bidx")
            if value is None:
                if current_bidx is not None:
                    setattr(org, f"{field}_enc", None)
                    setattr(org, f"{field}_bidx", None)
                    changed.add(field)
                continue
            enc, bidx = crypto.seal(org.id, field, value)
            if bidx != current_bidx:
                setattr(org, f"{field}_enc", enc)
                setattr(org, f"{field}_bidx", bidx)
                changed.add(field)
            continue
        if field in ("legal_name", "display_name") and value is None:
            raise DomainError(
                ErrorCode.VALIDATION_FAILED, [FieldError(field, "required", "This field cannot be empty.")]
            )
        value = _json(value)
        if getattr(org, field) != value:
            setattr(org, field, value)
            changed.add(field)
    return changed


def verification_subjects(org: Organisation, crypto: ProfileCrypto) -> dict[str, str | None]:
    """The value each verification type checks, or None when the organisation has not given it."""
    registrations = org.professional_registrations or []
    reg_subject = "|".join(sorted(f"{r.get('body')}:{r.get('number')}" for r in registrations)) or None
    return {
        VerificationType.PAN: crypto.open(org, "pan"),
        VerificationType.GSTIN: crypto.open(org, "gstin"),
        VerificationType.CIN_LLPIN: org.cin_llpin,
        VerificationType.PROFESSIONAL_REGISTRATION: reg_subject,
    }
