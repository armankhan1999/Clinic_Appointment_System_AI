"""What other contexts may read of the organisation (backend LLD 6.1)."""

import uuid
from collections.abc import Collection
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from clinic.org.infra.models import Branch, BranchDepartment, Department


@dataclass(frozen=True, slots=True)
class DepartmentRef:
    id: uuid.UUID
    name: str


@dataclass(frozen=True, slots=True)
class BranchRef:
    id: uuid.UUID
    name: str
    departments: tuple[DepartmentRef, ...]


async def branches(session: AsyncSession, only: Collection[uuid.UUID] | None = None) -> list[BranchRef]:
    """The tenant's branches that are not closed, each with its active departments, by name. `only` limits
    them to these ids; None means every branch."""
    branch_rows = select(Branch.id, Branch.name).where(Branch.status != "inactive")
    department_rows = (
        select(BranchDepartment.branch_id, Department.id, Department.name)
        .join(Department, Department.id == BranchDepartment.department_id)
        .where(BranchDepartment.status == "active", Department.status == "active")
    )
    if only is not None:
        branch_rows = branch_rows.where(Branch.id.in_(only))
        department_rows = department_rows.where(BranchDepartment.branch_id.in_(only))
    departments: dict[uuid.UUID, list[DepartmentRef]] = {}
    for branch_id, department_id, name in await session.execute(department_rows.order_by(Department.name)):
        departments.setdefault(branch_id, []).append(DepartmentRef(department_id, name))
    return [
        BranchRef(branch_id, name, tuple(departments.get(branch_id, ())))
        for branch_id, name in await session.execute(branch_rows.order_by(Branch.name, Branch.id))
    ]


async def unknown_places(
    session: AsyncSession, branch_ids: Collection[uuid.UUID], department_ids: Collection[uuid.UUID]
) -> set[uuid.UUID]:
    """The ids that are no branch or no department of this tenant."""
    known = set(await session.scalars(select(Branch.id).where(Branch.id.in_(branch_ids))))
    known |= set(await session.scalars(select(Department.id).where(Department.id.in_(department_ids))))
    return {*branch_ids, *department_ids} - known
