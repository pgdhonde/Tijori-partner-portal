"""Canonical statements binding wrapped keys and ciphertext to their context (design §8.4).

The server never decrypts anything, but it does check that what a customer client uploaded is
*bound* to the right share, consent item and recipient key, so a wrapped key cannot be replayed
into another share or handed to another key (REQ-ZK-006).

Deviation from design §8.4 (recorded there): the HPKE ``info`` binds the **consent item**
rather than the grant, because grants are created by the decision itself and their IDs do not
exist yet when the customer client wraps.
"""

from __future__ import annotations

import base64
import binascii

from app.modules.keys.crypto_verify import jcs

ENC_LENGTHS = {"TJ-SHARE-v1": 32, "TJ-SHARE-v1-P256": 65}  # HPKE encapsulated key per KEM
WRAPPED_DEK_LENGTH = 32 + 16  # AES-256 key sealed with AES-256-GCM (tag 16)


def b64encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def b64decode(value: str) -> bytes:
    try:
        return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
    except (binascii.Error, ValueError):
        raise ValueError("invalid base64") from None


def hpke_info(*, crypto_version: str, share_id: str, consent_item_id: str, recipient_key_id: str) -> bytes:
    return jcs(
        {
            "crypto_version": crypto_version,
            "share_id": share_id,
            "consent_item_id": consent_item_id,
            "recipient_key_id": recipient_key_id,
        }
    )


def content_aad(
    *,
    crypto_version: str,
    share_id: str,
    family_id: str,
    object_kind: str,
    object_ref: str,
    schema_version: str,
) -> bytes:
    """AES-GCM associated data for share content (design §8.4)."""
    return jcs(
        {
            "crypto_version": crypto_version,
            "share_id": share_id,
            "family_id": family_id,
            "object_kind": object_kind,
            "object_ref": object_ref,
            "schema_version": schema_version,
        }
    )
