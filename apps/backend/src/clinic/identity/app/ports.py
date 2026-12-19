"""What staff sign-in needs from outside: an identity provider (D-69).

The local provider (`infra/local_identity.py`) is the only one until the cloud work brings Amazon Cognito,
whose adapter then implements this port; the app service and the API do not change.
"""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol
from uuid import UUID

from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession


@dataclass(frozen=True, slots=True)
class CodeSent:
    attempt_id: UUID
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class Rejected:
    """Wrong password or no such account: the provider does not say which."""


@dataclass(frozen=True, slots=True)
class Locked:
    until: datetime


@dataclass(frozen=True, slots=True)
class TooManyCodes:
    """No further code for now. `retry_at` is set when only the pause between two codes is missing."""

    retry_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class WrongCode:
    attempts_left: int
    locked_until: datetime | None = None


@dataclass(frozen=True, slots=True)
class Gone:
    """The attempt is unknown, used, replaced or expired."""


@dataclass(frozen=True, slots=True)
class Proven:
    """Both factors were proven. `subject` is the person across hospitals."""

    attempt_id: UUID
    subject: str


@dataclass(frozen=True, slots=True)
class NewSession:
    session_id: UUID
    staff_user_id: UUID
    token_hash: bytes = field(repr=False)
    ip: str | None
    user_agent: str | None


class IdentityAccounts(Protocol):
    """The identity behind a staff account, changed inside the caller's transaction and tenant."""

    async def link(self, session: AsyncSession, staff_user_id: UUID, email: str) -> None:
        """Connect the account to the person who reads `email`; the same person for every hospital."""
        ...

    def link_is_taken(self, exc: DBAPIError) -> bool:
        """Whether `link` failed because the email or the account has another link in this hospital."""
        ...

    async def set_password(self, session: AsyncSession, staff_user_id: UUID, password_hash: str) -> None:
        """Set the person's password, for every hospital, and end what the old one opened."""
        ...

    async def disable(self, session: AsyncSession, staff_user_id: UUID) -> None:
        """Take the account's link away, and the identity with it when no other hospital uses it."""
        ...


class IdentityProvider(Protocol):
    """A method raises `ProviderUnavailable` when the provider, or the mail server behind it, is down."""

    async def begin(self, email: str, password: str) -> CodeSent | Rejected | Locked | TooManyCodes: ...

    async def resend(self, attempt_id: UUID) -> CodeSent | TooManyCodes | Gone: ...

    async def verify(self, attempt_id: UUID, code: str) -> Proven | WrongCode | Locked | Gone: ...

    async def open_session(self, session: AsyncSession, proof: Proven, new: NewSession) -> datetime | None:
        """Open a session from `proof` in the tenant of `session`'s transaction and return its end; None when
        the proof was used meanwhile or the account was disabled."""
        ...
