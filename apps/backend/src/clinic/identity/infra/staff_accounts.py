"""Reads staff accounts of the current tenant with everything they may do."""

from collections.abc import Collection
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    ARRAY,
    ColumnElement,
    Text,
    and_,
    case,
    column,
    exists,
    func,
    literal,
    or_,
    select,
    table,
)
from sqlalchemy.ext.asyncio import AsyncSession

from clinic.db.models import StaffUser
from clinic.identity.app.access import Access, Role, RoleGrant
from clinic.identity.domain.permissions import PHASE1_ROLE_TEMPLATES
from clinic.identity.infra.models import Membership, RolePermission
from clinic.identity.infra.models import Role as RoleRow


@dataclass(frozen=True, slots=True)
class StaffAccount:
    user_id: UUID
    username: str | None
    display_name: str
    email: str | None
    role: Role  # Phase 1's; for an account without one, the nearest to what it may do
    active: bool
    access: Access
    has_memberships: bool  # False: the access is that of the Phase 1 role
    mfa_factor: str | None
    last_login_at: datetime | None
    invited_at: datetime | None
    version: int


def live_membership() -> ColumnElement[bool]:
    return and_(
        Membership.status == "active",
        Membership.valid_from <= func.now(),
        or_(Membership.valid_to.is_(None), Membership.valid_to > func.now()),
    )


class SqlStaffAccounts:
    def __init__(self, platform_schema: str) -> None:
        self._templates = table(
            "role_templates", column("code", Text), column("permissions", ARRAY(Text)), schema=platform_schema
        )

    async def load(self, session: AsyncSession, staff_user_id: UUID) -> StaffAccount | None:
        return (await self.load_many(session, [staff_user_id])).get(staff_user_id)

    async def load_many(
        self, session: AsyncSession, staff_user_ids: Collection[UUID]
    ) -> dict[UUID, StaffAccount]:
        """One statement for any number of people; every request of a staff member runs it once.

        An account without any membership row, live or ended, still has its Phase 1 role for the whole
        hospital (P3-S05-AC6). The first membership replaces that role, also once it has ended.
        """
        codes = (
            select(func.coalesce(func.jsonb_agg(RolePermission.permission_code), func.jsonb_build_array()))
            .where(RolePermission.role_id == RoleRow.id)
            .scalar_subquery()
        )
        grants = (
            select(
                func.jsonb_agg(
                    func.jsonb_build_object(
                        literal("role"),
                        RoleRow.code,
                        literal("branch_id"),
                        Membership.branch_id,
                        literal("department_id"),
                        Membership.department_id,
                        literal("permissions"),
                        codes,
                    )
                )
            )
            .join_from(Membership, RoleRow, RoleRow.id == Membership.role_id)
            .where(Membership.staff_user_id == StaffUser.id, live_membership())
            .correlate(StaffUser)
            .scalar_subquery()
        )
        replaced = exists(select(literal(1)).where(Membership.staff_user_id == StaffUser.id))
        templates = self._templates
        rows = await session.execute(
            select(StaffUser, replaced, grants, templates.c.code, templates.c.permissions)
            .outerjoin(templates, templates.c.code == case(PHASE1_ROLE_TEMPLATES, value=StaffUser.role))
            .where(StaffUser.id.in_(staff_user_ids))
            .execution_options(populate_existing=True)
        )
        accounts = {}
        for user, has_memberships, granted, code, permissions in rows:
            if has_memberships:
                held = [_grant(each) for each in granted or ()]
            else:
                held = [] if code is None else [RoleGrant(code, frozenset(permissions))]
            access = Access(held)
            accounts[user.id] = StaffAccount(
                user.id,
                user.username,
                user.display_name,
                user.email,
                _phase1_role(user.role, access),
                user.active,
                access,
                has_memberships,
                user.mfa_factor,
                user.last_login_at,
                user.invited_at,
                user.version,
            )
        return accounts


def _grant(row: dict[str, object]) -> RoleGrant:
    branch_id, department_id = row["branch_id"], row["department_id"]
    permissions = row["permissions"]
    return RoleGrant(
        str(row["role"]),
        frozenset(map(str, permissions if isinstance(permissions, list) else ())),
        UUID(str(branch_id)) if branch_id else None,
        UUID(str(department_id)) if department_id else None,
    )


def _phase1_role(role: str | None, access: Access) -> Role:
    """`role` in the session body, which only Phase 1 screens read. It decides nothing."""
    if role is None:
        return "admin" if "settings.write" in access.permissions else "receptionist"
    return "admin" if role == "admin" else "receptionist"
