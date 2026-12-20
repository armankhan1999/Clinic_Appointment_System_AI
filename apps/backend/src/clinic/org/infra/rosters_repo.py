"""Reads and writes behind the roster editor (E01-S04): the doctor's sessions at every branch, the branch's
master and zone, the bookings a change would leave outside the new hours, and the hospital's travel buffer."""

from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Final
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from clinic.db.models import Appointment, ClinicSettings, Doctor, DoctorSchedule
from clinic.org.domain.roster import DEFAULT_TRAVEL_BUFFER_MINUTES, Booking, Session
from clinic.org.infra.models import Branch, BranchDepartment, DoctorBranch, DoctorDepartment

SLOT_HOLDING: Final = ("pending_payment", "pending_his", "booked", "booked_pay_at_counter")
IN_PERSON: Final = "in_person"  # the editor keeps in-person sessions; video sessions are left as they are
MAX_TRAVEL_BUFFER_MINUTES: Final = 240


@dataclass(frozen=True, slots=True)
class BranchFacts:
    id: UUID
    name: str
    zone: ZoneInfo
    his_mastered: bool
    doctor_linked: bool  # an active doctor_branches row: a roster row needs one
    last_synced_at: datetime | None


def as_session(row: DoctorSchedule) -> Session:
    if row.branch_id is None:
        raise ValueError(f"roster row {row.id} has no branch")
    return Session(
        branch_id=row.branch_id,
        department_id=row.department_id,
        weekday=row.weekday,
        start=row.start_time,
        end=row.end_time,
        slot_minutes=row.slot_minutes,
        valid_from=row.valid_from,
        valid_to=row.valid_to,
    )


async def find_doctor(session: AsyncSession, doctor_id: UUID, *, lock: bool) -> Doctor | None:
    """With `lock`, FOR UPDATE: waits for bookings under way, which hold the doctor FOR KEY SHARE, and
    serialises two edits of one doctor's week at any branches."""
    query = select(Doctor).where(Doctor.id == doctor_id)
    return await session.scalar(query.with_for_update() if lock else query)


async def branch_facts(
    session: AsyncSession, doctor_id: UUID, branch_id: UUID, default_zone: ZoneInfo
) -> BranchFacts | None:
    row = (
        await session.execute(
            select(Branch.id, Branch.name, Branch.timezone, Branch.slot_master, DoctorBranch.status)
            .outerjoin(
                DoctorBranch,
                (DoctorBranch.branch_id == Branch.id) & (DoctorBranch.doctor_id == doctor_id),
            )
            .where(Branch.id == branch_id)
        )
    ).one_or_none()
    if row is None:
        return None
    synced = (await last_synced(session, [branch_id])).get(branch_id)
    return BranchFacts(
        id=row.id,
        name=row.name,
        zone=ZoneInfo(row.timezone) if row.timezone else default_zone,
        his_mastered=row.slot_master == "his",
        doctor_linked=row.status == "active",
        last_synced_at=synced,
    )


async def branches_named(session: AsyncSession, branch_ids: Collection[UUID]) -> dict[UUID, tuple[str, str]]:
    """Name and slot master of each branch, for the read view."""
    if not branch_ids:
        return {}
    rows = await session.execute(
        select(Branch.id, Branch.name, Branch.slot_master).where(Branch.id.in_(branch_ids))
    )
    return {row.id: (row.name, row.slot_master) for row in rows}


async def last_synced(session: AsyncSession, branch_ids: Collection[UUID]) -> dict[UUID, datetime]:
    """When each branch's rosters last came from its hospital system; branches without HIS rows are absent."""
    if not branch_ids:
        return {}
    rows = await session.execute(
        select(DoctorSchedule.branch_id, func.max(DoctorSchedule.synced_at))
        .where(DoctorSchedule.branch_id.in_(branch_ids), DoctorSchedule.source == "his")
        .group_by(DoctorSchedule.branch_id)
    )
    return {branch: synced for branch, synced in rows if branch is not None and synced is not None}


async def sessions_of(session: AsyncSession, doctor_id: UUID) -> Sequence[DoctorSchedule]:
    return (
        await session.scalars(
            select(DoctorSchedule)
            .where(DoctorSchedule.doctor_id == doctor_id, DoctorSchedule.branch_id.is_not(None))
            .order_by(DoctorSchedule.branch_id, DoctorSchedule.weekday, DoctorSchedule.start_time)
        )
    ).all()


async def departments_open(
    session: AsyncSession, doctor_id: UUID, branch_id: UUID, department_ids: Collection[UUID]
) -> set[UUID]:
    """The departments among `department_ids` that run at the branch and that the doctor belongs to."""
    if not department_ids:
        return set()
    rows = await session.scalars(
        select(BranchDepartment.department_id)
        .join(
            DoctorDepartment,
            (DoctorDepartment.department_id == BranchDepartment.department_id)
            & (DoctorDepartment.doctor_id == doctor_id),
        )
        .where(
            BranchDepartment.branch_id == branch_id,
            BranchDepartment.status == "active",
            BranchDepartment.department_id.in_(department_ids),
        )
    )
    return set(rows)


async def upcoming_bookings(
    session: AsyncSession, doctor_id: UUID, branch_id: UUID, after: datetime, *, lock: bool
) -> list[tuple[Appointment, Booking]]:
    """Slot-holding bookings of the doctor at the branch from `after` on; locked when they may be queued."""
    query = (
        select(Appointment)
        .where(
            Appointment.doctor_id == doctor_id,
            Appointment.branch_id == branch_id,
            Appointment.status.in_(SLOT_HOLDING),
            Appointment.start_time >= after,
        )
        .order_by(Appointment.start_time)
    )
    rows = (await session.scalars(query.with_for_update() if lock else query)).all()
    return [(row, Booking(row.id, branch_id, row.start_time, row.end_time)) for row in rows]


async def travel_buffer_minutes(session: AsyncSession) -> int:
    """`roster.travel_buffer_minutes` of the hospital's settings document, else the Proposed default."""
    doc = await session.scalar(select(ClinicSettings.settings_doc))
    roster = doc.get("roster") if isinstance(doc, dict) else None
    value = roster.get("travel_buffer_minutes") if isinstance(roster, dict) else None
    if isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= MAX_TRAVEL_BUFFER_MINUTES:
        return value
    return DEFAULT_TRAVEL_BUFFER_MINUTES
