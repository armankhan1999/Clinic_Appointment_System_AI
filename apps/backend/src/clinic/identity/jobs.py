"""Identity jobs, run by an operator through `scripts/`: moving tenant 1's username accounts to a work email
(P3-S03-T01), and a hospital's first chain admin."""

from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final, Literal
from uuid import UUID

import structlog
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from clinic.config import Settings
from clinic.db.models import Organisation, StaffUser
from clinic.identity.app.invitations import Invitations, PendingMail
from clinic.identity.app.staff_directory import StaffDirectory
from clinic.identity.domain.grants import Assignment
from clinic.identity.domain.permissions import PHASE1_ROLE_TEMPLATES
from clinic.identity.infra.models import StaffInvitation
from clinic.identity.wiring import account_services
from clinic.services.audit import AuditService
from clinic.shared.db.unit_of_work import SessionSource, UnitOfWork
from clinic.shared.errors import Conflict, ProviderUnavailable
from clinic.shared.mail import MailSender
from clinic.shared.tenancy import current_tenant

log = structlog.get_logger(__name__)

JOB: Final = "identity.migrate_phase1_staff"
FIRST_ADMIN_JOB: Final = "identity.first_chain_admin"
CHAIN_ADMIN: Final = "chain_admin"

type Outcome = Literal["migrated", "already", "inactive", "no_email", "email_taken", "mail_failed"]


@dataclass(frozen=True, slots=True)
class MigratedStaff:
    staff_user_id: UUID
    username: str
    outcome: Outcome


class Phase1StaffMigration:
    """Give each active Phase 1 account its role as a membership and send it an invitation.

    No password leaves the database: the person chooses a new one through the link. Until then the Phase 1
    sign-in keeps working. The job can run again at any time; it leaves finished and invited people alone.
    """

    def __init__(self, sessions: SessionSource, directory: StaffDirectory, invitations: Invitations) -> None:
        self._sessions = sessions
        self._directory = directory
        self._invitations = invitations

    async def run(self, emails: Mapping[str, str]) -> list[MigratedStaff]:
        """`emails` gives an address for a username; an account that has one already needs no entry."""
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            people = list(
                await uow.session.execute(
                    select(StaffUser.id, StaffUser.username)
                    .where(StaffUser.username.is_not(None), StaffUser.role.is_not(None))
                    .order_by(StaffUser.username)
                )
            )
        report = []
        for staff_id, username in people:
            if username is None:  # the query leaves these out; the column itself may be empty
                continue
            outcome = await self._migrate(staff_id, emails.get(username))
            report.append(MigratedStaff(staff_id, username, outcome))
        counts: Counter[str] = Counter(each.outcome for each in report)
        log.info("phase1_staff_migrated", **counts)
        return report

    async def _migrate(self, staff_id: UUID, email: str | None) -> Outcome:
        """One person in one transaction, so a failure stops nobody else."""
        try:
            async with UnitOfWork(self._sessions, current_tenant()) as uow:
                step = await self._prepare(uow, staff_id, email)
        except Conflict:
            return "email_taken"
        if not isinstance(step, PendingMail):
            return step
        try:
            await self._invitations.send(step)
        except ProviderUnavailable:
            return "mail_failed"  # the invitation is gone again, so the next run sends one
        return "migrated"

    async def _prepare(self, uow: UnitOfWork, staff_id: UUID, email: str | None) -> PendingMail | Outcome:
        account = await self._directory.lock_one(uow.session, staff_id)
        if account is None or not account.active:
            return "inactive"
        if await self._directory.is_linked(uow.session, staff_id) or await self._is_invited(uow, staff_id):
            return "already"
        address = email or account.email
        if address is None:
            return "no_email"
        role = PHASE1_ROLE_TEMPLATES[account.role]
        if not account.has_memberships:
            await self._directory.write_first_roles(uow, account, [Assignment(role)])
        pending = await self._invitations.prepare(uow, account, address, actor_id=None)
        AuditService.record(
            uow.session,
            actor_type="system",
            actor_id=JOB,
            action="staff.migrated",
            args={"staff_user_id": str(staff_id), "role": role},
            result="OK",
            patient_id=None,
            latency_ms=None,
        )
        return pending

    @staticmethod
    async def _is_invited(uow: UnitOfWork, staff_id: UUID) -> bool:
        open_invitation = select(StaffInvitation.id).where(
            StaffInvitation.staff_user_id == staff_id,
            StaffInvitation.consumed_at.is_(None),
            StaffInvitation.revoked_at.is_(None),
            StaffInvitation.expires_at > func.now(),
        )
        return await uow.session.scalar(open_invitation.limit(1)) is not None


class FirstChainAdmin:
    """Give a hospital its first chain admin. Every later one comes from the staff screen, where only a chain
    admin can make another."""

    def __init__(self, sessions: SessionSource, directory: StaffDirectory, invitations: Invitations) -> None:
        self._sessions = sessions
        self._directory = directory
        self._invitations = invitations

    async def run(self, email: str, display_name: str) -> UUID:
        """Answers the account. An existing one with that address keeps its other roles."""
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            # Two commands at once would both find no chain admin; the hospital's one row lets them queue.
            await uow.session.execute(select(Organisation.tenant_id).with_for_update())
            if await self._directory.has_holder(uow.session, CHAIN_ADMIN):
                raise Conflict("This hospital has a chain admin. They invite others on the staff screen.")
            staff_id = await uow.session.scalar(select(StaffUser.id).where(StaffUser.email == email))
            if staff_id is None:
                person = StaffUser(display_name=display_name, email=email)
                uow.session.add(person)
                await uow.session.flush()
                staff_id = person.id
            account = await self._directory.lock_one(uow.session, staff_id)
            if account is None or not account.active:
                raise Conflict("The account with that email is switched off.")
            held = [Assignment(g.role, g.branch_id, g.department_id) for g in account.access.grants]
            await self._directory.write_first_roles(uow, account, [*held, Assignment(CHAIN_ADMIN)])
            await self._directory.end_sessions(uow, staff_id, "role_changed")
            pending = None
            if not await self._directory.is_linked(uow.session, staff_id):
                pending = await self._invitations.prepare(uow, account, email, actor_id=None)
            AuditService.record(
                uow.session,
                actor_type="system",
                actor_id=FIRST_ADMIN_JOB,
                action="membership.granted",
                args={"staff_user_id": str(staff_id), "role": CHAIN_ADMIN},
                result="OK",
                patient_id=None,
                latency_ms=None,
            )
        if pending is not None:
            await self._invitations.send(pending)
        return staff_id


@dataclass(frozen=True, slots=True)
class StaffJobs:
    phase1_migration: Phase1StaffMigration
    first_chain_admin: FirstChainAdmin


def staff_jobs(settings: Settings, sessions: async_sessionmaker[AsyncSession], mail: MailSender) -> StaffJobs:
    """The jobs with what they need, for a script."""
    parts = account_services(settings, sessions, mail)
    return StaffJobs(
        Phase1StaffMigration(sessions, parts.directory, parts.invitations),
        FirstChainAdmin(sessions, parts.directory, parts.invitations),
    )
