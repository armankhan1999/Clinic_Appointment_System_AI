"""Reads a staff account of the current tenant with everything it may do."""

from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import ARRAY, Text, case, column, select, table
from sqlalchemy.ext.asyncio import AsyncSession

from clinic.db.models import StaffUser
from clinic.identity.app.access import Access, Role, RoleGrant
from clinic.identity.domain.permissions import PHASE1_ROLE_TEMPLATES


@dataclass(frozen=True, slots=True)
class StaffAccount:
    user_id: UUID
    username: str
    display_name: str
    role: Role
    active: bool
    access: Access


class SqlStaffAccounts:
    def __init__(self, platform_schema: str) -> None:
        self._templates = table(
            "role_templates", column("code", Text), column("permissions", ARRAY(Text)), schema=platform_schema
        )

    async def load(self, session: AsyncSession, staff_user_id: UUID) -> StaffAccount | None:
        templates = self._templates
        row = (
            await session.execute(
                select(StaffUser, templates.c.code, templates.c.permissions)
                .outerjoin(templates, templates.c.code == case(PHASE1_ROLE_TEMPLATES, value=StaffUser.role))
                .where(StaffUser.id == staff_user_id)
            )
        ).one_or_none()
        if row is None:
            return None
        user, code, permissions = row
        grants = () if code is None else (RoleGrant(code, frozenset(permissions)),)
        role: Role = "admin" if user.role == "admin" else "receptionist"
        return StaffAccount(user.id, user.username, user.display_name, role, user.active, Access(grants))
