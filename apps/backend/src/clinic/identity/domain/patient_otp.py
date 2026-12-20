"""Rules of every patient one-time code and of the patient web session (P8-S03; frontend LLD 12.9; backend LLD
7.4). One policy for every patient OTP: sign-in, profile claim, family consent and family change.

The limits that must hold against parallel requests (attempts, the lock, single use, codes per hour) are kept
by row locks in the database; see `clinic.identity.infra.patient_otp`.
"""

import hashlib
import hmac
import secrets
from datetime import timedelta
from typing import Final, Literal
from uuid import UUID

import phonenumbers

from clinic.domain.patients import InvalidPhoneError, normalise_phone

CODE_DIGITS: Final = 6
CODE_LIFETIME: Final = timedelta(minutes=5)
MAX_ATTEMPTS: Final = 3
LOCKOUT: Final = timedelta(minutes=15)
CODES_PER_HOUR: Final = 5
CODE_WINDOW: Final = timedelta(hours=1)

SESSION_IDLE: Final = timedelta(minutes=30)
SESSION_ABSOLUTE: Final = timedelta(hours=2)
TOUCH_AFTER: Final = timedelta(minutes=1)  # last_seen_at is written at most this often
# Marks a patient session token; a staff token starts with s2. (identity/domain/sign_in.py).
SESSION_PREFIX: Final = "pt."
# Indian mobile numbers are typed without +91 on the patient app and at the desk.
DEFAULT_REGION: Final = "IN"

type OtpPurpose = Literal["patient_login", "profile_claim", "family_consent", "family_change"]
type OtpChannel = Literal["whatsapp", "sms"]


class NotAMobileNumberError(ValueError):
    """The value is not a mobile number that can receive a code."""


def mobile_number(raw: str) -> str:
    """The E.164 form of a mobile number, as the blind index of `phone` takes it (data LLD 5.6)."""
    try:
        e164 = normalise_phone(raw, DEFAULT_REGION)
    except InvalidPhoneError as exc:
        raise NotAMobileNumberError("not a phone number") from exc
    kind = phonenumbers.number_type(phonenumbers.parse(e164))
    if kind not in (phonenumbers.PhoneNumberType.MOBILE, phonenumbers.PhoneNumberType.FIXED_LINE_OR_MOBILE):
        raise NotAMobileNumberError("not a mobile number")
    return e164


def last4(e164: str) -> str:
    """What logs, audit rows and screens show of a number (NFR-PRIV-8)."""
    return e164[-4:]


def new_code() -> str:
    return f"{secrets.randbelow(10**CODE_DIGITS):0{CODE_DIGITS}}"


def new_salt() -> bytes:
    return secrets.token_bytes(16)


def code_hash(secret: bytes, challenge_id: UUID, salt: bytes, code: str) -> bytes:
    """Keyed and bound to its challenge: a million codes are quickly tried against a plain hash."""
    message = b"patient-otp-v1\0" + challenge_id.bytes + salt + code.encode()
    return hmac.digest(secret, message, hashlib.sha256)


def codes_match(secret: bytes, challenge_id: UUID, salt: bytes, code: str, stored: bytes) -> bool:
    return hmac.compare_digest(code_hash(secret, challenge_id, salt, code), stored)


def new_session_token() -> str:
    return SESSION_PREFIX + secrets.token_urlsafe(32)


def session_token_hash(token: str) -> bytes:
    return hashlib.sha256(token.encode()).digest()
