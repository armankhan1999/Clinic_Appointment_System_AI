"""Rules of the email-code sign-in (P3-S01, P3-S02; D-69, D-77).

The limits that must hold against parallel requests (tries, locks, single use) are in platform revision p006.
"""

import hashlib
import hmac
import secrets
from datetime import timedelta
from typing import Final
from uuid import UUID

SESSION_ABSOLUTE: Final = timedelta(hours=12)
SESSION_IDLE: Final = timedelta(minutes=60)
TOUCH_AFTER: Final = timedelta(minutes=1)  # last_seen_at is written at most this often
CODE_DIGITS: Final = 6
RESEND_AFTER: Final = timedelta(seconds=30)  # as renew_staff_sign_in_code (p006)
MAX_EMAIL_LENGTH: Final = 254
# Marks a session of platform.staff_sessions. A Phase 1 token has no dot, so one look tells them apart.
SESSION_PREFIX: Final = "s2."


def normalise_email(value: str) -> str | None:
    """The address as it is stored, or None when it cannot be one. Delivery is what proves an address."""
    email = value.strip().lower()
    local, at, domain = email.rpartition("@")
    plausible = (
        bool(local and at and "." in domain.strip("."))
        and len(email) <= MAX_EMAIL_LENGTH
        and email.isascii()
        and email.isprintable()
        and not any(char in email for char in ' ,;:<>()[]"\\')
        and "@" not in local
    )
    return email if plausible else None


def new_code() -> str:
    return f"{secrets.randbelow(10**CODE_DIGITS):0{CODE_DIGITS}}"


def new_session_token() -> str:
    return SESSION_PREFIX + secrets.token_urlsafe(32)


def is_platform_session(token: str) -> bool:
    return token.startswith(SESSION_PREFIX)


def lock_key(secret: bytes, email: str) -> bytes:
    """Names the failure counter of an email, known or not, without storing the email."""
    return hmac.digest(secret, b"staff-sign-in-lock-v1\0" + email.encode(), hashlib.sha256)


def code_hash(secret: bytes, attempt_id: UUID, code: str) -> bytes:
    """Keyed, because a million codes are quickly tried against a plain hash; bound to its own attempt."""
    return hmac.digest(secret, b"staff-sign-in-code-v1\0" + attempt_id.bytes + code.encode(), hashlib.sha256)
