"""Onboarding request/response schemas (T-050, T-051, T-053, T-054; design §13.3).

Every request model forbids unknown fields. Identifier fields are normalised by the validators in
``validators.py``; their messages are written for end users because they are shown next to the
form field (REQ-UX-006).
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated, Any, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, EmailStr, Field, StringConstraints

from app.modules.onboarding import validators as v

Text120 = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Text200 = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Text80 = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
Pan = Annotated[str, AfterValidator(v.pan)]
Gstin = Annotated[str, AfterValidator(v.gstin)]
CinLlpin = Annotated[str, AfterValidator(v.cin_or_llpin)]
Phone = Annotated[str, AfterValidator(v.phone_e164)]
Pincode = Annotated[str, AfterValidator(v.pincode)]
Website = Annotated[str, AfterValidator(v.website)]

SECTIONS = ("organisation", "contacts", "professional", "locations", "commercial")
Section = Literal["organisation", "contacts", "professional", "locations", "commercial"]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


# ---------------------------------------------------------------- public application (T-050)


class PartnerApplicationRequest(Strict):
    organisation_name: Text200
    partner_type: Annotated[str, StringConstraints(pattern=r"^[A-Z][A-Z_]{1,40}$")]
    owner_name: Text120
    email: EmailStr
    phone: Phone
    website: Website | None = None
    turnstile_token: Annotated[str, StringConstraints(min_length=1, max_length=2048)]
    # The applicant agrees that Tijori may process these details to review the application.
    privacy_notice_accepted: Literal[True]


class ApplicationAccepted(BaseModel):
    status: Literal["RECEIVED"] = "RECEIVED"
    message: str = "Thank you. If the details are valid, we will email the next steps."


# ---------------------------------------------------------------- sections (T-051)


class Address(Strict):
    line1: Text200
    line2: Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)] | None = None
    city: Text80
    state: Text80
    pincode: Pincode
    country: Literal["IN"] = "IN"


class OrganisationSection(Strict):
    legal_name: Text200 | None = None
    display_name: Text120 | None = None
    pan: Pan | None = None
    gstin: Gstin | None = None
    cin_llpin: CinLlpin | None = None
    registration_no: Annotated[str, StringConstraints(strip_whitespace=True, max_length=60)] | None = None
    registered_address: Address | None = None
    website: Website | None = None


class Contact(Strict):
    name: Text120
    email: EmailStr
    phone: Phone
    designation: Annotated[str, StringConstraints(strip_whitespace=True, max_length=80)] | None = None


class ContactsSection(Strict):
    primary_contact: Contact | None = None
    phone: Phone | None = None
    email: EmailStr | None = None


class Registration(Strict):
    body: Annotated[str, StringConstraints(pattern=r"^[A-Z][A-Z_]{1,20}$")]
    number: Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^[A-Za-z0-9/.\-]{1,40}$")]
    valid_until: date | None = None


class ProfessionalSection(Strict):
    professional_registrations: Annotated[list[Registration], Field(max_length=10)] | None = None
    expertise: (
        Annotated[list[Annotated[str, StringConstraints(min_length=1, max_length=60)]], Field(max_length=20)]
        | None
    ) = None
    years_experience: Annotated[int, Field(ge=0, le=80)] | None = None
    languages: (
        Annotated[list[Annotated[str, StringConstraints(min_length=1, max_length=40)]], Field(max_length=20)]
        | None
    ) = None


class Location(Strict):
    city: Text80
    state: Text80
    pincode: Pincode


class LocationsSection(Strict):
    office_locations: Annotated[list[Location], Field(max_length=50)] | None = None
    cities_served: Annotated[list[Text80], Field(max_length=100)] | None = None


class CommercialSection(Strict):
    client_base_desc: Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)] | None = None
    expected_families: Literal["1-10", "11-50", "51-200", "201+"] | None = None
    referral_interest: bool | None = None
    heard_about_us: Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)] | None = None


SECTION_MODELS: dict[str, type[Strict]] = {
    "organisation": OrganisationSection,
    "contacts": ContactsSection,
    "professional": ProfessionalSection,
    "locations": LocationsSection,
    "commercial": CommercialSection,
}


class SectionStatusOut(BaseModel):
    status: Literal["COMPLETE", "INCOMPLETE"]
    required: bool
    missing: list[str]


class VerificationOut(BaseModel):
    id: str
    type: str
    status: str
    evidence: list[EvidenceOut] = []
    verified_at: datetime | None = None


class EvidenceOut(BaseModel):
    id: str
    content_type: str
    size_bytes: int
    status: str
    created_at: datetime


class AgreementStatusOut(BaseModel):
    template_id: str
    kind: str
    version: int
    title: str
    accepted: bool
    accepted_at: datetime | None = None


class ReviewQuestion(BaseModel):
    section: str | None = None
    question: str


class OnboardingOut(BaseModel):
    organisation_id: str
    status: str
    partner_type: str
    sections: dict[str, dict[str, Any]]
    section_status: dict[str, SectionStatusOut]
    verifications: list[VerificationOut]
    agreements: list[AgreementStatusOut]
    review_questions: list[ReviewQuestion] = []
    can_submit: bool
    submitted_at: datetime | None = None


# ---------------------------------------------------------------- evidence (T-053)


class EvidenceUploadRequest(Strict):
    verification_type: Literal["PAN", "GSTIN", "CIN_LLPIN", "PROFESSIONAL_REGISTRATION", "BANK_ACCOUNT"]
    content_type: Literal["application/pdf", "image/png", "image/jpeg"]
    size_bytes: Annotated[int, Field(gt=0, le=10 * 1024 * 1024)]


class EvidenceUploadOut(BaseModel):
    file_id: str
    upload_url: str
    fields: dict[str, str]
    expires_in: int


class DownloadOut(BaseModel):
    url: str
    expires_in: int


# ---------------------------------------------------------------- agreements (T-054)


class AgreementOut(BaseModel):
    template_id: str
    kind: str
    version: int
    title: str
    document: str
    document_sha256: str
    effective_at: datetime
    requires_reacceptance: bool
    accepted: bool
    accepted_at: datetime | None = None


class AgreementList(BaseModel):
    data: list[AgreementOut]


class AcceptAgreementRequest(Strict):
    # The client echoes the hash of the text it displayed; acceptance fails if it differs from the
    # stored version, so nobody accepts a document they were not shown (T-054).
    document_sha256: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]


VerificationOut.model_rebuild()
