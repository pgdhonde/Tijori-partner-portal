"""Identifiers (T-007, REQ-AUTHZ-011).

Primary keys are UUIDv7 (time-ordered, non-sequential across the keyspace). Externally they are
rendered with a type prefix, e.g. ``org_01J9Z3...``, using Crockford base32 of the 128-bit value.
The prefix is cosmetic but validated: a wrong or malformed prefix behaves exactly like an unknown
ID, so callers cannot learn anything from the difference (REQ-AUTHZ-002).
"""

from __future__ import annotations

import os
import time
import uuid

_CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
_DECODE = {c: i for i, c in enumerate(_CROCKFORD)}
_ENCODED_LEN = 26  # ceil(128 / 5)


def uuid7() -> uuid.UUID:
    """RFC 9562 UUIDv7: 48-bit unix ms timestamp, version, variant, 74 random bits."""
    ms = time.time_ns() // 1_000_000
    rand = int.from_bytes(os.urandom(10), "big")  # 80 bits, 74 used
    value = (ms & ((1 << 48) - 1)) << 80
    value |= 0x7 << 76  # version 7
    value |= ((rand >> 68) & 0xFFF) << 64  # rand_a: 12 bits
    value |= 0b10 << 62  # RFC 4122 variant
    value |= rand & ((1 << 62) - 1)  # rand_b: 62 bits
    return uuid.UUID(int=value)


def encode_id(prefix: str, value: uuid.UUID) -> str:
    n = value.int
    chars = []
    for _ in range(_ENCODED_LEN):
        chars.append(_CROCKFORD[n & 0x1F])
        n >>= 5
    return f"{prefix}_{''.join(reversed(chars))}"


def decode_id(prefix: str, external: str) -> uuid.UUID | None:
    """Return the UUID, or ``None`` for anything malformed or with the wrong prefix."""
    head, sep, body = external.partition("_")
    if sep != "_" or head != prefix or len(body) != _ENCODED_LEN:
        return None
    n = 0
    for ch in body.upper():
        digit = _DECODE.get(ch)
        if digit is None:
            return None
        n = (n << 5) | digit
    if n >> 128:
        return None
    return uuid.UUID(int=n)


class Prefix:
    """Registered external ID prefixes (design §12.1)."""

    ORGANISATION = "org"
    BRANCH = "brn"
    TEAM = "team"
    USER = "pus"
    ROLE = "rol"
    SESSION = "ses"
    CHALLENGE = "chl"
    MFA_FACTOR = "mfa"
    DEVICE = "dev"
    FAMILY = "fam"
    FAMILY_LINK = "lnk"
    AUDIT_EVENT = "aud"
    FILE = "fil"
    VERIFICATION = "ver"
    AGREEMENT_TEMPLATE = "agt"
    TIER = "tier"
    BANK_ACCOUNT = "bnk"
    KEY = "key"
    KEY_CHALLENGE = "kch"
    PAIRING = "pair"
    ADMIN = "adm"
    CONSENT = "pcr"
    CONSENT_ITEM = "pci"
    GRANT = "pgr"
    SHARE = "shr"
    REQUEST = "irq"
    REQUEST_ITEM = "rqi"
    REWRAP = "rwr"
    TASK = "tsk"
    NOTIFICATION = "ntf"
    REFERRAL_LINK = "rfl"
    REFERRAL = "ref"
    CLICK = "clk"
    COMMISSION = "cme"
    COMMISSION_PLAN = "cpl"
    PLAN_ASSIGNMENT = "cpa"
    AUDIT_EXPORT = "aex"
    DSR = "dsr"
