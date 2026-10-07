"""A test stand-in for the browser's device key pair (T-066 does this with WebCrypto)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, x25519
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature

from app.modules.keys import crypto_verify as cv

RAW = serialization.Encoding.Raw, serialization.PublicFormat.Raw
UNCOMPRESSED = serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint


@dataclass
class FakeDevice:
    suite: str = "TJ-SHARE-v1"
    _enc: Any = field(init=False)
    _sig: Any = field(init=False)

    def __post_init__(self) -> None:
        if self.suite == "TJ-SHARE-v1":
            self._enc, self._sig = x25519.X25519PrivateKey.generate(), Ed25519PrivateKey.generate()
        else:
            self._enc, self._sig = (
                ec.generate_private_key(ec.SECP256R1()),
                ec.generate_private_key(ec.SECP256R1()),
            )

    def _public(self, key: Any) -> bytes:
        encoding = RAW if self.suite == "TJ-SHARE-v1" else UNCOMPRESSED
        return bytes(key.public_key().public_bytes(*encoding))

    def enc_private_bytes(self) -> bytes:
        """The private encryption key, for the reference partner client only (never leaves tests)."""
        if self.suite == "TJ-SHARE-v1":
            return bytes(
                self._enc.private_bytes(
                    serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption()
                )
            )
        return bytes(self._enc.private_numbers().private_value.to_bytes(32, "big"))

    @property
    def enc_public_key(self) -> str:
        return cv.b64url(self._public(self._enc))

    @property
    def sig_public_key(self) -> str:
        return cv.b64url(self._public(self._sig))

    @property
    def fingerprint(self) -> str:
        suite = cv.suite_of(self.suite)
        return cv.fingerprint(suite, self._public(self._enc), self._public(self._sig))

    def sign(self, message: bytes) -> str:
        if self.suite == "TJ-SHARE-v1":
            return cv.b64url(self._sig.sign(message))
        r, s = decode_dss_signature(self._sig.sign(message, ec.ECDSA(hashes.SHA256())))
        return cv.b64url(r.to_bytes(32, "big") + s.to_bytes(32, "big"))  # WebCrypto's r||s form

    def registration(
        self, *, challenge: dict[str, str], user_id: str, device_id: str, endorsement: dict[str, Any]
    ) -> dict[str, Any]:
        statement = cv.registration_statement(
            challenge=challenge["challenge"],
            user_id=user_id,
            device_id=device_id,
            suite=self.suite,
            enc_public_key=self.enc_public_key,
            sig_public_key=self.sig_public_key,
        )
        return {
            "device_id": device_id,
            "suite": self.suite,
            "enc_public_key": self.enc_public_key,
            "sig_public_key": self.sig_public_key,
            "challenge_id": challenge["challenge_id"],
            "challenge": challenge["challenge"],
            "pop_signature": self.sign(statement),
            "endorsement": endorsement,
        }

    def endorse(self, other: FakeDevice, *, user_id: str) -> str:
        """Sign ``other``'s public keys, as an existing device approving a new one."""
        return self.sign(
            cv.endorsement_statement(
                user_id=user_id,
                suite=other.suite,
                enc_public_key=other.enc_public_key,
                sig_public_key=other.sig_public_key,
                fingerprint_text=other.fingerprint,
            )
        )
