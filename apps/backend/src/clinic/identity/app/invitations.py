"""Invitations: how an account gets its work email and its password (P3-S03-T01, T02; backend LLD 7.3).

An administrator only names the address. The person who can read that mailbox sets the password, and only then
is the account linked to the identity behind the email. So no hospital can attach somebody else's identity, or
set the password of a person who also works elsewhere, by typing their address.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Final
from uuid import UUID

import structlog
from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from clinic.db.models import Organisation, StaffUser
from clinic.identity.app.ports import IdentityAccounts
from clinic.identity.domain.invitation import (
    INVITATION_LIFETIME,
    InvitationToken,
    new_invitation_token,
    read_invitation_token,
)
from clinic.identity.infra.models import StaffInvitation
from clinic.identity.infra.staff_accounts import StaffAccount
from clinic.identity.infra.staff_sessions import SqlStaffSessions
from clinic.services.audit import AuditService
from clinic.shared.db.unit_of_work import SessionSource, UnitOfWork
from clinic.shared.errors import Conflict, InvitationInvalid, ProviderUnavailable, RateLimited
from clinic.shared.mail import Mail, MailSender, MailUnavailableError
from clinic.shared.observability import new_request_id, request_id_var
from clinic.shared.passwords import hash_password
from clinic.shared.tenancy import Actor, TenantContext, current_tenant

log = structlog.get_logger(__name__)

SEND_AGAIN_AFTER: Final = timedelta(seconds=60)
INVALID: Final = "This invitation has ended or was used. Ask your administrator for a new one."
_INVITEE: Final = Actor(kind="system", audit_id="staff-invitation")


@dataclass(frozen=True, slots=True)
class PendingMail:
    """An invitation that is stored; the mail goes out after the transaction."""

    mail: Mail
    expires_at: datetime
    token_hash: bytes


@dataclass(frozen=True, slots=True)
class OpenInvitation:
    hospital: str
    display_name: str
    email: str
    expires_at: datetime


class Invitations:
    def __init__(
        self,
        sessions: SessionSource,
        identities: IdentityAccounts,
        store: SqlStaffSessions,
        *,
        secret: bytes,
        mail: MailSender,
        staff_app_origin: str | None,
    ) -> None:
        self._sessions = sessions
        self._identities = identities
        self._store = store
        self._secret = secret
        self._mail = mail
        self._origin = staff_app_origin

    async def prepare(
        self, uow: UnitOfWork, account: StaffAccount, email: str, *, actor_id: UUID | None
    ) -> PendingMail:
        """Write the address and a new invitation inside the caller's transaction, which holds the person's
        row. The link that was sent before stops working."""
        if self._origin is None:
            raise ProviderUnavailable("Invitations are not set up here yet: STAFF_APP_ORIGIN is missing.")
        session = uow.session
        if not account.active:
            raise Conflict("This account is switched off.")
        if await self._store.tenants_of(session, account.user_id):
            raise Conflict("This person already signs in with a work email.")
        recent = await session.scalar(
            select(func.count()).where(
                StaffInvitation.staff_user_id == account.user_id,
                StaffInvitation.created_at > func.now() - SEND_AGAIN_AFTER,
            )
        )
        if recent:
            raise RateLimited("An invitation was sent a moment ago. Please wait a minute.")
        values = {"email": email, "invited_at": func.now(), "version": StaffUser.version + 1}
        try:
            async with session.begin_nested():
                await session.execute(
                    update(StaffUser)
                    .where(StaffUser.id == account.user_id)
                    .values(**values, updated_by=actor_id)
                )
        except IntegrityError as exc:
            raise Conflict("Another staff member of this hospital has that email.") from exc
        await withdraw(session, account.user_id)
        token = new_invitation_token(self._secret, uow.context.tenant_id)
        invitation = StaffInvitation(
            staff_user_id=account.user_id,
            token_hash=token.hash,
            email=email,
            expires_at=func.now() + INVITATION_LIFETIME,
            created_by=actor_id,
        )
        session.add(invitation)
        await session.flush()
        await session.refresh(invitation, ["expires_at"])
        hospital = await session.scalar(select(Organisation.display_name)) or "Your hospital"
        letter = self._letter(email, account.display_name, hospital, token)
        return PendingMail(letter, invitation.expires_at, token.hash)

    async def send(self, pending: PendingMail) -> None:
        """Mail the link. If that fails nobody has it, so the invitation is removed: it must neither work
        nor hold back the next attempt as a recent one."""
        try:
            await self._mail.send(pending.mail)
        except MailUnavailableError:
            async with UnitOfWork(self._sessions, current_tenant()) as uow:
                await uow.session.execute(
                    delete(StaffInvitation).where(StaffInvitation.token_hash == pending.token_hash)
                )
            raise ProviderUnavailable(
                "The invitation mail could not be sent. Please send it again in a few minutes."
            ) from None

    async def look(self, text: str) -> OpenInvitation:
        """What the invitation page shows before a password is typed."""
        async with self._opened(text, lock=False) as (session, invitation, user):
            hospital = await session.scalar(select(Organisation.display_name)) or ""
            return OpenInvitation(hospital, user.display_name, invitation.email, invitation.expires_at)

    async def accept(self, text: str, password: str) -> None:
        """Link the account to the identity behind the email and set that identity's password.

        The row lock lets one of two clicks through; the second finds the invitation used. The Phase 1
        password is removed, for it would open the account without a code.
        """
        password_hash = await hash_password(password)
        async with self._opened(text, lock=True) as (session, invitation, user):
            try:
                await self._identities.link(session, user.id, invitation.email)
            except DBAPIError as exc:
                if not self._identities.link_is_taken(exc):
                    raise
                raise Conflict("This email already belongs to another account of this hospital.") from exc
            await self._identities.set_password(session, user.id, password_hash)
            await self._store.revoke(session, user.id, "admin")
            user.password_hash = None
            invitation.consumed_at = func.now()
            AuditService.record(
                session,
                actor_type="staff",
                actor_id=str(user.id),
                action="staff.invitation_accepted",
                args={"staff_user_id": str(user.id)},
                result="OK",
                patient_id=None,
                latency_ms=None,
            )

    @asynccontextmanager
    async def _opened(
        self, text: str, *, lock: bool
    ) -> AsyncIterator[tuple[AsyncSession, StaffInvitation, StaffUser]]:
        token = read_invitation_token(self._secret, text)
        if token is None:
            raise self._refused("unreadable")
        context = TenantContext(
            tenant_id=token.tenant_id,
            actor=_INVITEE,
            source="staff",
            request_id=request_id_var.get() or new_request_id(),
        )
        async with UnitOfWork(self._sessions, context) as uow:
            query = (
                select(StaffInvitation, StaffUser)
                .join(StaffUser, StaffUser.id == StaffInvitation.staff_user_id)
                .where(
                    StaffInvitation.token_hash == token.hash,
                    StaffInvitation.consumed_at.is_(None),
                    StaffInvitation.revoked_at.is_(None),
                    StaffInvitation.expires_at > func.now(),
                    StaffUser.active.is_(True),
                )
            )
            found = (await uow.session.execute(query.with_for_update() if lock else query)).first()
            if found is None:
                raise self._refused("ended")
            yield uow.session, found[0], found[1]

    @staticmethod
    def _refused(reason: str) -> InvitationInvalid:
        log.warning("invitation_refused", reason=reason)
        return InvitationInvalid(INVALID)

    def _letter(self, email: str, name: str, hospital: str, token: InvitationToken) -> Mail:
        # The token sits behind the "#", so no server, proxy or referrer on the way ever sees it.
        link = f"{self._origin}/accept-invitation#{token.text}"
        days = INVITATION_LIFETIME.days
        text = (
            f"Hello {name},\n\n"
            f"{hospital} invites you to sign in to SlotSense AI with this email address.\n"
            f"Open this link within {days} days and choose a password:\n\n{link}\n\n"
            "After that, each sign-in asks for your password and a code that we send to this address.\n"
            "If you did not expect this, do nothing: the link stops working by itself.\n"
        )
        return Mail(email, f"{hospital}: your SlotSense AI account", text)


async def withdraw(session: AsyncSession, staff_user_id: UUID) -> None:
    """End the invitations of one person that are still open."""
    await session.execute(
        update(StaffInvitation)
        .where(
            StaffInvitation.staff_user_id == staff_user_id,
            StaffInvitation.consumed_at.is_(None),
            StaffInvitation.revoked_at.is_(None),
        )
        .values(revoked_at=func.now())
    )
