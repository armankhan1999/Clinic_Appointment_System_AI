"""The local identity provider: email, password and an emailed code, over platform revision p006 (D-77)."""

import uuid
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import DateTime, Integer, Uuid, cast, column, func, select
from sqlalchemy.dialects.postgresql import INET
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from clinic.identity.app.ports import (
    CodeSent,
    Gone,
    Locked,
    NewSession,
    Proven,
    Rejected,
    TooManyCodes,
    WrongCode,
)
from clinic.identity.domain.sign_in import SESSION_ABSOLUTE, code_hash, lock_key, new_code
from clinic.shared.db import is_missing_tenant_context, platform_call
from clinic.shared.db.unit_of_work import SessionSource
from clinic.shared.db.unreachable import database_sqlstate
from clinic.shared.errors import ProviderUnavailable
from clinic.shared.mail import Mail, MailSender, MailUnavailableError
from clinic.shared.passwords import DUMMY_HASH, verify_password

UNAVAILABLE = "Sign-in is unavailable right now; please try again in a few minutes."
_INSUFFICIENT_PRIVILEGE = "42501"
_UNIQUE_VIOLATION = "23505"
_TIME = DateTime(timezone=True)


def refused_by_platform(exc: DBAPIError) -> bool:
    """A platform function refused the call itself, for example for an account disabled a moment ago."""
    return database_sqlstate(exc) == _INSUFFICIENT_PRIVILEGE and not is_missing_tenant_context(exc)


class LocalIdentityProvider:
    """Implements `IdentityProvider`. Limits and single use are enforced by the database functions."""

    def __init__(
        self, sessions: SessionSource, platform_schema: str, *, secret: bytes, mail: MailSender
    ) -> None:
        self._sessions = sessions
        self._functions: Any = getattr(func, platform_schema)
        self._secret = secret
        self._mail = mail

    async def begin(self, email: str, password: str) -> CodeSent | Rejected | Locked | TooManyCodes:
        key = lock_key(self._secret, email)
        [begun] = await self._call(
            self._functions.begin_staff_sign_in(key, email),
            column("locked_until", _TIME),
            column("identity_id", Uuid),
            column("password_hash"),
        )
        # The same hashing work for a locked, unknown and known email.
        right = await verify_password(begun.password_hash or DUMMY_HASH, password)
        if begun.locked_until is not None:
            return Locked(begun.locked_until)
        if not right or begun.identity_id is None:
            return Rejected()
        attempt_id, code = uuid.uuid7(), new_code()
        [opened] = await self._call(
            self._functions.open_staff_sign_in(
                attempt_id, begun.identity_id, key, code_hash(self._secret, attempt_id, code)
            ),
            column("outcome"),
            column("expires_at", _TIME),
        )
        if opened.outcome != "sent":
            return TooManyCodes()
        await self._send(email, code)
        return CodeSent(attempt_id, opened.expires_at)

    async def resend(self, attempt_id: UUID) -> CodeSent | TooManyCodes | Gone:
        code = new_code()
        [renewed] = await self._call(
            self._functions.renew_staff_sign_in_code(attempt_id, code_hash(self._secret, attempt_id, code)),
            column("outcome"),
            column("email"),
            column("expires_at", _TIME),
            column("retry_at", _TIME),
        )
        if renewed.outcome == "gone":
            return Gone()
        if renewed.outcome != "sent":
            return TooManyCodes(renewed.retry_at)
        await self._send(renewed.email, code)
        return CodeSent(attempt_id, renewed.expires_at)

    async def verify(self, attempt_id: UUID, code: str) -> Proven | WrongCode | Locked | Gone:
        [checked] = await self._call(
            self._functions.verify_staff_sign_in_code(attempt_id, code_hash(self._secret, attempt_id, code)),
            column("outcome"),
            column("subject"),
            column("attempts_left", Integer),
            column("locked_until", _TIME),
        )
        match checked.outcome:
            case "verified":
                return Proven(attempt_id, checked.subject)
            case "locked":
                return Locked(checked.locked_until)
            case "wrong":
                return WrongCode(checked.attempts_left, checked.locked_until)
            case _:
                return Gone()

    async def open_session(self, session: AsyncSession, proof: Proven, new: NewSession) -> datetime | None:
        finish = self._functions.finish_staff_sign_in(
            proof.attempt_id,
            new.session_id,
            new.staff_user_id,
            new.token_hash,
            None,
            SESSION_ABSOLUTE,
            cast(new.ip, INET),
            new.user_agent,
            type_=_TIME,
        )
        try:
            expires_at: datetime | None = await session.scalar(select(finish))
        except DBAPIError as exc:
            if not refused_by_platform(exc):
                raise
            return None
        return expires_at

    async def _call(self, function: Any, *columns: Any) -> Any:
        return await platform_call(self._sessions, select(function.table_valued(*columns).alias("answer")))

    async def _send(self, email: str, code: str) -> None:
        text = (
            f"Your SlotSense AI sign-in code is {code}.\n\n"
            "It works once, for 10 minutes. Nobody from SlotSense AI or your hospital will ask you for it.\n"
            "If you did not try to sign in, someone has your password: tell your administrator.\n"
        )
        try:
            await self._mail.send(Mail(email, "Your SlotSense AI sign-in code", text))
        except MailUnavailableError:
            raise ProviderUnavailable(UNAVAILABLE) from None


class LocalIdentityAccounts:
    """Implements `IdentityAccounts` over platform revision p006."""

    def __init__(self, platform_schema: str) -> None:
        self._functions: Any = getattr(func, platform_schema)

    async def link(self, session: AsyncSession, staff_user_id: UUID, email: str) -> None:
        await session.execute(select(self._functions.link_staff_identity(staff_user_id, email)))

    def link_is_taken(self, exc: DBAPIError) -> bool:
        return database_sqlstate(exc) == _UNIQUE_VIOLATION

    async def set_password(self, session: AsyncSession, staff_user_id: UUID, password_hash: str) -> None:
        await session.execute(
            select(self._functions.set_staff_identity_password(staff_user_id, password_hash))
        )

    async def disable(self, session: AsyncSession, staff_user_id: UUID) -> None:
        await session.execute(select(self._functions.disable_staff_identity(staff_user_id)))
