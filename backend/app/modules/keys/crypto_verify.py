"""Verification of device public keys and their signatures (T-065, design §8.2, §8.3).

The server never generates, stores or sees private keys. It checks that:

* the suite is on the allow-list (REQ-ZK-010) and each public key is a valid point of the
  suite's curve (X25519 keys that produce an all-zero shared secret are rejected);
* the registering device holds the signing private key (proof of possession: a signature over
  an RFC 8785 JCS-canonical statement that includes a single-use server challenge);
* a cross-signed key was endorsed by one of the user's existing active keys.

Every signed statement carries a ``purpose`` string, so a signature made for one purpose can
never be replayed as another (domain separation).
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import math
from dataclasses import dataclass
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, x25519
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature

PURPOSE_REGISTRATION = "tj-key-registration-v1"
PURPOSE_ENDORSEMENT = "tj-key-endorsement-v1"


@dataclass(frozen=True)
class Suite:
    id: str
    enc_len: int
    sig_len: int
    signature_len: int


SUITES: dict[str, Suite] = {
    "TJ-SHARE-v1": Suite("TJ-SHARE-v1", enc_len=32, sig_len=32, signature_len=64),  # X25519 / Ed25519
    "TJ-SHARE-v1-P256": Suite("TJ-SHARE-v1-P256", enc_len=65, sig_len=65, signature_len=64),  # P-256 / ECDSA
}


class KeyMaterialError(ValueError):
    """Malformed or unacceptable public key, signature or encoding. Message is safe to return."""


# ---------------------------------------------------------------- encodings


def b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def b64url_decode(value: str, *, field: str, max_len: int = 256) -> bytes:
    if not isinstance(value, str) or len(value) > max_len * 2 or "=" in value:
        raise KeyMaterialError(f"{field} must be unpadded base64url")
    try:
        return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
    except (binascii.Error, ValueError):
        raise KeyMaterialError(f"{field} must be unpadded base64url") from None


def _jcs_string(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def jcs(value: Any) -> bytes:  # noqa: PLR0911 - one return per JSON type
    """RFC 8785 canonical JSON for the value types our statements use.

    Objects are sorted by UTF-16 code units, no insignificant whitespace, strings escaped as
    JSON.stringify does. Floats are refused (none of our statements contain them), which avoids
    the one hard part of JCS: ECMAScript number formatting.
    """
    if value is None:
        return b"null"
    if value is True:
        return b"true"
    if value is False:
        return b"false"
    if isinstance(value, int):
        if abs(value) > 2**53 - 1:
            raise ValueError("integer outside the I-JSON safe range")
        return str(value).encode()
    if isinstance(value, float):
        if not math.isfinite(value) or value != int(value):
            raise ValueError("floats are not supported in signed statements")
        return jcs(int(value))
    if isinstance(value, str):
        return _jcs_string(value).encode()
    if isinstance(value, list | tuple):
        return b"[" + b",".join(jcs(v) for v in value) + b"]"
    if isinstance(value, dict):
        items = sorted(value.items(), key=lambda kv: kv[0].encode("utf-16-be"))
        return b"{" + b",".join(_jcs_string(k).encode() + b":" + jcs(v) for k, v in items) + b"}"
    raise TypeError(f"unsupported type in signed statement: {type(value).__name__}")


# ---------------------------------------------------------------- keys and signatures


def suite_of(suite_id: str) -> Suite:
    suite = SUITES.get(suite_id)
    if suite is None:
        raise KeyMaterialError("unsupported crypto suite")
    return suite


def check_public_keys(suite: Suite, enc: bytes, sig: bytes) -> None:
    if len(enc) != suite.enc_len or len(sig) != suite.sig_len:
        raise KeyMaterialError("public key has the wrong length for this suite")
    if suite.id == "TJ-SHARE-v1":
        try:
            peer = x25519.X25519PublicKey.from_public_bytes(enc)
            # Low-order points give an all-zero shared secret, which cryptography rejects.
            x25519.X25519PrivateKey.generate().exchange(peer)
            Ed25519PublicKey.from_public_bytes(sig)
        except ValueError:
            raise KeyMaterialError("invalid public key") from None
        return
    for raw in (enc, sig):
        if raw[0] != 0x04:
            raise KeyMaterialError("P-256 keys must use the uncompressed point encoding")
        try:
            ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), raw)
        except ValueError:
            raise KeyMaterialError("invalid public key") from None


def verify(suite: Suite, sig_public_key: bytes, message: bytes, signature: bytes) -> bool:
    """WebCrypto signatures: Ed25519 (64 bytes) or ECDSA P-256 in IEEE P1363 r||s form."""
    if len(signature) != suite.signature_len:
        return False
    try:
        if suite.id == "TJ-SHARE-v1":
            Ed25519PublicKey.from_public_bytes(sig_public_key).verify(signature, message)
        else:
            r, s = int.from_bytes(signature[:32], "big"), int.from_bytes(signature[32:], "big")
            ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), sig_public_key).verify(
                encode_dss_signature(r, s), message, ec.ECDSA(hashes.SHA256())
            )
    except (InvalidSignature, ValueError):
        return False
    return True


def fingerprint(suite: Suite, enc: bytes, sig: bytes) -> str:
    """First 160 bits of SHA-256(suite || enc || sig), as 8 groups of 4 base32 characters (REQ-KEY-007)."""
    digest = hashlib.sha256(suite.id.encode() + enc + sig).digest()[:20]
    text = base64.b32encode(digest).decode()  # 160 bits -> exactly 32 characters, no padding
    return " ".join(text[i : i + 4] for i in range(0, 32, 4))


# ---------------------------------------------------------------- signed statements


def registration_statement(
    *, challenge: str, user_id: str, device_id: str, suite: str, enc_public_key: str, sig_public_key: str
) -> bytes:
    return jcs(
        {
            "purpose": PURPOSE_REGISTRATION,
            "challenge": challenge,
            "user_id": user_id,
            "device_id": device_id,
            "suite": suite,
            "enc_public_key": enc_public_key,
            "sig_public_key": sig_public_key,
        }
    )


def endorsement_statement(
    *, user_id: str, suite: str, enc_public_key: str, sig_public_key: str, fingerprint_text: str
) -> bytes:
    return jcs(
        {
            "purpose": PURPOSE_ENDORSEMENT,
            "user_id": user_id,
            "suite": suite,
            "enc_public_key": enc_public_key,
            "sig_public_key": sig_public_key,
            "fingerprint": fingerprint_text,
        }
    )


# ---------------------------------------------------------------- private-material guard (REQ-KEY-003)

_PRIVATE_NAME_PREFIXES = ("private", "priv", "secret")
_PEM_PRIVATE_MARKERS = ("PRIVATE KEY", "BEGIN OPENSSH")


def find_private_material(value: Any, path: str = "") -> str | None:  # noqa: PLR0911
    """Return the path of anything that looks like private key material, else None.

    Rejects property names starting with private/priv/secret, a JWK-style ``d`` member, and PEM
    private-key blocks anywhere in strings. Clients that send these are buggy or hostile; either
    way the request is refused before anything is stored.
    """
    if isinstance(value, dict):
        for key, item in value.items():
            lowered = str(key).lower()
            here = f"{path}.{key}" if path else str(key)
            if lowered == "d" or lowered.startswith(_PRIVATE_NAME_PREFIXES):
                return here
            found = find_private_material(item, here)
            if found:
                return found
        return None
    if isinstance(value, list):
        for i, item in enumerate(value):
            found = find_private_material(item, f"{path}.{i}")
            if found:
                return found
        return None
    if isinstance(value, str) and any(m in value.upper() for m in _PEM_PRIVATE_MARKERS):
        return path or "_"
    return None
