"""The committed browser share vectors still open with the Python reference client (T-102).

``frontend/test/js/share_check.cjs`` opens the same file with ``web/js/tj-keys.js``; together they
show both implementations agree on HPKE, the bindings and the content AAD.
"""

from __future__ import annotations

import json
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from tests.support.zk_client import HPKE, unb64

FIXTURE = Path(__file__).resolve().parents[3] / "frontend" / "test" / "fixtures" / "hpke_vectors.json"


def test_vectors_open_with_pyhpke() -> None:
    vectors = json.loads(FIXTURE.read_text(encoding="utf-8"))["vectors"]
    assert {v["suite"] for v in vectors} == {"TJ-SHARE-v1", "TJ-SHARE-v1-P256"}
    for v in vectors:
        suite = HPKE[v["suite"]]
        skr = suite.kem.deserialize_private_key(unb64(v["private_jwk"]["d"]))
        w = v["wrapped"]
        ctx = suite.create_recipient_context(unb64(w["hpke_enc"]), skr, info=unb64(w["hpke_info"]))
        dek = ctx.open(unb64(w["wrapped_dek"]), aad=w["aad"].encode())
        c = v["content"]
        assert AESGCM(dek).decrypt(unb64(c["nonce"]), unb64(c["ciphertext"]), unb64(c["aad"])) == unb64(
            v["plaintext"]
        )
