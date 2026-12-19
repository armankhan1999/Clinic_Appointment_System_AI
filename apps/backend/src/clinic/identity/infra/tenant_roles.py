"""A tenant's own copy of the role templates (P3-S05-T01; data LLD 3.3)."""

from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import ARRAY, Text, column, func, literal, select, table
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from clinic.identity.infra.models import Role, RolePermission


@dataclass(frozen=True, slots=True)
class TenantRole:
    id: UUID
    code: str
    name: str
    description: str
    permissions: frozenset[str]


class SqlTenantRoles:
    def __init__(self, platform_schema: str) -> None:
        self._templates = table(
            "role_templates",
            column("code", Text),
            column("name", Text),
            column("description", Text),
            column("permissions", ARRAY(Text)),
            schema=platform_schema,
        )

    async def copy_templates(self, session: AsyncSession) -> None:
        """Add the template roles this tenant does not have yet.

        A role that exists is left alone, for the hospital may have changed it. Two calls at once are settled
        by the key (tenant_id, code): the second waits, finds the role and copies nothing.
        """
        templates = self._templates
        added = (
            insert(Role)
            .from_select(
                ["code", "name", "description", "is_system", "template_code"],
                select(
                    templates.c.code,
                    templates.c.name,
                    templates.c.description,
                    literal(True),
                    templates.c.code,
                ),
                include_defaults=False,  # the database gives every row its own id
            )
            .on_conflict_do_nothing(index_elements=["tenant_id", "code"])
            .returning(Role.id, Role.template_code)
            .cte("added")
        )
        await session.execute(
            insert(RolePermission).from_select(
                ["role_id", "permission_code"],
                select(added.c.id, func.unnest(templates.c.permissions)).join_from(
                    added, templates, templates.c.code == added.c.template_code
                ),
                include_defaults=False,
            )
        )

    async def all(self, session: AsyncSession) -> list[TenantRole]:
        permissions = (
            select(func.coalesce(func.array_agg(RolePermission.permission_code), literal([], ARRAY(Text))))
            .where(RolePermission.role_id == Role.id)
            .scalar_subquery()
        )
        rows = await session.execute(
            select(Role.id, Role.code, Role.name, Role.description, permissions).order_by(Role.name)
        )
        return [
            TenantRole(role_id, code, name, text, frozenset(codes))
            for role_id, code, name, text, codes in rows
        ]
