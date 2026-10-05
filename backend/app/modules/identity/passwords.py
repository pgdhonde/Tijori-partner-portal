"""Password hashing and policy (T-032, REQ-AUTH-003, REQ-AUTH-004, REQ-AUTH-021).

The breached-password check (k-anonymity range query through the egress proxy) is a follow-up;
see tasks.md progress notes. Until then, policy enforces length and a zxcvbn strength score,
which includes common-password dictionaries.
"""

from __future__ import annotations

import secrets
from dataclasses import dataclass

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from zxcvbn import zxcvbn

from app.core.errors import FieldError

MIN_LENGTH = 12
MAX_LENGTH = 128
MIN_ZXCVBN_SCORE = 3


@dataclass(frozen=True)
class PasswordCheck:
    ok: bool
    errors: tuple[FieldError, ...] = ()


class PasswordService:
    def __init__(self, *, time_cost: int, memory_kib: int, parallelism: int) -> None:
        self._hasher = PasswordHasher(time_cost=time_cost, memory_cost=memory_kib, parallelism=parallelism)
        # Verified against when the email is unknown, so timing matches a real check (REQ-AUTH-004).
        self._dummy_hash = self._hasher.hash(secrets.token_urlsafe(24))

    def hash(self, password: str) -> str:
        return self._hasher.hash(password)

    def verify(self, stored_hash: str | None, password: str) -> bool:
        try:
            return self._hasher.verify(stored_hash or self._dummy_hash, password) and stored_hash is not None
        except (VerifyMismatchError, VerificationError, InvalidHashError):
            return False

    def verify_dummy(self, password: str) -> None:
        self.verify(None, password)

    def needs_rehash(self, stored_hash: str) -> bool:
        return self._hasher.check_needs_rehash(stored_hash)

    @staticmethod
    def check_policy(password: str, *, user_inputs: tuple[str, ...] = ()) -> PasswordCheck:
        if len(password) < MIN_LENGTH:
            return PasswordCheck(
                False, (FieldError("password", "too_short", f"Use at least {MIN_LENGTH} characters."),)
            )
        if len(password) > MAX_LENGTH:
            return PasswordCheck(
                False, (FieldError("password", "too_long", f"Use at most {MAX_LENGTH} characters."),)
            )
        result = zxcvbn(password[:100], user_inputs=list(user_inputs))
        if result["score"] < MIN_ZXCVBN_SCORE:
            return PasswordCheck(
                False,
                (
                    FieldError(
                        "password",
                        "too_weak",
                        "Choose a less predictable password, such as a longer passphrase.",
                    ),
                ),
            )
        return PasswordCheck(True)
