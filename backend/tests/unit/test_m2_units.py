"""Unit tests for M2 building blocks: identifier validators, JCS, fingerprints, config files."""

from __future__ import annotations

import json
import pathlib

import pytest
from hypothesis import given
from hypothesis import strategies as st

from app.core.errors import DomainError
from app.modules.keys import crypto_verify as cv
from app.modules.onboarding import requirements, validators
from app.modules.onboarding.models import AgreementKind, VerificationType
from app.modules.tiers.service import validate_entitlements

ALNUM = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
SEEDS = pathlib.Path(__file__).resolve().parents[2] / "seeds"

# ---------------------------------------------------------------- validators (T-051)


@pytest.mark.parametrize("value", ["ABCPE1234F", " abcpe1234f ", "AAATA1234Z"])
def test_pan_accepts_and_normalises(value: str) -> None:
    assert validators.pan(value) == value.strip().upper()


@pytest.mark.parametrize("value", ["ABCPE1234", "ABCXE1234F", "1BCPE1234F", "ABCPE12345"])
def test_pan_rejects(value: str) -> None:
    with pytest.raises(ValueError, match="valid 10-character PAN"):
        validators.pan(value)


pan_strategy = st.builds(
    lambda a, t, b, d, z: a + t + b + d + z,
    st.text(alphabet="ABCDEFGHIJKLMNOPQRSTUVWXYZ", min_size=3, max_size=3),
    st.sampled_from("ABCFGHLJPT"),
    st.text(alphabet="ABCDEFGHIJKLMNOPQRSTUVWXYZ", min_size=1, max_size=1),
    st.text(alphabet="0123456789", min_size=4, max_size=4),
    st.text(alphabet="ABCDEFGHIJKLMNOPQRSTUVWXYZ", min_size=1, max_size=1),
)


@given(
    state=st.integers(1, 38), pan=pan_strategy, entity=st.sampled_from("123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ")
)
def test_gstin_checksum_round_trip(state: int, pan: str, entity: str) -> None:
    body = f"{state:02d}{pan}{entity}Z"
    valid = body + validators.gstin_check_char(body)
    assert validators.gstin(valid) == valid
    assert validators.gstin_matches_pan(valid, pan)
    for wrong in ALNUM.replace(valid[-1], ""):
        with pytest.raises(ValueError, match="GSTIN"):
            validators.gstin(body + wrong)


def test_gstin_known_value() -> None:
    assert validators.gstin("27AAPFU0939F1ZV") == "27AAPFU0939F1ZV"


@pytest.mark.parametrize(
    ("fn", "good", "bad"),
    [
        (validators.cin_or_llpin, "U74999MH2015PTC123456", "U7499MH2015PTC123456"),
        (validators.cin_or_llpin, "AAB-1234", "AAB1234"),
        (validators.phone_e164, "+91 98765-43210", "9876543210"),
        (validators.ifsc, "hdfc0001234", "HDFC1001234"),
        (validators.pincode, "411001", "011001"),
        (validators.bank_account_number, "0012 3456 7890", "12AB34"),
        (validators.website, "https://rao.in/about", "http://rao.in"),
        (validators.website, "https://rao.in", "https://169.254.169.254"),
    ],
)
def test_other_validators(fn: object, good: str, bad: str) -> None:
    fn(good)  # type: ignore[operator]
    with pytest.raises(ValueError, match="Enter"):
        fn(bad)  # type: ignore[operator]


# ---------------------------------------------------------------- JCS and fingerprints (T-065)


def test_jcs_matches_rfc8785_examples() -> None:
    assert cv.jcs({"b": 2, "a": [True, None, "x"], "c": {"z": 1, "y": "é"}}) == (
        '{"a":[true,null,"x"],"b":2,"c":{"y":"é","z":1}}'.encode()
    )
    assert cv.jcs(' \n"') == '" \\n\\""'.encode()
    # Keys sort by UTF-16 code units: U+1D11E (surrogates D834 DD1E) sorts before U+FB33.
    assert cv.jcs({"דּ": 1, "\U0001d11e": 2}).startswith('{"\U0001d11e"'.encode())
    with pytest.raises(ValueError, match="floats"):
        cv.jcs({"x": 1.5})


