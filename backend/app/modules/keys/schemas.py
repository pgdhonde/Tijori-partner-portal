"""Device key API schemas (T-065, T-067, design §8.3)."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, model_validator

from app.modules.keys.crypto_verify import find_private_material
from app.modules.onboarding.schemas import Strict

B64 = Annotated[str, Field(min_length=1, max_length=200, pattern=r"^[A-Za-z0-9_-]+$")]
SuiteId = Literal["TJ-SHARE-v1", "TJ-SHARE-v1-P256"]


class _NoPrivateMaterial(Strict):
    """Refuse anything resembling a private key before field validation (REQ-KEY-003)."""

    @model_validator(mode="before")
    @classmethod
    def _reject_private(cls, data: Any) -> Any:
        where = find_private_material(data)
        if where is not None:
            raise ValueError(f"private key material is never accepted (at {where})")
        return data


class ChallengeOut(BaseModel):
    challenge_id: str
    challenge: str
    expires_in: int


class EndorsementIn(_NoPrivateMaterial):
    type: Literal["FIRST_DEVICE", "CROSS_SIGN", "ADMIN_ATTESTATION"]
    by_key_id: str | None = None
    signature: B64 | None = None


class KeyRegistration(_NoPrivateMaterial):
    device_id: str
    suite: SuiteId
    enc_public_key: B64
    sig_public_key: B64
    challenge_id: str
    challenge: B64
    pop_signature: B64
    endorsement: EndorsementIn


class KeyOut(BaseModel):
    id: str
    device_id: str
    device_label: str | None
    suite: str
    enc_public_key: str
    sig_public_key: str
    fingerprint: str
    key_version: int
    status: str
    endorsement_type: str
    endorsed_by_key_id: str | None
    created_at: datetime
    activated_at: datetime | None
    revoked_at: datetime | None
    current_device: bool


class KeyList(BaseModel):
    data: list[KeyOut]


class RevokeRequest(Strict):
    reason: Literal["USER_REVOKED", "DEVICE_LOST"] = "USER_REVOKED"


class PairingCreate(_NoPrivateMaterial):
    suite: SuiteId
    enc_public_key: B64
    sig_public_key: B64


class PairingCreated(BaseModel):
    pairing_id: str
    code: str
    fingerprint: str
    expires_in: int


class PairingDetails(BaseModel):
    pairing_id: str
    suite: str
    enc_public_key: str
    sig_public_key: str
    fingerprint: str
    expires_at: datetime


class PairingEndorse(_NoPrivateMaterial):
    by_key_id: str
    signature: B64


class PairingStatus(BaseModel):
    status: Literal["WAITING", "ENDORSED", "EXPIRED"]
    by_key_id: str | None = None
    signature: str | None = None
