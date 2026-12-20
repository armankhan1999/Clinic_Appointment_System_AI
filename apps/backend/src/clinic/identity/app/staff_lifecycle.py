"""What an administrator does to a staff account: invite, see and end its sessions, reset its second factor,
offboard it (P3-S02-T04, P3-S03-T02, P3-S06, P3-S07-T01; backend LLD 7.3).

Every change locks the administrator and the person in id order (`StaffDirectory.lock`), and is one
transaction with its audit row, its event and the end of the sessions.
"""

from collections.abc import Sequence
from datetime import datetime, timedelta
from uuid import UUID

from sqlalchemy import func, select, update

from clinic.db.models import StaffUser
from clinic.identity.app.access import StaffPrincipal
from clinic.identity.app.account_rules import manages
from clinic.identity.app.invitations import Invitations, withdraw
from clinic.identity.app.ports import IdentityAccounts
from clinic.identity.app.staff_directory import StaffDirectory, StaffMember
from clinic.identity.domain.grants import Assignment
from clinic.identity.domain.permissions import Permission
from clinic.identity.infra.staff_accounts import StaffAccount
from clinic.identity.infra.staff_sessions import OpenSession, SqlStaffSessions
from clinic.shared.db.unit_of_work import SessionSource, UnitOfWork
from clinic.shared.errors import FieldProblem, Forbidden, StepUpRequired, ValidationProblem
from clinic.shared.tenancy import current_tenant


