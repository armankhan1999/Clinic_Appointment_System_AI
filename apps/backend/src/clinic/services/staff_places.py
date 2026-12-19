"""How Phase 1's tables tell which branch and department a row belongs to (P3-S05-T04)."""

from collections.abc import Callable
from typing import Any
from uuid import UUID

from sqlalchemy import ColumnElement, exists, literal, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute

from clinic.db.models import Appointment, Doctor, DoctorSchedule
from clinic.identity.contracts import Reach, within
from clinic.org.infra.models import Branch, DoctorBranch, DoctorDepartment


def _at_branch(doctor_id: InstrumentedAttribute[Any]) -> Callable[[UUID], ColumnElement[bool]]:
    def works_there(branch_id: UUID) -> ColumnElement[bool]:
        return exists(
            select(literal(1)).where(
                DoctorBranch.doctor_id == doctor_id,
                DoctorBranch.branch_id == branch_id,
                DoctorBranch.status == "active",
            )
        )

    return works_there


def _in_department(doctor_id: InstrumentedAttribute[Any]) -> Callable[[UUID], ColumnElement[bool]]:
    def belongs_to(department_id: UUID) -> ColumnElement[bool]:
        return exists(
            select(literal(1)).where(
                DoctorDepartment.doctor_id == doctor_id, DoctorDepartment.department_id == department_id
            )
        )

    return belongs_to


def doctors_within(reach: Reach) -> ColumnElement[bool]:
    return within(reach, branch=_at_branch(Doctor.id), department=_in_department(Doctor.id))


def rosters_within(reach: Reach) -> ColumnElement[bool]:
    return within(reach, branch=DoctorSchedule.branch_id, department=_in_department(DoctorSchedule.doctor_id))


def appointments_within(reach: Reach) -> ColumnElement[bool]:
    """An appointment has no department of its own: it is its doctor's."""
    return within(reach, branch=Appointment.branch_id, department=_in_department(Appointment.doctor_id))


async def branches_within(session: AsyncSession, reach: Reach) -> list[UUID]:
    """At most two ids: the callers only ask whether there is exactly one."""
    return list(
        await session.scalars(
            select(Branch.id)
            .where(Branch.status != "inactive", within(reach, branch=Branch.id, department=None))
            .limit(2)
        )
    )


async def doctor_branches(session: AsyncSession, doctor_id: UUID) -> set[UUID]:
    return set(
        await session.scalars(
            select(DoctorBranch.branch_id).where(
                DoctorBranch.doctor_id == doctor_id, DoctorBranch.status == "active"
            )
        )
    )
