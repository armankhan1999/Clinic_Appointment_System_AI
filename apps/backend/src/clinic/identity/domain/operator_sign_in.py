"""Rules of operator sign-in to the operations console (P3-S08-T03; D-69, D-71; frontend LLD 12.8, 13.6).

Operators sign in like staff, with a password and an emailed code, but every key here is their own: a staff
lock, code or CSRF token never fits an operator's, and the other way round. The limits that must hold against
parallel requests (tries, locks, single use) are in platform revision p015.
"""

import hashlib
import hmac
import secrets
from datetime import timedelta
from typing import Final
from uuid import UUID

# Frontend LLD 13.6 (Proposed): 15 minutes idle, 8 hours absolute. p002 and p015 refuse anything longer.
SESSION_ABSOLUTE: Final = timedelta(hours=8)
SESSION_IDLE: Final = timedelta(minutes=15)
CODE_DIGITS: Final = 6
RESEND_AFTER: Final = timedelta(seconds=30)  # as renew_operator_sign_in_code (p015)
MAX_USER_AGENT: Final = 300


def new_code() -> str:
    return f"{secrets.randbelow(10**CODE_DIGITS):0{CODE_DIGITS}}"


def new_session_token() -> str:
    """256 random bits; only its SHA-256 is stored."""
    return secrets.token_urlsafe(32)


def token_hash(token: str) -> bytes:
    return hashlib.sha256(token.encode()).digest()


def lock_key(secret: bytes, email: str) -> bytes:
    """Names the failure counter of an email, known or not, without storing the email."""
    return hmac.digest(secret, b"operator-sign-in-lock-v1\0" + email.encode(), hashlib.sha256)


def code_hash(secret: bytes, attempt_id: UUID, code: str) -> bytes:
    """Keyed, because a million codes are quickly tried against a plain hash; bound to its own attempt."""
    return hmac.digest(
        secret, b"operator-sign-in-code-v1\0" + attempt_id.bytes + code.encode(), hashlib.sha256
    )


def csrf_token_for(session_token: str) -> str:
    """Bound to the session and needing no storage, as the staff token (services/staff_auth.py)."""
    return hmac.new(session_token.encode(), b"slotsense-ops-csrf-v1", hashlib.sha256).hexdigest()


def csrf_matches(session_token: str, presented: str | None) -> bool:
    return presented is not None and hmac.compare_digest(csrf_token_for(session_token), presented)
