"""HTTP-level helpers shared by the M2 integration tests: partner logins and admin tokens."""

from __future__ import annotations

import json
import uuid
from typing import Any

import jwt
from cryptography.hazmat.primitives.asymmetric import ec

from app.core.clock import utcnow
from tests.support.factories import SeedUser

Client = Any  # httpx2.AsyncClient
ADMIN_ISSUER = "https://admin-idp.test"


async def login(client: Client, user: SeedUser, *, step: int = 0) -> str:
    first = await client.post(
        "/api/v1/partner/auth/login", json={"email": user.email, "password": user.password}
    )
    assert first.status_code == 200, first.text
    body = first.json()
    if not body["mfa_required"]:
        return str(body["access_token"])
    second = await client.post(
        "/api/v1/partner/auth/mfa/verify",
        json={"challenge_id": body["challenge_id"], "method": "TOTP", "code": user.totp_now(step)},
    )
    assert second.status_code == 200, second.text
    return str(second.json()["access_token"])


def bearer(token: str, **extra: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}", **extra}


class AdminIdP:
    """A stand-in for the admin identity provider: signs ES256 admin tokens with its own key."""

    def __init__(self) -> None:
        self._key = ec.generate_private_key(ec.SECP256R1())
        self.kid = "admin-test-1"

    def jwks_json(self) -> str:
        jwk = json.loads(jwt.algorithms.ECAlgorithm.to_jwk(self._key.public_key()))
        jwk.update({"kid": self.kid, "use": "sig", "alg": "ES256"})
        return json.dumps({"keys": [jwk]})

    def token(
        self,
        roles: tuple[str, ...] = ("PARTNER_REVIEWER",),
        *,
        admin_id: uuid.UUID | None = None,
        audience: str = "admin",
        issuer: str = ADMIN_ISSUER,
        amr: tuple[str, ...] = ("pwd", "mfa"),
        lifetime_s: int = 600,
        key: ec.EllipticCurvePrivateKey | None = None,
    ) -> str:
        now = int(utcnow().timestamp())
        claims = {
            "iss": issuer,
            "aud": audience,
            "sub": str(admin_id or uuid.uuid4()),
            "iat": now,
            "exp": now + lifetime_s,
            "roles": list(roles),
            "amr": list(amr),
        }
        return jwt.encode(claims, key or self._key, algorithm="ES256", headers={"kid": self.kid})

    def headers(self, *roles: str, **kwargs: Any) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token(roles or ('PARTNER_REVIEWER',), **kwargs)}"}


CUSTOMER_ISSUER = "https://core-app.test"


class CustomerIdP:
    """Stand-in for the core platform's sign-in: issues customer tokens for a family."""

    def __init__(self) -> None:
        self._key = ec.generate_private_key(ec.SECP256R1())
        self.kid = "core-test-1"

    def jwks_json(self) -> str:
        jwk = json.loads(jwt.algorithms.ECAlgorithm.to_jwk(self._key.public_key()))
        jwk.update({"kid": self.kid, "use": "sig", "alg": "ES256"})
        return json.dumps({"keys": [jwk]})

    def token(
        self,
        family_id: uuid.UUID,
        *,
        customer_id: uuid.UUID | None = None,
        role: str = "OWNER",
        auth_age_s: int = 30,
        audience: str = "customer",
    ) -> str:
        now = int(utcnow().timestamp())
        claims = {
            "iss": CUSTOMER_ISSUER,
            "aud": audience,
            "sub": str(customer_id or uuid.uuid4()),
            "family_id": str(family_id),
            "family_role": role,
            "auth_time": now - auth_age_s,
            "iat": now,
            "exp": now + 600,
        }
        return jwt.encode(claims, self._key, algorithm="ES256", headers={"kid": self.kid})

    def headers(self, family_id: uuid.UUID, **kwargs: Any) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token(family_id, **kwargs)}"}
