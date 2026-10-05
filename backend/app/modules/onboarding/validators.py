"""Indian business identifier validators (T-051, REQ-ORG-003).

All validators take the user's raw input, normalise it (trim, upper-case, drop internal spaces)
and return the canonical value, or raise ``ValueError`` with a message safe to show to the user.
Only format and checksum are checked here; whether the identifier really belongs to the applicant
is the KYC provider's job (T-052).
"""

from __future__ import annotations

import re

PAN_RE = re.compile(r"^[A-Z]{3}[ABCFGHLJPT][A-Z][0-9]{4}[A-Z]$")
GSTIN_RE = re.compile(r"^[0-9]{2}[A-Z]{3}[ABCFGHLJPT][A-Z][0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]$")
CIN_RE = re.compile(r"^[LU][0-9]{5}[A-Z]{2}[0-9]{4}[A-Z]{3}[0-9]{6}$")
LLPIN_RE = re.compile(r"^[A-Z]{3}-[0-9]{4}$")
E164_RE = re.compile(r"^\+[1-9][0-9]{7,14}$")
IFSC_RE = re.compile(r"^[A-Z]{4}0[A-Z0-9]{6}$")
PINCODE_RE = re.compile(r"^[1-9][0-9]{5}$")
BANK_ACCOUNT_RE = re.compile(r"^[0-9]{9,18}$")

_GSTIN_CHARSET = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
# GST state codes 01-38 plus 97 (other territory) and 99 (centre jurisdiction).
_GST_STATE_CODES = frozenset({f"{n:02d}" for n in range(1, 39)} | {"97", "99"})


def _canonical(value: str) -> str:
    return "".join(value.split()).upper()


def pan(value: str) -> str:
    v = _canonical(value)
    if not PAN_RE.fullmatch(v):
        raise ValueError("Enter a valid 10-character PAN, for example ABCPE1234F.")
    return v


def gstin_check_char(first14: str) -> str:
    """GSTIN check character: Luhn mod 36 over the first 14 characters."""
    total = 0
    for i, ch in enumerate(first14):
        product = _GSTIN_CHARSET.index(ch) * (2 if i % 2 else 1)
        total += product // 36 + product % 36
    return _GSTIN_CHARSET[(36 - total % 36) % 36]


def gstin(value: str) -> str:
    v = _canonical(value)
    if not GSTIN_RE.fullmatch(v) or v[:2] not in _GST_STATE_CODES or gstin_check_char(v[:14]) != v[14]:
        raise ValueError("Enter a valid 15-character GSTIN.")
    return v


def gstin_matches_pan(gstin_value: str, pan_value: str) -> bool:
    """Characters 3-12 of a GSTIN are the holder's PAN."""
    return gstin_value[2:12] == pan_value


def cin_or_llpin(value: str) -> str:
    v = _canonical(value)
    if not (CIN_RE.fullmatch(v) or LLPIN_RE.fullmatch(v)):
        raise ValueError("Enter a valid 21-character CIN or an LLPIN such as AAB-1234.")
    return v


def phone_e164(value: str) -> str:
    v = re.sub(r"[\s\-()]", "", value.strip())
    if not E164_RE.fullmatch(v):
        raise ValueError("Enter the phone number in international format, for example +919876543210.")
    return v


def ifsc(value: str) -> str:
    v = _canonical(value)
    if not IFSC_RE.fullmatch(v):
        raise ValueError("Enter a valid 11-character IFSC, for example HDFC0001234.")
    return v


def pincode(value: str) -> str:
    v = _canonical(value)
    if not PINCODE_RE.fullmatch(v):
        raise ValueError("Enter a valid 6-digit PIN code.")
    return v


def bank_account_number(value: str) -> str:
    v = _canonical(value)
    if not BANK_ACCOUNT_RE.fullmatch(v):
        raise ValueError("Enter the account number using digits only (9 to 18 digits).")
    return v


def website(value: str) -> str:
    """Stored, never fetched (REQ-SEC-008). Only an https URL with a plain host name is accepted."""
    v = value.strip()
    if not re.fullmatch(r"https://[A-Za-z0-9.-]{1,253}\.[A-Za-z]{2,63}(/[^\s]{0,200})?", v):
        raise ValueError("Enter a website address starting with https://.")
    return v
