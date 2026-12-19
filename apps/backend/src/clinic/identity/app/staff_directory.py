"""The hospital's staff list and the roles they hold (P3-S05-T03, P3-S06; backend LLD 7.3).

Who sees whom: a person whose role lies in a place the caller's `staff.read` reaches. Who changes whom: the
caller must reach every role the change touches, and only a chain admin gives or takes a chain role. Nobody
changes their own roles, so a hospital cannot lose its last administrator this way.

Both staff rows are locked, in id order, and the caller's own roles are read again under the lock: an admin
whose role is taken away at the same moment cannot still hand out roles.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

import structlog
from sqlalchemy import exists, func, literal, or_, select, true, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from clinic.db.models import StaffUser
from clinic.identity.app.access import Access, Place, RoleGrant, StaffPrincipal
from clinic.identity.app.account_rules import manages
from clinic.identity.domain.grants import Assignment, is_chain_role
from clinic.identity.domain.permissions import Permission
from clinic.identity.infra.models import Membership
from clinic.identity.infra.scoping import within
from clinic.identity.infra.staff_accounts import SqlStaffAccounts, StaffAccount, live_membership
from clinic.identity.infra.staff_sessions import SqlStaffSessions
from clinic.identity.infra.tenant_roles import SqlTenantRoles, TenantRole
from clinic.org import contracts as org
from clinic.services.audit import AuditService
from clinic.shared.db.unit_of_work import SessionSource, UnitOfWork
from clinic.shared.errors import FieldProblem, Forbidden, NotFound, PreconditionFailed, ValidationProblem
from clinic.shared.events import SESSION_REVOKED
from clinic.shared.outbox import DomainEvent
from clinic.shared.tenancy import current_tenant

log = structlog.get_logger(__name__)


@dataclass(frozen=True, slots=True)
class StaffMember:
    id: UUID
    display_name: str
    email: str | None
    username: str | None
    active: bool
    roles: tuple[Assignment, ...]
    mfa_factor: str | None
    last_sign_in_at: datetime | None
    version: int
    # Whether the caller may change the account itself; the screen disables what would be refused.
    manageable: bool


@dataclass(frozen=True, slots=True)
class RoleOption:
    code: str
    name: str
    description: str
    permissions: tuple[str, ...]
    chain: bool  # works for the whole hospital; only a chain admin gives it
    grantable: bool  # somewhere, by the caller


class StaffDirectory:
    def __init__(
        self,
        sessions: SessionSource,
        accounts: SqlStaffAccounts,
        roles: SqlTenantRoles,
        store: SqlStaffSessions,
    ) -> None:
        self._sessions = sessions
        self._accounts = accounts
        self._roles = roles
        self._store = store

    # --- reads ---

    async def members(
        self, principal: StaffPrincipal, *, limit: int, after: UUID | None
    ) -> list[StaffMember]:
        """Up to `limit + 1` people by name; the extra one says that there are more."""
        reach = principal.access.authorize(Permission.STAFF_READ)
        visible = (
            true()
            if reach.everywhere
            else exists(
                select(literal(1)).where(
                    Membership.staff_user_id == StaffUser.id,
                    live_membership(),
                    within(reach, branch=Membership.branch_id, department=Membership.department_id),
                )
            )
        )
        name = func.lower(StaffUser.display_name)
        page = select(StaffUser.id).where(visible).order_by(name, StaffUser.id).limit(limit + 1)
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            if after is not None:
                last = await uow.session.scalar(select(name).where(StaffUser.id == after))
                page = page.where(or_(name > last, (name == last) & (StaffUser.id > after)))
            ids = list(await uow.session.scalars(page))
            accounts = await self._accounts.load_many(uow.session, ids)
        return [_member(accounts[staff_id], principal.access) for staff_id in ids]

    async def member(self, principal: StaffPrincipal, staff_id: UUID) -> StaffMember:
        principal.access.authorize(Permission.STAFF_READ)
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            account = await self._accounts.load(uow.session, staff_id)
        return _member(self._visible(principal.access, account), principal.access)

    async def role_options(self, principal: StaffPrincipal) -> list[RoleOption]:
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            await self._roles.copy_templates(uow.session)
            roles = await self._roles.all(uow.session)
        held = principal.access.permissions
        return [
            RoleOption(
                role.code,
                role.name,
                role.description,
                tuple(sorted(role.permissions)),
                is_chain_role(role.permissions),
                _needed(role) in held,
            )
            for role in roles
        ]

    # --- roles ---

    async def set_roles(
        self, principal: StaffPrincipal, staff_id: UUID, version: int, wanted: Sequence[Assignment]
    ) -> StaffMember:
        """Make `wanted` the person's roles. A change ends their sessions: nobody goes on working with a role
        that was taken away (P3-S06-AC3)."""
        principal.access.authorize(Permission.STAFF_ROLES_GRANT)
        if staff_id == principal.user_id:
            raise self._refused(Permission.STAFF_ROLES_GRANT, "You cannot change your own roles.")
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            actor, member = await self._lock(uow.session, principal, staff_id)
            if member.version != version:
                raise PreconditionFailed("This person was changed meanwhile. Please reload and try again.")
            await self._roles.copy_templates(uow.session)
            roles = {role.code: role for role in await self._roles.all(uow.session)}
            await self._check_assignments(uow.session, actor.access, roles, wanted)

            before = {_assignment(grant) for grant in member.access.grants}
            after = set(wanted)
            added, removed = after - before, before - after
            for each in (*added, *removed):
                if not _reaches(actor.access, roles[each.role], each):
                    raise self._refused(
                        _needed(roles[each.role]),
                        "You can give and take only roles of the branches you manage. "
                        "A chain admin can change the others.",
                    )
            if added or removed:
                await self._write(uow, principal.user_id, member, roles, after, removed)
                for action, changed in (("membership.granted", added), ("membership.revoked", removed)):
                    for each in sorted(changed, key=repr):
                        self._audit(uow, principal, action, staff_id, _audited(each))
                await self._end_sessions(uow, staff_id, "role_changed")
            account = await self._accounts.load(uow.session, staff_id)
        return _member(self._visible(principal.access, account), principal.access)

    async def _check_assignments(
        self,
        session: AsyncSession,
        access: Access,
        roles: dict[str, TenantRole],
        wanted: Sequence[Assignment],
    ) -> None:
        problems = [
            FieldProblem(f"/roles/{index}/role", "unknown_code", "There is no such role.")
            for index, each in enumerate(wanted)
            if each.role not in roles
        ]
        # An admin of one branch gets the 403 above for any other place, so only a hospital-wide one is told
        # that an id does not exist.
        if not problems and access.authorize(Permission.STAFF_ROLES_GRANT).everywhere:
            unknown = await org.unknown_places(
                session,
                {each.branch_id for each in wanted if each.branch_id},
                {each.department_id for each in wanted if each.department_id},
            )
            problems = [
                FieldProblem(f"/roles/{index}/{field}", "unknown_code", f"There is no such {label}.")
                for index, each in enumerate(wanted)
                for field, label, place_id in (
                    ("branch_id", "branch", each.branch_id),
                    ("department_id", "department", each.department_id),
                )
                if place_id in unknown
            ]
        if problems:
            raise ValidationProblem("Some roles cannot be given.", problems)

    @staticmethod
    async def _write(
        uow: UnitOfWork,
        actor_id: UUID,
        member: StaffAccount,
        roles: dict[str, TenantRole],
        after: set[Assignment],
        removed: set[Assignment],
    ) -> None:
        now = func.now()
        ended = {"status": "ended", "valid_to": now, "updated_by": actor_id, "updated_at": now}
        if removed and member.has_memberships:
            for each in removed:
                await uow.session.execute(
                    update(Membership)
                    .where(
                        Membership.staff_user_id == member.user_id,
                        Membership.role_id == roles[each.role].id,
                        Membership.branch_id.is_not_distinct_from(each.branch_id),
                        Membership.department_id.is_not_distinct_from(each.department_id),
                    )
                    .values(**ended, version=Membership.version + 1)
                )
        # Until now a Phase 1 account had its role without a row. The first change writes it down, also when
        # the role ends: without any row the Phase 1 role would go on counting.
        rows = [(each, "active") for each in after]
        if not member.has_memberships:
            rows += [(each, "ended") for each in removed]
        if rows:
            statement = insert(Membership).values(
                [
                    {
                        "staff_user_id": member.user_id,
                        "role_id": roles[each.role].id,
                        "branch_id": each.branch_id,
                        "department_id": each.department_id,
                        "status": status,
                        "valid_to": now if status == "ended" else None,
                        "created_by": actor_id,
                        "updated_by": actor_id,
                    }
                    for each, status in rows
                ]
            )
            # A role the person had before comes back on its old row.
            await uow.session.execute(
                statement.on_conflict_do_update(
                    constraint="uq_memberships_scope",
                    set_={
                        "status": statement.excluded.status,
                        "valid_from": now,
                        "valid_to": statement.excluded.valid_to,
                        "updated_by": actor_id,
                        "updated_at": now,
                        "version": Membership.version + 1,
                    },
                    where=Membership.status != statement.excluded.status,
                )
            )
        await uow.session.execute(
            update(StaffUser)
            .where(StaffUser.id == member.user_id)
            .values(version=StaffUser.version + 1, updated_by=actor_id)
        )

    # --- shared by every change ---

    async def _lock(
        self, session: AsyncSession, principal: StaffPrincipal, staff_id: UUID
    ) -> tuple[StaffAccount, StaffAccount]:
        pair = (principal.user_id, staff_id)
        await session.execute(
            select(StaffUser.id).where(StaffUser.id.in_(pair)).order_by(StaffUser.id).with_for_update()
        )
        accounts = await self._accounts.load_many(session, pair)
        actor = accounts.get(principal.user_id)
        if actor is None or not actor.active:
            raise self._refused(Permission.STAFF_MANAGE, "Your account was switched off.")
        return actor, self._visible(actor.access, accounts.get(staff_id))

    @staticmethod
    def _visible(access: Access, account: StaffAccount | None) -> StaffAccount:
        """404 for a person of another branch, as for one who does not exist (P3-S06-AC4)."""
        reach = access.authorize(Permission.STAFF_READ)
        if account is None or not (
            reach.everywhere
            or any(
                mine.covers(Place(theirs.branch_id, theirs.department_id))
                for mine in reach.grants
                for theirs in account.access.grants
            )
        ):
            raise NotFound("Staff member not found.")
        return account

    async def _end_sessions(self, uow: UnitOfWork, staff_id: UUID, reason: str) -> int:
        ended = await self._store.revoke(uow.session, staff_id, reason)
        if ended:
            uow.outbox.add(
                DomainEvent.of(
                    SESSION_REVOKED, staff_id, {"staff_user_id": staff_id, "extent": "all", "reason": reason}
                )
            )
        return ended

    @staticmethod
    def _refused(permission: Permission, detail: str) -> Forbidden:
        log.warning("access_denied", permission=str(permission), outside_scope=True)
        return Forbidden(detail)

    @staticmethod
    def _audit(
        uow: UnitOfWork, principal: StaffPrincipal, action: str, staff_id: UUID, args: dict[str, str | None]
    ) -> None:
        AuditService.record(
            uow.session,
            actor_type="staff",
            actor_id=str(principal.user_id),
            action=action,
            args={"staff_user_id": str(staff_id), **args},
            result="OK",
            patient_id=None,
            latency_ms=None,
        )


def _needed(role: TenantRole) -> Permission:
    """What it takes to give or take this role."""
    chain = is_chain_role(role.permissions)
    return Permission.STAFF_ROLES_GRANT_ALL if chain else Permission.STAFF_ROLES_GRANT


def _reaches(access: Access, role: TenantRole, where: Assignment) -> bool:
    return access.reaches(_needed(role), Place(where.branch_id, where.department_id))


def _assignment(grant: RoleGrant) -> Assignment:
    return Assignment(grant.role, grant.branch_id, grant.department_id)


def _audited(assignment: Assignment) -> dict[str, str | None]:
    return {
        "role": assignment.role,
        "branch_id": str(assignment.branch_id) if assignment.branch_id else None,
        "department_id": str(assignment.department_id) if assignment.department_id else None,
    }


def _member(account: StaffAccount, access: Access) -> StaffMember:
    return StaffMember(
        account.user_id,
        account.display_name,
        account.email,
        account.username,
        account.active,
        tuple(sorted((_assignment(grant) for grant in account.access.grants), key=repr)),
        account.mfa_factor,
        account.last_login_at,
        account.version,
        manages(access, account.access),
    )
