"""Token formats (T-035, design §6.2).

Access tokens: ES256 JWTs carrying identity claims only (REQ-AUTH-022). They are verified
statelessly; whether the session is still alive is checked against PostgreSQL on every request.

Compound secrets (MFA challenges, refresh tokens, email links): ``<kind>1.<base64url(org|row|secret)>``.
The org ID lets the server set the RLS context *before* the lookup; the row ID makes the lookup a
primary-key read; only ``sha256(secret)`` is stored, compared in constant time. A tampered org or
row ID simply finds nothing.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta

import jwt
import orjson
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

from app.core.ids import uuid7

ISSUER = "tijori-partner"
ALGORITHM = "ES256"
SECRET_BYTES = 32


# ---------------------------------------------------------------- compound secrets


@dataclass(frozen=True)
class CompoundToken:
    kind: str
    org_id: uuid.UUID
    row_id: uuid.UUID
    secret: bytes

    def encode(self) -> str:
        raw = self.org_id.bytes + self.row_id.bytes + self.secret
        return f"{self.kind}1.{base64.urlsafe_b64encode(raw).rstrip(b'=').decode()}"

    @property
    def secret_hash(self) -> bytes:
        return hash_secret(self.secret)


def new_compound(kind: str, org_id: uuid.UUID, row_id: uuid.UUID | None = None) -> CompoundToken:
    return CompoundToken(kind, org_id, row_id or uuid7(), secrets.token_bytes(SECRET_BYTES))


def parse_compound(kind: str, value: str | None) -> CompoundToken | None:
    """Return the token parts, or ``None`` for anything malformed (callers treat it as invalid)."""
    if not value or len(value) > 200:
        return None
    head, sep, body = value.partition(".")
    if sep != "." or head != f"{kind}1":
        return None
    try:
        raw = base64.urlsafe_b64decode(body + "=" * (-len(body) % 4))
    except (ValueError, TypeError):
        return None
    if len(raw) != 32 + SECRET_BYTES:
        return None
    return CompoundToken(kind, uuid.UUID(bytes=raw[:16]), uuid.UUID(bytes=raw[16:32]), raw[32:])


def hash_secret(secret: bytes) -> bytes:
    return hashlib.sha256(secret).digest()


def secret_matches(stored_hash: bytes, presented: CompoundToken) -> bool:
    return hmac.compare_digest(stored_hash, presented.secret_hash)


# ---------------------------------------------------------------- access tokens


@dataclass(frozen=True)
class AccessClaims:
    user_id: uuid.UUID
    session_id: uuid.UUID
    org_id: uuid.UUID
    issued_at: datetime
    expires_at: datetime
    jti: str


class InvalidTokenError(Exception):
    pass


class JwtKeys:
    """ES256 signing keys keyed by ``kid``. The first key signs; every configured key verifies."""

    def __init__(self, pem_by_kid: dict[str, str]) -> None:
        if not pem_by_kid:
            raise ValueError("at least one JWT signing key is required")
        self._private: dict[str, ec.EllipticCurvePrivateKey] = {}
        for kid, pem in pem_by_kid.items():
            key = serialization.load_pem_private_key(pem.encode(), password=None)
            if not isinstance(key, ec.EllipticCurvePrivateKey) or key.curve.name != "secp256r1":
                raise ValueError(f"JWT key {kid!r} must be an EC P-256 private key")
            self._private[kid] = key
        self._signing_kid = next(iter(pem_by_kid))

    @classmethod
    def from_json(cls, payload: str) -> JwtKeys:
        data = orjson.loads(payload)
        if not isinstance(data, dict):
            raise ValueError("jwt_signing_keys must be a JSON object of {kid: pem}")
        return cls({str(k): str(v) for k, v in data.items()})

    @classmethod
    def generate_ephemeral(cls) -> JwtKeys:
        """Dev/CI only: a per-process key. Tokens do not survive restarts."""
        pem = ec.generate_private_key(ec.SECP256R1()).private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
        )
        return cls({f"dev-{secrets.token_hex(4)}": pem.decode()})

    def issue(
        self,
        *,
        user_id: uuid.UUID,
        session_id: uuid.UUID,
        org_id: uuid.UUID,
        audience: str,
        now: datetime,
        ttl: timedelta,
    ) -> str:
        claims = {
            "iss": ISSUER,
            "aud": audience,
            "sub": str(user_id),
            "sid": str(session_id),
            "org": str(org_id),
            "iat": int(now.timestamp()),
            "nbf": int(now.timestamp()),
            "exp": int((now + ttl).timestamp()),
            "jti": secrets.token_urlsafe(12),
        }
        return jwt.encode(
            claims, self._private[self._signing_kid], algorithm=ALGORITHM, headers={"kid": self._signing_kid}
        )

    def verify(self, token: str, *, audience: str, now: datetime) -> AccessClaims:
        try:
            header = jwt.get_unverified_header(token)
            if header.get("alg") != ALGORITHM:
                raise InvalidTokenError("algorithm")
            key = self._private.get(str(header.get("kid")))
            if key is None:
                raise InvalidTokenError("kid")
            data = jwt.decode(
                token,
                key.public_key(),
                algorithms=[ALGORITHM],  # never trust the header's alg alone
                audience=audience,
                issuer=ISSUER,
                options={
                    "require": ["exp", "iat", "nbf", "sub", "sid", "aud", "iss", "jti"],
                    "verify_iat": False,
                },
                leeway=5,
            )
            if data["exp"] < int(now.timestamp()) - 5:
                raise InvalidTokenError("expired")
            return AccessClaims(
                user_id=uuid.UUID(data["sub"]),
                session_id=uuid.UUID(data["sid"]),
                org_id=uuid.UUID(data["org"]),
                issued_at=datetime.fromtimestamp(data["iat"], tz=now.tzinfo),
                expires_at=datetime.fromtimestamp(data["exp"], tz=now.tzinfo),
                jti=str(data["jti"]),
            )
        except InvalidTokenError:
            raise
        except (jwt.PyJWTError, KeyError, ValueError, TypeError) as exc:
            raise InvalidTokenError("invalid") from exc
