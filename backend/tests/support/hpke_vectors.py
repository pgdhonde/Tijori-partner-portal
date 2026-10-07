"""Generate cross-implementation share vectors for the browser (T-102).

    python -m tests.support.hpke_vectors > ../frontend/test/fixtures/hpke_vectors.json

Each vector is a share sealed by the Python reference client (pyhpke) for a throwaway test key.
``frontend/test/js/share_check.cjs`` opens them with ``web/js/tj-keys.js``; ``test_hpke_vectors``
checks the committed file still opens here. The private keys are test-only and generated fresh
on every run: they protect nothing.
"""

from __future__ import annotations

import json
import os
import sys
from typing import Any

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, x25519
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.modules.shares import bindings
from tests.support.zk_client import HPKE, b64

SHARE_ID = "shr_01J0000000000000000000000V"


def _jwk(suite: str) -> tuple[dict[str, str], bytes]:
    if suite == "TJ-SHARE-v1":
        sk = x25519.X25519PrivateKey.generate()
        raw = sk.private_bytes(
            serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption()
        )
        pub = sk.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
        return {"kty": "OKP", "crv": "X25519", "d": b64(raw), "x": b64(pub)}, pub
    ek = ec.generate_private_key(ec.SECP256R1())
    nums = ek.private_numbers()
    pub = ek.public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
    )
    return {
        "kty": "EC",
        "crv": "P-256",
        "d": b64(nums.private_value.to_bytes(32, "big")),
        "x": b64(nums.public_numbers.x.to_bytes(32, "big")),
        "y": b64(nums.public_numbers.y.to_bytes(32, "big")),
    }, pub


def vector(suite: str, plaintext: bytes) -> dict[str, Any]:
    jwk, pub = _jwk(suite)
    dek = AESGCM.generate_key(bit_length=256)
    info = bindings.hpke_info(
        crypto_version=suite,
        share_id=SHARE_ID,
        consent_item_id="pci_01J0000000000000000000000V",
        recipient_key_id="key_01J0000000000000000000000V",
    )
    enc, sender = HPKE[suite].create_sender_context(HPKE[suite].kem.deserialize_public_key(pub), info=info)
    wrapped = sender.seal(dek, aad=SHARE_ID.encode())
    aad = bindings.content_aad(
        crypto_version="TJ-SHARE-v1",
        share_id=SHARE_ID,
        family_id="lnk_01J0000000000000000000000V",
        object_kind="DOCUMENT",
        object_ref="vault:doc:1",
        schema_version="cat-schema-2026.09",
    )
    nonce = os.urandom(12)
    return {
        "suite": suite,
        "private_jwk": jwk,
        "wrapped": {
            "suite": suite,
            "hpke_enc": b64(enc),
            "wrapped_dek": b64(wrapped),
            "hpke_info": b64(info),
            "aad": SHARE_ID,
        },
        "content": {
            "nonce": b64(nonce),
            "aad": b64(aad),
            "ciphertext": b64(AESGCM(dek).encrypt(nonce, plaintext, aad)),
        },
        "plaintext": b64(plaintext),
    }


def main() -> None:
    vectors = [
        vector("TJ-SHARE-v1", b"%PDF-1.7 sale deed, page 1"),
        vector("TJ-SHARE-v1-P256", '{"property.lawyer_contact":"A. Shah, +91 98…"}'.encode()),
    ]
    sys.stdout.write(json.dumps({"vectors": vectors}, indent=2) + "\n")


if __name__ == "__main__":
    main()
