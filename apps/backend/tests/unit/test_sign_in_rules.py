"""The email-code sign-in before it reaches the database (P3-S01, P3-S02)."""

from uuid import uuid7

import pytest

from clinic.identity.domain.sign_in import (
    code_hash,
    is_platform_session,
    lock_key,
    new_code,
    new_session_token,
    normalise_email,
)

SECRET = b"unit-test-secret-of-at-least-32-bytes"


@pytest.mark.parametrize(
    ("typed", "stored"),
    [
        (" Asha@Sunrise.Example ", "asha@sunrise.example"),
        ("asha.rao+desk@mail.sunrise.in", "asha.rao+desk@mail.sunrise.in"),
        ("asha", None),
        ("asha@localhost", None),
        ("@sunrise.in", None),
        ("a@b@sunrise.in", None),
        ("asha@sunrise.in\nBcc: other@evil.example", None),
        ("Asha <asha@sunrise.in>", None),
        ("asha,other@sunrise.in", None),
        ("আশা@sunrise.in", None),
        ("a" * 250 + "@b.in", None),
    ],
)
def test_an_email_is_stored_in_one_form_or_refused(typed: str, stored: str | None) -> None:
    assert normalise_email(typed) == stored


def test_a_code_is_six_digits_and_its_hash_fits_one_attempt_only() -> None:
    codes = {new_code() for _ in range(50)}
    assert all(len(code) == 6 and code.isdecimal() for code in codes)
    assert len(codes) > 40
    attempt = uuid7()
    digest = code_hash(SECRET, attempt, "012345")
    assert len(digest) == 32
    assert digest != code_hash(SECRET, uuid7(), "012345")
    assert digest != code_hash(SECRET, attempt, "012346")
    assert digest != code_hash(SECRET + b"x", attempt, "012345")


def test_the_lock_key_hides_the_email_and_differs_per_secret() -> None:
    key = lock_key(SECRET, "asha@sunrise.in")
    assert len(key) == 32
    assert key == lock_key(SECRET, "asha@sunrise.in")
    assert len({key, lock_key(SECRET, "nila@sunrise.in"), lock_key(b"y" * 32, "asha@sunrise.in")}) == 3


def test_a_platform_session_token_is_told_from_a_phase1_one() -> None:
    token = new_session_token()
    assert is_platform_session(token)
    assert len(token) > 43
    assert token != new_session_token()
    assert not is_platform_session("Phase1_token-urlsafe_has-no-dot")
