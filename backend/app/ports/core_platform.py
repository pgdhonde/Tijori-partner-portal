"""Core Tijori platform port (T-015, design §3.4, A-01).

The partner portal reads families and readiness only through this port, and only **safe
metadata**: names, counts, plan, readiness percentages and missing-item *codes*. Nothing here
ever carries vault values, document names or contents (REQ-FAM-005, REQ-RDY-002/003).

Adapters: ``FakeCoreAdapter`` (dev/tests, seeded in memory) and ``UnavailableCore`` (deployed until
the core integration exists: every call raises ``CoreUnavailable``, so callers fail closed with
503, design §20). ``HttpCoreAdapter`` (mTLS, 2 s timeout, circuit breaker) replaces it.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal, Protocol


class CoreUnavailable(Exception):  # noqa: N818 - mirrors KycUnavailable
    """The core platform did not answer in time. Callers return 503; nothing stale is served."""


@dataclass(frozen=True)
class FamilyProfile:
    family_id: uuid.UUID
    display_name: str
    primary_contact_name: str | None
    members_count: int
    plan_code: str | None
    city: str | None
    version: int  # increases on every change; projections ignore older versions


@dataclass(frozen=True)
class MissingItem:
    item_code: str  # e.g. property.insurance_policy; label comes from the category schema
    kind: Literal["FIELD", "DOCUMENT"]


@dataclass(frozen=True)
class CategoryReadiness:
    code: str
    score: int
    missing: tuple[MissingItem, ...] = ()


@dataclass(frozen=True)
class ReadinessSnapshot:
    family_id: uuid.UUID
    computed_at: datetime
    overall: int
    dimensions: dict[str, int]
    categories: tuple[CategoryReadiness, ...]

    @property
    def missing_count(self) -> int:
        return sum(len(c.missing) for c in self.categories)

    @property
    def completed_categories(self) -> list[str]:
        return [c.code for c in self.categories if c.score >= 100]


@dataclass(frozen=True)
class CategorySchema:
    """Labels for category and item codes. Labels come from Tijori's schema, never customers.

    ``fields`` are attribute codes (``property.lawyer_contact``) and ``document_types`` document
    type codes (``PROPERTY_INSURANCE_POLICY``); both map to their category. Requests may name only
    codes that exist here (REQ-IREQ-007).
    """

    version: str
    category_labels: dict[str, str]
    item_labels: dict[str, str]
    fields: dict[str, str] = field(default_factory=dict)  # field code -> category code
    document_types: dict[str, tuple[str, str]] = field(default_factory=dict)  # code -> (category, label)

    def field_exists(self, category: str, code: str) -> bool:
        return self.fields.get(code) == category

    def document_type_exists(self, category: str, code: str) -> bool:
        entry = self.document_types.get(code)
        return entry is not None and entry[0] == category


@dataclass(frozen=True)
class InviteContact:
    email: str | None = None
    phone: str | None = None


class CorePlatformPort(Protocol):
    async def get_family_profile(self, family_id: uuid.UUID) -> FamilyProfile: ...
    async def get_readiness(self, family_id: uuid.UUID) -> ReadinessSnapshot | None: ...
    async def get_category_schema(self, version: str = "current") -> CategorySchema: ...
    async def notify_customer(self, family_id: uuid.UUID, template: str, params: dict[str, str]) -> None: ...
    async def invite_to_link(
        self, contact: InviteContact, *, organisation_name: str, claim_token: str, message: str | None
    ) -> uuid.UUID | None:
        """Invite someone to accept a partner link. Returns the family ID when the contact already
        belongs to a Tijori family (core notifies in-app); otherwise core sends a sign-up link
        carrying ``claim_token`` and this returns None."""
        ...


# ---------------------------------------------------------------- adapters


DEFAULT_SCHEMA = CategorySchema(
    version="cat-schema-2026.09",
    category_labels={
        "IDENTITY": "Identity",
        "PROPERTY": "Property",
        "INSURANCE": "Insurance",
        "INVESTMENTS": "Investments",
        "BANKING": "Banking",
        "SUCCESSION": "Will and succession",
        "EMERGENCY": "Emergency information",
    },
    item_labels={
        "identity.pan": "PAN card",
        "identity.aadhaar_ref": "Aadhaar reference",
        "property.insurance_policy": "Property insurance",
        "property.valuation": "Valuation",
        "property.lawyer_contact": "Lawyer",
        "property.nomination_ref": "Nomination reference",
        "property.tax_receipt_latest": "Latest tax receipt",
        "insurance.health_policy": "Health insurance policy",
        "insurance.life_policy": "Life insurance policy",
        "investments.demat_statement": "Demat statement",
        "banking.nominee_details": "Bank nominee details",
        "succession.will": "Will",
        "succession.executor": "Executor",
        "emergency.contacts": "Emergency contacts",
    },
    fields={
        "identity.pan": "IDENTITY",
        "identity.aadhaar_ref": "IDENTITY",
        "property.lawyer_contact": "PROPERTY",
        "property.nomination_ref": "PROPERTY",
        "property.address": "PROPERTY",
        "property.ownership_share": "PROPERTY",
        "insurance.policy_number": "INSURANCE",
        "insurance.insurer": "INSURANCE",
        "insurance.sum_assured": "INSURANCE",
        "insurance.nominee": "INSURANCE",
        "banking.nominee_details": "BANKING",
        "succession.executor": "SUCCESSION",
        "emergency.contacts": "EMERGENCY",
    },
    document_types={
        "PAN_CARD": ("IDENTITY", "PAN card"),
        "PROPERTY_INSURANCE_POLICY": ("PROPERTY", "Property insurance policy"),
        "PROPERTY_VALUATION": ("PROPERTY", "Valuation report"),
        "PROPERTY_TAX_RECEIPT": ("PROPERTY", "Property tax receipt"),
        "SALE_DEED": ("PROPERTY", "Sale deed"),
        "HEALTH_POLICY": ("INSURANCE", "Health insurance policy"),
        "LIFE_POLICY": ("INSURANCE", "Life insurance policy"),
        "DEMAT_STATEMENT": ("INVESTMENTS", "Demat statement"),
        "ITR_ACKNOWLEDGEMENT": ("IDENTITY", "Income tax return acknowledgement"),
        "WILL": ("SUCCESSION", "Will"),
    },
)


@dataclass
class FakeCoreAdapter:
    """Seeded in-memory core platform for tests and local development."""

    families: dict[uuid.UUID, FamilyProfile] = field(default_factory=dict)
    readiness: dict[uuid.UUID, ReadinessSnapshot] = field(default_factory=dict)
    customers_by_contact: dict[str, uuid.UUID] = field(default_factory=dict)
    notifications: list[tuple[uuid.UUID | None, str, dict[str, str]]] = field(default_factory=list)
    down: bool = False

    def _check(self) -> None:
        if self.down:
            raise CoreUnavailable("fake core down")

    async def get_family_profile(self, family_id: uuid.UUID) -> FamilyProfile:
        self._check()
        profile = self.families.get(family_id)
        if profile is None:
            raise CoreUnavailable("unknown family")  # core is authoritative; treat as unavailable
        return profile

    async def get_readiness(self, family_id: uuid.UUID) -> ReadinessSnapshot | None:
        self._check()
        return self.readiness.get(family_id)

    async def get_category_schema(self, version: str = "current") -> CategorySchema:
        self._check()
        return DEFAULT_SCHEMA

    async def notify_customer(self, family_id: uuid.UUID, template: str, params: dict[str, str]) -> None:
        self._check()
        self.notifications.append((family_id, template, dict(params)))

    async def invite_to_link(
        self, contact: InviteContact, *, organisation_name: str, claim_token: str, message: str | None
    ) -> uuid.UUID | None:
        self._check()
        key = (contact.email or contact.phone or "").lower()
        family_id = self.customers_by_contact.get(key)
        template = "partner_link_invitation" if family_id else "partner_link_signup_invitation"
        params = {"organisation": organisation_name}
        if family_id is None:
            params["claim_token"] = claim_token
        self.notifications.append((family_id, template, params))
        return family_id


class UnavailableCore:
    """Deployed default until the core integration is configured: always fails closed."""

    async def _fail(self) -> None:
        raise CoreUnavailable("core platform integration not configured")

    async def get_family_profile(self, family_id: uuid.UUID) -> FamilyProfile:
        await self._fail()
        raise AssertionError  # pragma: no cover

    async def get_readiness(self, family_id: uuid.UUID) -> ReadinessSnapshot | None:
        await self._fail()
        raise AssertionError  # pragma: no cover

    async def get_category_schema(self, version: str = "current") -> CategorySchema:
        await self._fail()
        raise AssertionError  # pragma: no cover

    async def notify_customer(self, family_id: uuid.UUID, template: str, params: dict[str, str]) -> None:
        await self._fail()

    async def invite_to_link(
        self, contact: InviteContact, *, organisation_name: str, claim_token: str, message: str | None
    ) -> uuid.UUID | None:
        await self._fail()
        raise AssertionError  # pragma: no cover
