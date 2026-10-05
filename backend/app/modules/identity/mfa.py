"""TOTP and recovery codes (T-034, REQ-AUTH-007, REQ-AUTH-008)."""

from __future__ import annotations

import secrets
import time

import pyotp
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

TOTP_STEP_S = 30
TOTP_DIGITS = 6
RECOVERY_CODE_COUNT = 10
_RECOVERY_ALPHABET = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"  # no 0/O/1/I


def new_totp_secret() -> str:
    return pyotp.random_base32(length=32)  # 160 bits


def provisioning_uri(secret: str, *, account: str, issuer: str) -> str:
    return pyotp.TOTP(secret, digits=TOTP_DIGITS, interval=TOTP_STEP_S).provisioning_uri(
        name=account, issuer_name=issuer
    )


def verify_totp(
    secret: str, code: str, *, last_used_step: int | None, now: float | None = None
) -> int | None:
    """Return the matched time step, or ``None``.

    Accepts the current step ±1 (RFC 6238 drift tolerance). A step at or before ``last_used_step``
    is rejected, so a code can never be replayed (REQ-AUTH-007).
    """
    code = code.strip().replace(" ", "")
    if len(code) != TOTP_DIGITS or not code.isdigit():
        return None
    totp = pyotp.TOTP(secret, digits=TOTP_DIGITS, interval=TOTP_STEP_S)
    current = int((now if now is not None else time.time()) // TOTP_STEP_S)
    for step in (current - 1, current, current + 1):
        if last_used_step is not None and step <= last_used_step:
            continue
        if secrets.compare_digest(totp.generate_otp(step), code):
            return step
    return None


def new_recovery_codes() -> list[str]:
    def one() -> str:
        raw = "".join(secrets.choice(_RECOVERY_ALPHABET) for _ in range(10))
        return f"{raw[:5]}-{raw[5:]}"

    return [one() for _ in range(RECOVERY_CODE_COUNT)]


def normalise_recovery_code(code: str) -> str:
    cleaned = "".join(ch for ch in code.upper() if ch.isalnum())
    return f"{cleaned[:5]}-{cleaned[5:]}" if len(cleaned) == 10 else cleaned


class RecoveryCodeHasher:
    def __init__(self, hasher: PasswordHasher) -> None:
        self._hasher = hasher

    def hash_all(self, codes: list[str]) -> list[str]:
        return [self._hasher.hash(c) for c in codes]

    def match(self, hashes: list[str], code: str) -> int | None:
        """Index of the matching unused code. Every hash is checked, so timing does not reveal position."""
        candidate = normalise_recovery_code(code)
        found: int | None = None
        for i, stored in enumerate(hashes):
            try:
                if self._hasher.verify(stored, candidate) and found is None:
                    found = i
            except (VerifyMismatchError, VerificationError, InvalidHashError):
                continue
        return found
