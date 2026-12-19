"""The rules of a patient one-time code and session token (P8-S03; frontend LLD 12.9)."""

import uuid

import phonenumbers
import pytest

from clinic.compliance.infra.audit_log import FORBIDDEN_KEYS, _check_keys
from clinic.identity.domain.patient_otp import (
    CODE_DIGITS,
    NotAMobileNumberError,
    code_hash,
    codes_match,
    last4,
    mobile_number,
    new_code,
    new_session_token,
    session_token_hash,
)
from clinic.services.audit import ForbiddenAuditFieldError

SECRET = b"unit-test-secret"


def example(region: str, kind: int) -> phonenumbers.PhoneNumber:
    number = phonenumbers.example_number_for_type(region, kind)
    assert number is not None
    return number


def test_an_indian_mobile_number_is_taken_as_typed_and_kept_as_e164() -> None:
    mobile = example("IN", phonenumbers.PhoneNumberType.MOBILE)
    e164 = phonenumbers.format_number(mobile, phonenumbers.PhoneNumberFormat.E164)
    national = str(mobile.national_number)
    for typed in (national, f"0{national}", f"{national[:5]} {national[5:]}", e164):
        assert mobile_number(typed) == e164
    assert last4(e164) == e164[-4:]


@pytest.mark.parametrize(
    "typed",
    [
        "12345",
        "not a number",
        "011 2345 6789",  # a Delhi landline: valid, but no code reaches it (IN's example is ambiguous)
    ],
)
def test_what_cannot_receive_a_code_is_refused(typed: str) -> None:
    with pytest.raises(NotAMobileNumberError):
        mobile_number(typed)


def test_a_code_has_six_digits_and_its_hash_is_bound_to_its_challenge_and_salt() -> None:
    codes = {new_code() for _ in range(200)}
    assert all(len(code) == CODE_DIGITS and code.isdigit() for code in codes)
    assert len(codes) > 150
    challenge, other = uuid.uuid7(), uuid.uuid7()
    salt = b"s" * 16
    stored = code_hash(SECRET, challenge, salt, "123456")
    assert codes_match(SECRET, challenge, salt, "123456", stored)
    assert not codes_match(SECRET, challenge, salt, "123457", stored)
    assert not codes_match(SECRET, other, salt, "123456", stored)
    assert not codes_match(SECRET, challenge, b"t" * 16, "123456", stored)
    assert not codes_match(b"another secret", challenge, salt, "123456", stored)


def test_a_session_token_is_marked_long_and_stored_as_a_hash_only() -> None:
    token = new_session_token()
    assert token.startswith("pt.")
    assert len(token) > 40
    assert new_session_token() != token
    assert len(session_token_hash(token)) == 32
    assert token.encode() not in session_token_hash(token)


@pytest.mark.parametrize("key", ["phone", "otp", "full_name", "date_of_birth", "token", "email"])
def test_audit_args_never_carry_a_value_that_identifies_a_person_or_unlocks_a_session(key: str) -> None:
    assert key in FORBIDDEN_KEYS
    with pytest.raises(ForbiddenAuditFieldError):
        _check_keys({"outer": [{key: "x"}]})
    _check_keys({"outer": [{"destination_last4": "0123", "purpose": "patient_login"}]})
