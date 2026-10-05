"""Verify device-key samples produced by the browser key code (T-066 cross-implementation check).

    node ../frontend/test/js/interop_check.cjs > signed.json
    python -m app.tools.verify_device_signatures signed.json

Checks, for each sample, that the public keys are valid for the suite, the fingerprint the
browser computed equals the server's, the private keys were non-extractable, and the signature
verifies with ``crypto_verify.verify``. Exits non-zero on any mismatch.
"""

from __future__ import annotations

import base64
import json
import sys

from app.modules.keys import crypto_verify as cv


def main(argv: list[str]) -> int:
    samples = json.loads(open(argv[1], encoding="utf-8").read())  # noqa: SIM115 - CLI tool
    failures = 0
    for sample in samples:
        suite = cv.suite_of(sample["suite"])
        enc = cv.b64url_decode(sample["enc_public_key"], field="enc")
        sig = cv.b64url_decode(sample["sig_public_key"], field="sig")
        cv.check_public_keys(suite, enc, sig)
        message = base64.urlsafe_b64decode(sample["message"] + "=" * (-len(sample["message"]) % 4))
        signature = cv.b64url_decode(sample["signature"], field="signature")
        checks = {
            "fingerprint": cv.fingerprint(suite, enc, sig) == sample["fingerprint"],
            "non_extractable": sample["non_extractable"] is True,
            "signature": cv.verify(suite, sig, message, signature),
        }
        failures += not all(checks.values())
        print(f"{suite.id}: {checks}")  # noqa: T201 - CLI output
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
