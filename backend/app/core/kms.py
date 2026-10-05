"""Server-side field encryption and blind indexes for C3 data (T-015, design §12.1, §18.1).

This protects *Tijori's own* restricted data (TOTP secrets, bank details, stored responses).
It is never used for customer vault content, which the server cannot decrypt (PRIN-03).

Ciphertext format (all ciphers): ``version(1) | key_ref_len(1) | key_ref | payload``. The key
reference makes rotation possible: old ciphertexts keep naming the key that sealed them.
"""

from __future__ import annotations

import hashlib
import hmac
import os
from typing import Any, Protocol

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

_FORMAT_VERSION = 1
_NONCE_LEN = 12


class FieldCipher(Protocol):
    def encrypt(self, plaintext: bytes, *, context: bytes) -> bytes: ...
    def decrypt(self, ciphertext: bytes, *, context: bytes) -> bytes: ...


class DecryptionError(Exception):
    """Ciphertext is malformed, was sealed under another context, or was tampered with."""


def _frame(key_ref: bytes, payload: bytes) -> bytes:
    if len(key_ref) > 255:
        raise ValueError("key reference too long")
    return bytes([_FORMAT_VERSION, len(key_ref)]) + key_ref + payload


def _unframe(blob: bytes) -> tuple[bytes, bytes]:
    if len(blob) < 2 or blob[0] != _FORMAT_VERSION:
        raise DecryptionError("unknown ciphertext format")
    ref_len = blob[1]
    return blob[2 : 2 + ref_len], blob[2 + ref_len :]


class LocalAesGcmCipher:
    """AES-256-GCM with locally configured keys. Dev/CI only; deployed envs use ``AwsKmsEnvelopeCipher``.

    ``context`` is bound as AEAD associated data (e.g. ``b"totp:<factor_id>"``), so a ciphertext
    copied into another row or column fails to decrypt.
    """

    def __init__(self, keys: dict[str, bytes], active_key_ref: str) -> None:
        for ref, key in keys.items():
            if len(key) != 32:
                raise ValueError(f"key {ref!r} must be 32 bytes")
        if active_key_ref not in keys:
            raise ValueError("active key not configured")
        self._keys = keys
        self._active = active_key_ref

    def encrypt(self, plaintext: bytes, *, context: bytes) -> bytes:
        nonce = os.urandom(_NONCE_LEN)
        sealed = AESGCM(self._keys[self._active]).encrypt(nonce, plaintext, context)
        return _frame(self._active.encode(), nonce + sealed)

    def decrypt(self, ciphertext: bytes, *, context: bytes) -> bytes:
        key_ref, payload = _unframe(ciphertext)
        key = self._keys.get(key_ref.decode(errors="replace"))
        if key is None or len(payload) < _NONCE_LEN + 16:
            raise DecryptionError("unknown key or truncated ciphertext")
        try:
            return AESGCM(key).decrypt(payload[:_NONCE_LEN], payload[_NONCE_LEN:], context)
        except Exception as exc:  # InvalidTag
            raise DecryptionError("authentication failed") from exc


class AwsKmsEnvelopeCipher:  # pragma: no cover - exercised in staging (T-017), not in unit tests
    """Envelope encryption: a fresh KMS data key per value, wrapped by the CMK.

    Payload: ``len(wrapped_key)(2) | wrapped_key | nonce | aes-gcm(ciphertext||tag)``.
    The KMS encryption context carries ``context`` so CloudTrail shows what each decrypt was for.
    """

    def __init__(self, key_id: str, client: Any | None = None) -> None:
        import boto3  # noqa: PLC0415 - optional dependency

        self._key_id = key_id
        self._kms: Any = client or boto3.client("kms")

    def encrypt(self, plaintext: bytes, *, context: bytes) -> bytes:
        enc_ctx = {"tj": context.decode()}
        data_key = self._kms.generate_data_key(
            KeyId=self._key_id, KeySpec="AES_256", EncryptionContext=enc_ctx
        )
        nonce = os.urandom(_NONCE_LEN)
        sealed = AESGCM(data_key["Plaintext"]).encrypt(nonce, plaintext, context)
        wrapped: bytes = data_key["CiphertextBlob"]
        return _frame(b"aws-kms", len(wrapped).to_bytes(2, "big") + wrapped + nonce + sealed)

    def decrypt(self, ciphertext: bytes, *, context: bytes) -> bytes:
        _, payload = _unframe(ciphertext)
        n = int.from_bytes(payload[:2], "big")
        wrapped, rest = payload[2 : 2 + n], payload[2 + n :]
        key = self._kms.decrypt(CiphertextBlob=wrapped, EncryptionContext={"tj": context.decode()})[
            "Plaintext"
        ]
        try:
            return AESGCM(key).decrypt(rest[:_NONCE_LEN], rest[_NONCE_LEN:], context)
        except Exception as exc:
            raise DecryptionError("authentication failed") from exc


class BlindIndex:
    """Keyed HMAC for equality lookups on encrypted values (e.g. PAN uniqueness)."""

    def __init__(self, key: bytes) -> None:
        if len(key) < 32:
            raise ValueError("blind index key must be at least 32 bytes")
        self._key = key

    def compute(self, value: str, *, domain: str) -> bytes:
        normalised = value.strip().upper().encode()
        return hmac.new(self._key, domain.encode() + b"\x00" + normalised, hashlib.sha256).digest()
