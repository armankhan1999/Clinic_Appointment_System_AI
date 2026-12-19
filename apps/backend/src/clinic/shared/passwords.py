"""argon2id password hashes, made and checked in a worker thread so the event loop never blocks."""

import asyncio
import secrets
from typing import Final

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

MIN_PASSWORD_LENGTH: Final = 12
MAX_PASSWORD_LENGTH: Final = 256

_hasher = PasswordHasher()  # argon2id with the library's current recommended parameters
# Compared when there is no account, so an unknown email costs the same work as a wrong password.
DUMMY_HASH: Final = _hasher.hash(secrets.token_urlsafe(16))


class WeakPasswordError(ValueError):
    """The password is shorter than MIN_PASSWORD_LENGTH."""


async def hash_password(password: str) -> str:
    if len(password) < MIN_PASSWORD_LENGTH:
        raise WeakPasswordError(f"passwords need at least {MIN_PASSWORD_LENGTH} characters")
    return await asyncio.to_thread(_hasher.hash, password)


async def verify_password(password_hash: str, password: str) -> bool:
    try:
        return await asyncio.to_thread(_hasher.verify, password_hash, password)
    except VerifyMismatchError, VerificationError, InvalidHashError:
        return False


def needs_rehash(password_hash: str) -> bool:
    return _hasher.check_needs_rehash(password_hash)
