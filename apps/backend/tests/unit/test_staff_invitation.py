"""The invitation token, the name of a browser and the email file, without a database."""

import base64
import uuid
from pathlib import Path

import pytest
from migrate_phase1_staff import EmailFileError, read_emails

from clinic.identity.domain.devices import device_name
from clinic.identity.domain.invitation import TOKEN_CHARS, new_invitation_token, read_invitation_token

SECRET = b"a-secret-for-tests-only-0123456789"
TENANT = uuid.UUID("0193f6c2-7d1e-7000-8000-0000000000aa")


def test_a_token_names_its_hospital_and_only_this_server_can_make_one() -> None:
    token = new_invitation_token(SECRET, TENANT)
    assert len(token.text) == TOKEN_CHARS
    assert read_invitation_token(SECRET, token.text) == token
    assert read_invitation_token(b"another secret", token.text) is None
    assert token.text not in repr(token)
    raw = bytearray(base64.urlsafe_b64decode(token.text + "=="))
    for position in (0, 20, 60):  # the hospital, the random part, the tag
        changed = raw.copy()
        changed[position] ^= 1
        text = base64.urlsafe_b64encode(changed).rstrip(b"=").decode()
        assert read_invitation_token(SECRET, text) is None
    assert new_invitation_token(SECRET, TENANT).hash != token.hash


@pytest.mark.parametrize("text", ["", "x" * TOKEN_CHARS, "é" * TOKEN_CHARS, "A" * 10_000])
def test_anything_else_is_no_token(text: str) -> None:
    assert read_invitation_token(SECRET, text) is None


def test_a_second_spelling_of_the_same_bytes_is_refused() -> None:
    text = new_invitation_token(SECRET, TENANT).text
    raw = base64.urlsafe_b64decode(text + "==")
    alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"
    others = [
        text[:-1] + last
        for last in alphabet
        if last != text[-1] and base64.urlsafe_b64decode(text[:-1] + last + "==") == raw
    ]
    assert others, "the last character has spare bits"
    assert [read_invitation_token(SECRET, each) for each in others] == [None] * len(others)


@pytest.mark.parametrize(
    ("user_agent", "name"),
    [
        (
            "Mozilla/5.0 (Windows NT 10.0) AppleWebKit/537.36 Chrome/140.0 Safari/537.36 Edg/140.0",
            "Edge on Windows",
        ),
        (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 15) Version/19.0 Safari/605.1.15",
            "Safari on Mac",
        ),
        ("Mozilla/5.0 (Linux; Android 16) Chrome/140.0 Mobile Safari/537.36", "Chrome on Android"),
        ("Mozilla/5.0 (X11; Linux x86_64; rv:140.0) Gecko/20100101 Firefox/140.0", "Firefox on Linux"),
        ("<script>alert(1)</script>", None),
        ("", None),
        (None, None),
    ],
)
def test_a_browser_gets_a_short_known_name(user_agent: str | None, name: str | None) -> None:
    assert device_name(user_agent) == name


def test_the_email_file_is_read_whole_or_not_at_all(tmp_path: Path) -> None:
    file = tmp_path / "emails.csv"
    file.write_text("username,email\n Desk.One , Desk.One@Clinic.Example\n", encoding="utf-8-sig")
    assert read_emails(file) == {"desk.one": "desk.one@clinic.example"}
    for bad in (
        "name,email\na,a@b.example\n",
        "username,email\na,not-an-address\n",
        "username,email\na,a@b.example\nb,a@b.example\n",
        "username,email\na,a@b.example\nA,c@b.example\n",
    ):
        file.write_text(bad, encoding="utf-8")
        with pytest.raises(EmailFileError) as refused:
            read_emails(file)
        assert "@" not in str(refused.value), "an address never reaches the terminal log"
