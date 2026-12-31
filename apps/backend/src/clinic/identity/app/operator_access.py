"""Operator sign-in to the operations console and the session behind its cookie (P3-S08-T03; backend LLD
7.5; D-69, D-71; control CTL-14).

An operator signs in with an email, a password and a 6-digit code emailed to them; the session is opened only
when the code is proven, so every session has its MFA time. A new token is made at every sign-in and stored
as a hash, so a token planted before a sign-in is worth nothing afterwards. Answers never say whether an email
belongs to an operator, and logs never hold an email, a code or a token.
"""

import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Final
from uuid import UUID

import structlog

from clinic.identity.domain.operator_sign_in import (
    SESSION_ABSOLUTE,
    SESSION_IDLE,
    code_hash,
    lock_key,
    new_code,
    new_session_token,
    token_hash,
)
from clinic.identity.infra.operator_sign_in import (
    ActiveGrant,
    LiveSession,
    NewOperatorSession,
    SqlOperatorSignIn,
)
from clinic.shared.errors import (
    AccountLocked,
    LoginStateInvalid,
    OtpInvalid,
    ProviderUnavailable,
    RateLimited,
    Unauthenticated,
)
from clinic.shared.mail import Mail, MailSender, MailUnavailableError
from clinic.shared.passwords import DUMMY_HASH, verify_password

log = structlog.get_logger(__name__)

LOCKED: Final = "Sign-in is locked after too many failed attempts. Please try again later."
START_AGAIN: Final = "This sign-in has ended. Please enter your email and password again."
UNAVAILABLE: Final = "Sign-in is unavailable right now; please try again in a few minutes."


@dataclass(frozen=True, slots=True)
class Client:
    """Where a request came from, for the session row and security events."""

    ip: str | None
    user_agent: str | None


@dataclass(frozen=True, slots=True)
class CodeSent:
    attempt_id: UUID
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class OperatorPrincipal:
    operator_id: UUID
    session_id: UUID
    email: str = field(repr=False)
    display_name: str
    role: str
    expires_at: datetime
    mfa_at: datetime


@dataclass(frozen=True, slots=True)
class OperatorSignedIn:
    token: str = field(repr=False)
    principal: OperatorPrincipal


def _principal(live: LiveSession) -> OperatorPrincipal:
    return OperatorPrincipal(
        live.operator_id,
        live.session_id,
        live.email,
        live.display_name,
        live.role,
        live.expires_at,
        live.mfa_at,
    )


class OperatorAccess:
    def __init__(self, store: SqlOperatorSignIn, *, secret: bytes, mail: MailSender) -> None:
        self._store = store
        self._secret = secret
        self._mail = mail

    async def begin_login(self, email: str, password: str, client: Client) -> CodeSent:
        key = lock_key(self._secret, email)
        begun = await self._store.begin(key, email)
        # The same hashing work for a locked, unknown and known email.
        right = await verify_password(begun.password_hash or DUMMY_HASH, password)
        if begun.locked_until is not None:
            raise self._locked(begun.locked_until, client)
        if not right or begun.operator_id is None:
            log.warning("ops.sign_in_rejected", step="password", client_ip=client.ip)
            raise Unauthenticated("Wrong email or password.")
        attempt_id, code = uuid.uuid7(), new_code()
        opened = await self._store.open(
            attempt_id, begun.operator_id, key, code_hash(self._secret, attempt_id, code)
        )
        if opened.outcome != "sent" or opened.expires_at is None:
            raise RateLimited("Too many codes were sent. Please try again in 15 minutes.")
        await self._send(email, code)
        return CodeSent(attempt_id, opened.expires_at)

    async def resend_code(self, attempt_id: UUID, client: Client) -> CodeSent:
        code = new_code()
        renewed = await self._store.renew(attempt_id, code_hash(self._secret, attempt_id, code))
        if renewed.outcome == "gone":
            raise self._rejected("resend", client)
        if renewed.outcome != "sent" or renewed.email is None or renewed.expires_at is None:
            extra = {} if renewed.retry_at is None else {"retry_at": renewed.retry_at.isoformat()}
            raise RateLimited("No new code can be sent right now.", **extra)
        await self._send(renewed.email, code)
        return CodeSent(attempt_id, renewed.expires_at)

    async def complete_login(
        self, attempt_id: UUID, code: str, client: Client, *, previous_token: str | None
    ) -> OperatorSignedIn:
        token, session_id = new_session_token(), uuid.uuid7()
        completed = await self._store.complete(
            attempt_id,
            code_hash(self._secret, attempt_id, code),
            NewOperatorSession(session_id, token_hash(token), client.ip, client.user_agent),
            absolute=SESSION_ABSOLUTE,
            idle=SESSION_IDLE,
        )
        match completed.outcome:
            case "signed_in":
                pass
            case "locked" if completed.locked_until is not None:
                raise self._locked(completed.locked_until, client)
            case "wrong" if completed.locked_until is not None:
                raise self._locked(completed.locked_until, client)
            case "wrong":
                log.warning("ops.sign_in_rejected", step="code", client_ip=client.ip)
                raise OtpInvalid("That code is not right.", attempts_left=completed.attempts_left)
            case _:
                raise self._rejected("verify", client)
        # A sign-in in a browser that still holds a session replaces it: one live session per browser.
        if previous_token:
            await self._store.end(token_hash(previous_token))
        live = await self._store.resolve(token_hash(token), SESSION_IDLE)
        if live is None:  # disabled between the code and this read
            raise self._rejected("finish", client)
        log.info("ops.signed_in", operator_id=str(live.operator_id), session_id=str(live.session_id))
        return OperatorSignedIn(token, _principal(live))

    async def authenticate(self, token: str) -> OperatorPrincipal | None:
        """The operator of a live session; the request counts as activity for the idle limit."""
        live = await self._store.resolve(token_hash(token), SESSION_IDLE)
        return None if live is None else _principal(live)

    async def logout(self, token: str) -> None:
        if await self._store.end(token_hash(token)):
            log.info("ops.signed_out")

    async def active_grants(self, principal: OperatorPrincipal) -> list[ActiveGrant]:
        return await self._store.active_grants(principal.operator_id)

    async def _send(self, email: str, code: str) -> None:
        text = (
            f"Your SlotSense AI operations console sign-in code is {code}.\n\n"
            "It works once, for 10 minutes. Nobody from SlotSense AI will ask you for it.\n"
            "If you did not try to sign in, someone has your password: tell the security team now.\n"
        )
        try:
            await self._mail.send(Mail(email, "Your SlotSense AI operations sign-in code", text))
        except MailUnavailableError:
            raise ProviderUnavailable(UNAVAILABLE) from None

    @staticmethod
    def _locked(until: datetime, client: Client) -> AccountLocked:
        log.warning("ops.sign_in_locked", client_ip=client.ip, user_agent=client.user_agent)
        return AccountLocked(LOCKED, locked_until=until.isoformat())

    @staticmethod
    def _rejected(step: str, client: Client) -> LoginStateInvalid:
        log.warning("ops.sign_in_rejected", step=step, client_ip=client.ip, user_agent=client.user_agent)
        return LoginStateInvalid(START_AGAIN)