class StaffLifecycle:
    def __init__(
        self,
        sessions: SessionSource,
        directory: StaffDirectory,
        store: SqlStaffSessions,
        identities: IdentityAccounts,
        invitations: Invitations,
        *,
        step_up_max_age: timedelta,
    ) -> None:
        self._sessions = sessions
        self._directory = directory
        self._store = store
        self._identities = identities
        self._invitations = invitations
        self._step_up_max_age = step_up_max_age

    # --- sessions ---

    async def sessions_of(self, principal: StaffPrincipal, staff_id: UUID) -> list[OpenSession]:
        principal.access.authorize(Permission.STAFF_MANAGE)
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            _, member = await self._directory.lock(uow.session, principal, staff_id)
            self._check_manages(principal, member)
            return await self._store.open_sessions(uow.session, staff_id)

    async def end_sessions_of(self, principal: StaffPrincipal, staff_id: UUID) -> None:
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            await self._lock(uow, principal, staff_id)
            ended = await self._directory.end_sessions(uow, staff_id, "admin")
            self._directory.audit(uow, principal, "session.revoked", staff_id, {"count": str(ended)})

    # --- second factor ---

    async def reset_mfa(self, principal: StaffPrincipal, staff_id: UUID) -> StaffMember:
        """Forget the second factor, so that the next sign-in enrols one again (P3-S02-AC3)."""
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            await self._require_fresh_sign_in(uow, principal)
            await self._lock(uow, principal, staff_id)
            await self._change(uow, principal, staff_id, mfa_factor=None, mfa_enrolled_at=None)
            await self._directory.end_sessions(uow, staff_id, "mfa_reset")
            self._directory.audit(uow, principal, "auth.mfa_reset", staff_id, {})
            return await self._directory.read(uow.session, principal, staff_id)

    # --- offboarding ---

    async def deactivate(self, principal: StaffPrincipal, staff_id: UUID) -> StaffMember:
        """End every role, session and open invitation of a leaver, and the identity itself when no other
        hospital uses it (P3-S07-AC1). A repeated call changes nothing more."""
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            await self._require_fresh_sign_in(uow, principal)
            member = await self._lock(uow, principal, staff_id)
            shown = await self._directory.read(uow.session, principal, staff_id)
            if not member.active:
                return shown
            await self._directory.end_roles(uow, principal.user_id, member)
            await self._change(uow, principal, staff_id, active=False, deprovisioned_at=func.now())
            await withdraw(uow.session, staff_id)
            # The sessions first: the function that ends them also finds the waiting sign-in by the link
            # that the next call removes.
            await self._directory.end_sessions(uow, staff_id, "offboarded")
            await self._identities.disable(uow.session, staff_id)
            self._directory.audit(uow, principal, "staff.offboarded", staff_id, {})
            # Without a role the person is out of a branch admin's sight, so the answer is what was shown.
            return StaffMember(
                shown.id,
                shown.display_name,
                shown.email,
                shown.username,
                active=False,
                roles=(),
                mfa_factor=shown.mfa_factor,
                last_sign_in_at=shown.last_sign_in_at,
                version=shown.version + 2,
                invitation_open=False,
                manageable=False,
            )

    # --- invitations ---

    async def invite_again(self, principal: StaffPrincipal, staff_id: UUID, email: str | None) -> datetime:
        """Invite an existing account: the first time with its address, later without one."""
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            member = await self._lock(uow, principal, staff_id)
            address = email or member.email
            if email is not None and email.casefold() != (member.email or "").casefold():
                # Sending someone's access to another mailbox is as strong as granting it.
                await self._require_fresh_sign_in(uow, principal)
            if address is None:
                raise ValidationProblem(
                    "Please enter the person's work email.",
                    [FieldProblem("/email", "required", "Enter their work email.")],
                )
            pending = await self._invitations.prepare(uow, member, address, actor_id=principal.user_id)
            self._directory.audit(uow, principal, "staff.invited", staff_id, {})
        await self._invitations.send(pending)
        return pending.expires_at

    async def invite_new(
        self, principal: StaffPrincipal, email: str, display_name: str, roles: Sequence[Assignment]
    ) -> tuple[UUID, datetime]:
        """A new account with its first roles. The same rules as a role change decide who may give them."""
        principal.access.authorize(Permission.STAFF_MANAGE)
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            account = await self._directory.create(
                uow, principal, email, display_name, roles, step_up=self._require_fresh_sign_in
            )
            pending = await self._invitations.prepare(uow, account, email, actor_id=principal.user_id)
            self._directory.audit(uow, principal, "staff.invited", account.user_id, {})
        await self._invitations.send(pending)
        return account.user_id, pending.expires_at

    # --- shared ---

    async def _lock(self, uow: UnitOfWork, principal: StaffPrincipal, staff_id: UUID) -> StaffAccount:
        principal.access.authorize(Permission.STAFF_MANAGE)
        if staff_id == principal.user_id:
            raise Forbidden("You cannot do this to your own account.")
        actor, member = await self._directory.lock(uow.session, principal, staff_id)
        if not manages(actor.access, member.access):
            raise Forbidden("This person holds a role that you do not manage. Ask a chain admin.")
        return member

    @staticmethod
    def _check_manages(principal: StaffPrincipal, member: StaffAccount) -> None:
        if not manages(principal.access, member.access):
            raise Forbidden("This person holds a role that you do not manage. Ask a chain admin.")

    @staticmethod
    async def _change(uow: UnitOfWork, principal: StaffPrincipal, staff_id: UUID, **values: object) -> None:
        await uow.session.execute(
            update(StaffUser)
            .where(StaffUser.id == staff_id)
            .values(**values, version=StaffUser.version + 1, updated_by=principal.user_id)
        )

    async def _require_fresh_sign_in(self, uow: UnitOfWork, principal: StaffPrincipal) -> None:
        """Both factors within the last minutes: an unattended screen cannot remove a colleague's access, or
        give one. Measured on the database clock, which stamped the proofs, so the app host's drift cannot
        stretch the window."""
        facts = principal.session
        proofs = [at for at in (facts.mfa_at, facts.reauth_at) if at] if facts else []
        now: datetime | None = await uow.session.scalar(select(func.now())) if proofs else None
        if not proofs or now is None or now - max(proofs) > self._step_up_max_age:
            raise StepUpRequired("Please sign in again to confirm this change.")
