"""Organisation, branch, team and bank-account schemas (T-058, T-059)."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any

from pydantic import AfterValidator, BaseModel

from app.modules.onboarding import validators as v
from app.modules.onboarding.schemas import (
    Address,
    CommercialSection,
    ContactsSection,
    LocationsSection,
    OrganisationSection,
    ProfessionalSection,
    Strict,
    Text80,
    Text120,
)


class OrganisationPatch(
    OrganisationSection, ContactsSection, ProfessionalSection, LocationsSection, CommercialSection
):
    """Any subset of the onboarding section fields."""


class TierOut(BaseModel):
    id: str
    code: str
    name: str
    version: int
    entitlements: dict[str, Any]


class OrganisationOut(BaseModel):
    id: str
    legal_name: str
    display_name: str
    partner_type: str
    status: str
    tier: TierOut
    profile: dict[str, dict[str, Any]]
    version: int


class BranchCreate(Strict):
    name: Text120
    city: Text80 | None = None
    address: Address | None = None


class BranchPatch(Strict):
    name: Text120 | None = None
    city: Text80 | None = None
    address: Address | None = None
    archived: bool | None = None


class BranchOut(BaseModel):
    id: str
    name: str
    city: str | None
    address: dict[str, Any] | None
    archived: bool
    version: int


class TeamCreate(Strict):
    name: Text120
    branch_id: str | None = None


class TeamPatch(Strict):
    name: Text120 | None = None
    branch_id: str | None = None
    archived: bool | None = None


class TeamOut(BaseModel):
    id: str
    name: str
    branch_id: str | None
    archived: bool
    member_count: int
    version: int


class TeamMemberAdd(Strict):
    user_id: str


class TeamMemberOut(BaseModel):
    user_id: str
    full_name: str
    added_at: datetime


class ListOf[T](BaseModel):
    data: list[T]


class BankAccountPut(Strict):
    account_holder: Text120
    account_number: Annotated[str, AfterValidator(v.bank_account_number)]
    ifsc: Annotated[str, AfterValidator(v.ifsc)]


class BankAccountOut(BaseModel):
    id: str
    account_holder: str
    ifsc: str
    account_number_masked: str
    status: str
    created_at: datetime
