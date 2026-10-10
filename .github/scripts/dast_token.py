"""Sign in the dedicated staging scan account and print an access token (T-131).

Used by .github/workflows/dast.yml only. Credentials come from GitHub secrets
(DAST_EMAIL, DAST_PASSWORD, DAST_TOTP_SECRET) for an account that exists only in staging, holds
the Viewer role in a synthetic organisation, and has no access to real data.
"""

from __future__ import annotations

import json
import os
import sys
import urllib.request

import pyotp


def post(url: str, body: dict[str, str]) -> dict[str, object]:
    req = urllib.request.Request(
        url, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"}, method="POST"
    )
    with urllib.request.urlopen(req, timeout=15) as resp:  # noqa: S310 - fixed https staging URL
        result: dict[str, object] = json.loads(resp.read())
        return result


def main() -> None:
    base = os.environ["DAST_TARGET"].rstrip("/") + "/api/v1/partner"
    if not base.startswith("https://"):
        sys.exit("DAST_TARGET must be https")
    first = post(f"{base}/auth/login", {"email": os.environ["DAST_EMAIL"], "password": os.environ["DAST_PASSWORD"]})
    second = post(
        f"{base}/auth/mfa/verify",
        {
            "challenge_id": str(first["challenge_id"]),
            "method": "TOTP",
            "code": pyotp.TOTP(os.environ["DAST_TOTP_SECRET"]).now(),
        },
    )
    print(second["access_token"])  # masked by the workflow before use


if __name__ == "__main__":
    main()