def test_fingerprint_format() -> None:
    suite = cv.suite_of("TJ-SHARE-v1")
    fp = cv.fingerprint(suite, b"\x01" * 32, b"\x02" * 32)
    groups = fp.split(" ")
    assert len(groups) == 8
    assert all(len(g) == 4 for g in groups)
    assert fp != cv.fingerprint(cv.suite_of("TJ-SHARE-v1-P256"), b"\x01" * 32, b"\x02" * 32)  # suite bound


def test_unknown_suite_and_bad_points() -> None:
    with pytest.raises(cv.KeyMaterialError):
        cv.suite_of("TJ-SHARE-v0")
    suite = cv.suite_of("TJ-SHARE-v1")
    with pytest.raises(cv.KeyMaterialError):
        cv.check_public_keys(suite, b"\x00" * 32, b"\x00" * 32)  # low-order X25519 point
    p256 = cv.suite_of("TJ-SHARE-v1-P256")
    with pytest.raises(cv.KeyMaterialError):
        cv.check_public_keys(p256, b"\x04" + b"\x01" * 64, b"\x04" + b"\x01" * 64)  # not on the curve


@pytest.mark.parametrize(
    "payload",
    [
        {"private": 1},
        {"a": {"PrivKey": 1}},
        {"list": [{"secretValue": 1}]},
        {"jwk": {"kty": "OKP", "d": "x"}},
        {"note": "-----BEGIN EC PRIVATE KEY-----"},
    ],
)
def test_private_material_detector(payload: dict[str, object]) -> None:
    assert cv.find_private_material(payload) is not None


def test_private_material_detector_allows_public_payloads() -> None:
    assert (
        cv.find_private_material({"enc_public_key": "abc", "endorsement": {"type": "X", "by_key_id": "k"}})
        is None
    )


# ---------------------------------------------------------------- configuration files


def test_tier_seeds_match_the_entitlement_schema() -> None:
    for tier in json.loads((SEEDS / "tiers.v1.json").read_text(encoding="utf-8"))["tiers"]:
        validate_entitlements(tier["entitlements"])
    with pytest.raises(DomainError):
        validate_entitlements(
            {
                "max_team_users": 0,
                "max_branches": 1,
                "max_referral_links": 1,
                "max_active_families": 1,
                "features": [],
            }
        )


def test_requirements_reference_known_sections_and_verifications() -> None:
    raw = json.loads(requirements.PATH.read_text(encoding="utf-8"))
    for name in ["_default", *raw["partner_types"]]:
        req = requirements.for_type(name)
        assert set(req.sections) <= {"organisation", "contacts", "professional", "locations", "commercial"}
        assert set(req.verifications) <= set(VerificationType.ALL)
        assert "PAN" in req.verifications
        if req.registration_bodies:
            assert "professional" in req.sections
            assert "PROFESSIONAL_REGISTRATION" in req.verifications


def test_agreement_seeds_are_known_kinds() -> None:
    seeds = json.loads((SEEDS / "agreements.v1.json").read_text(encoding="utf-8"))["templates"]
    assert {t["kind"] for t in seeds} == set(AgreementKind.REQUIRED_FOR_APPROVAL)
    for t in seeds:
        assert (SEEDS / t["document"]).read_text(encoding="utf-8").startswith("# ")


def test_jcs_matches_the_vectors_shared_with_the_frontend() -> None:
    """The browser signs what core/crypto/jcs.dart produces; the server verifies against crypto_verify.jcs.
    Both run the same vectors, so a signature made in the browser always verifies here."""
    path = pathlib.Path(__file__).resolve().parents[3] / "frontend" / "test" / "fixtures" / "jcs_vectors.json"
    vectors = json.loads(path.read_text(encoding="utf-8"))["vectors"]
    assert len(vectors) >= 4
    for vector in vectors:
        assert cv.jcs(vector["input"]).decode("utf-8") == vector["canonical"]
