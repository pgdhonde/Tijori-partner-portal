"""Reference zero-knowledge clients for tests (T-099).

``ReferenceCustomer`` does what the family's app does when it approves a share: encrypt the
object with a fresh AES-256-GCM data key, sign the manifest, and HPKE-wrap the data key to every
active key of every recipient. ``open_share`` does what the partner's browser does: unwrap with
the device's private key and decrypt. The server only ever sees what these send it, which is
exactly what the plaintext canary tests check.

Ciphertext layout matches WebCrypto: ``ct || tag``; the manifest repeats the 16-byte tag.
"""

from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass, field
from typing import Any

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from pyhpke import AEADId, CipherSuite, KDFId, KEMId

from app.core.clock import utcnow
from app.modules.keys.crypto_verify import jcs
from app.modules.shares import bindings
from tests.support.device_keys import FakeDevice

HPKE = {
    "TJ-SHARE-v1": CipherSuite.new(KEMId.DHKEM_X25519_HKDF_SHA256, KDFId.HKDF_SHA256, AEADId.AES256_GCM),
    "TJ-SHARE-v1-P256": CipherSuite.new(KEMId.DHKEM_P256_HKDF_SHA256, KDFId.HKDF_SHA256, AEADId.AES256_GCM),
}
b64 = bindings.b64encode
unb64 = bindings.b64decode


@dataclass
class SharePlan:
    """One object to share and the consent items it is released under."""

    object_ref: str
    plaintext: bytes
    item_ids: list[str]
    media_type: str = "application/pdf"
    object_kind: str = "DOCUMENT"
    inline: bool = True


@dataclass
class ReferenceCustomer:
    key_id: str = "ck_reference_customer_1"
    _sig: Ed25519PrivateKey = field(default_factory=Ed25519PrivateKey.generate)
    deks: dict[str, bytes] = field(default_factory=dict)  # share_id -> DEK (stays on the "device")

    def wrap(
        self, suite: str, enc_public_key: str, dek: bytes, info: bytes, share_id: str
    ) -> tuple[bytes, bytes]:
        pk = HPKE[suite].kem.deserialize_public_key(unb64(enc_public_key))
        enc, sender = HPKE[suite].create_sender_context(pk, info=info)
        return enc, sender.seal(dek, aad=share_id.encode())

    def seal_share(
        self, consent: dict[str, Any], prepared: dict[str, Any], plan: SharePlan, schema_version: str
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        """Encrypt one object and wrap its key for every active recipient key."""
        share_id = prepared["share_id"]
        dek = AESGCM.generate_key(bit_length=256)
        self.deks[share_id] = dek
        nonce = os.urandom(12)
        aad = bindings.content_aad(
            crypto_version="TJ-SHARE-v1",
            share_id=share_id,
            family_id=consent["family_ref"],
            object_kind=plan.object_kind,
            object_ref=plan.object_ref,
            schema_version=schema_version,
        )
        blob = AESGCM(dek).encrypt(nonce, plan.plaintext, aad)
        content = {
            "nonce": b64(nonce),
            "tag": b64(blob[-16:]),
            "length": len(blob),
            "sha256": hashlib.sha256(blob).hexdigest(),
            "storage": "INLINE" if plan.inline else "S3",
        }
        manifest = {
            "crypto_version": "TJ-SHARE-v1",
            "share_id": share_id,
            "family_id": consent["family_ref"],
            "consent_request_id": consent["id"],
            "object_kind": plan.object_kind,
            "object_ref": plan.object_ref,
            "schema_version": schema_version,
            "content": content,
            "issued_at": utcnow().isoformat(),
            "issuer_customer_key_id": self.key_id,
        }
        share = {
            "share_id": share_id,
            "item_ids": plan.item_ids,
            "manifest": manifest,
            "manifest_sig": b64(self._sig.sign(jcs(manifest))),
            "content": {k: content[k] for k in ("nonce", "tag", "length", "sha256")},
        }
        if plan.inline:
            share["inline_ciphertext"] = b64(blob)
        else:
            share["_blob"] = blob  # the test uploads it to the presigned URL; never sent in the decision
        wrapped = []
        for recipient in consent["recipients"]:
            for key in recipient["keys"]:
                info = bindings.hpke_info(
                    crypto_version=key["suite"],
                    share_id=share_id,
                    consent_item_id=plan.item_ids[0],
                    recipient_key_id=key["key_id"],
                )
                enc, ct = self.wrap(key["suite"], key["enc_public_key"], dek, info, share_id)
                wrapped.append(
                    {
                        "share_id": share_id,
                        "item_id": plan.item_ids[0],
                        "recipient_key_id": key["key_id"],
                        "hpke_enc": b64(enc),
                        "wrapped_dek": b64(ct),
                        "hpke_info": b64(info),
                    }
                )
        return share, wrapped

    def rewrap(self, req: dict[str, Any]) -> dict[str, str]:
        """Wrap an existing share's DEK for a recipient's new device (design §8.8)."""
        key = req["new_key"]
        info = bindings.hpke_info(
            crypto_version=key["suite"],
            share_id=req["share_id"],
            consent_item_id=req["consent_item_id"],
            recipient_key_id=key["key_id"],
        )
        enc, ct = self.wrap(
            key["suite"], key["enc_public_key"], self.deks[req["share_id"]], info, req["share_id"]
        )
        return {"hpke_enc": b64(enc), "wrapped_dek": b64(ct), "hpke_info": b64(info)}


def open_share(
    device: FakeDevice, meta: dict[str, Any], key: dict[str, Any], blob: bytes | None = None
) -> bytes:
    """The partner browser: unwrap the DEK with the device key, then decrypt and verify the AAD."""
    suite = HPKE[key["suite"]]
    skr = suite.kem.deserialize_private_key(device.enc_private_bytes())
    ctx = suite.create_recipient_context(unb64(key["hpke_enc"]), skr, info=unb64(key["hpke_info"]))
    dek = ctx.open(unb64(key["wrapped_dek"]), aad=key["aad"].encode())
    m = meta["manifest"]
    aad = bindings.content_aad(
        crypto_version=m["crypto_version"],
        share_id=m["share_id"],
        family_id=m["family_id"],
        object_kind=m["object_kind"],
        object_ref=m["object_ref"],
        schema_version=m["schema_version"],
    )
    data = blob if blob is not None else unb64(meta["inline_ciphertext"])
    return AESGCM(dek).decrypt(unb64(m["content"]["nonce"]), data, aad)
