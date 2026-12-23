"""The rows that decide availability, in a fixed number of queries for any number of doctors (E01-S08-T01).

One query per kind of row (branches, roster blocks, HIS slots, leave, holidays, what is busy), each bounded
by the window and the doctors in question, never one query per doctor or branch. Every query runs in the
caller's unit of work, so the tenant filter and row-level security apply; the scope filters below only narrow
further. The indexes each query uses are named next to it; tests/perf/seed_chain.py holds the EXPLAIN check.
"""

from collections.abc import Collection, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Final, Literal
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import ColumnElement, SQLColumnExpression, and_, exists, func, or_, select, true
from sqlalchemy.ext.asyncio import AsyncSession

from clinic.db.models import Appointment, Doctor, DoctorLeave, DoctorSchedule
from clinic.org.infra.models import Branch, BranchDepartment, DoctorBranch, DoctorDepartment, Holiday
from clinic.scheduling.domain.calendar import (
    Calendar,
    Closure,
    Interval,
    Leave,
    OpenSlot,
    RosterBlock,
    Window,
)
from clinic.scheduling.infra.models import HisSlot, SlotHold
from clinic.shared.geo import GeoPoint

type Audience = Literal["staff", "patient"]

# Statuses that hold a slot: the same list as the double-booking guard (revision 0018).
SLOT_HOLDING: Final = ("pending_payment", "pending_his", "booked", "booked_pay_at_counter")
# Holds that take a slot, as the slot guard (revisions 0017 and 0040) reads them: a waitlist hold, and a
# booking hold until it expires. A payment or HIS hold names an appointment that is already in SLOT_HOLDING;
# an overbooking hold never takes a slot.
BLOCKING_HOLDS: Final = ("waitlist",)
EXPIRING_HOLDS: Final = ("booking",)
# Until connector health (E04-S10) reports on HIS links, a HIS-mastered branch whose copy of slots was not
# refreshed for this long counts as down: its slots are shown as unconfirmed and are not bookable instantly.
HIS_STALE_AFTER: Final = timedelta(minutes=15)


@dataclass(frozen=True, slots=True)
class DoctorFacts:
    id: UUID
    name: str
    languages: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class BranchFacts:
    id: UUID
    name: str
    zone: ZoneInfo
    point: GeoPoint | None
    his_mastered: bool


@dataclass(frozen=True)
class Loaded:
    calendar: Calendar
    doctors: Mapping[UUID, DoctorFacts] = field(default_factory=dict)
    branches: Mapping[UUID, BranchFacts] = field(default_factory=dict)
    his_down: frozenset[UUID] = frozenset()


@dataclass(frozen=True, slots=True)
class Scope:
    """Which doctors and branches to read. None means no limit of that kind. Patients never see a branch whose
    patient channels are paused."""

    department_id: UUID | None = None
    doctor_ids: Collection[UUID] | None = None
    branch_ids: Collection[UUID] | None = None
    audience: Audience = "staff"


def _in(column: SQLColumnExpression[UUID], values: Collection[UUID] | None) -> ColumnElement[bool]:
    return true() if values is None else column.in_(list(values))


def _bounds(window: Window) -> tuple[datetime, datetime]:
    """Instants that contain the window on every clock from UTC-12 to UTC+14."""
    return window.now - timedelta(days=1), window.now + timedelta(days=window.days + 1)


class AvailabilityRepository:
    def __init__(self, *, his_stale_after: timedelta = HIS_STALE_AFTER) -> None:
        self._his_stale_after = his_stale_after

    async def load(
        self, session: AsyncSession, scope: Scope, window: Window, default_zone: ZoneInfo
    ) -> Loaded:
        branches = await self._branches(session, scope, default_zone)
        if not branches:
            return Loaded(Calendar(zones={}))
        doctors, blocks = await self._roster(session, scope, window, branches)
        his_branches = [b.id for b in branches.values() if b.his_mastered]
        his_slots: list[OpenSlot] = []
        his_down: frozenset[UUID] = frozenset()
        if his_branches:
            his_slots, his_doctors = await self._his_slots(session, scope, window, his_branches)
            doctors = {**doctors, **his_doctors}
            his_down = await self._his_down(session, his_branches)
        if not doctors:
            return Loaded(Calendar(zones={b.id: b.zone for b in branches.values()}), {}, branches, his_down)
        doctor_ids = list(doctors)
        start, end = _bounds(window)
        first_day, last_day = start.date(), end.date()
        leaves = await session.execute(
            # Leave rows are few per doctor; tests/perf/seed_chain.py checks the plan.
            select(
                DoctorLeave.doctor_id,
                DoctorLeave.leave_date,
                DoctorLeave.branch_id,
                DoctorLeave.from_time,
                DoctorLeave.to_time,
            ).where(
                DoctorLeave.doctor_id.in_(doctor_ids), DoctorLeave.leave_date.between(first_day, last_day)
            )
        )
        closures = await session.execute(
            # uq_holidays_day (tenant_id, branch_id, holiday_date)
            select(Holiday.holiday_date, Holiday.branch_id, Holiday.open_from, Holiday.open_to).where(
                Holiday.holiday_date.between(first_day, last_day),
                or_(Holiday.branch_id.is_(None), Holiday.branch_id.in_(list(branches))),
            )
        )
        busy: dict[UUID, list[Interval]] = {}
        booked = await session.execute(
            # ux_appointments_slot_active (tenant_id, doctor_id, start_time), partial on these statuses
            select(Appointment.doctor_id, Appointment.start_time, Appointment.end_time).where(
                Appointment.doctor_id.in_(doctor_ids),
                Appointment.status.in_(SLOT_HOLDING),
                Appointment.is_overbook.is_(False),
                Appointment.start_time < end,
                Appointment.end_time > start,
            )
        )
        held = await session.execute(
            # ex_slot_holds_no_overlap's GiST index (tenant_id, doctor_id, tstzrange)
            select(SlotHold.doctor_id, SlotHold.start_time, SlotHold.end_time).where(
                SlotHold.doctor_id.in_(doctor_ids),
                SlotHold.status == "active",
                or_(
                    SlotHold.kind.in_(BLOCKING_HOLDS),
                    and_(SlotHold.kind.in_(EXPIRING_HOLDS), SlotHold.expires_at > func.now()),
                ),
                SlotHold.start_time < end,
                SlotHold.end_time > start,
            )
        )
        for doctor_id, busy_start, busy_end in [*booked.all(), *held.all()]:
            busy.setdefault(doctor_id, []).append(Interval(busy_start, busy_end))
        calendar = Calendar(
            zones={b.id: b.zone for b in branches.values()},
            blocks=blocks,
            leaves=[Leave(r.doctor_id, r.leave_date, r.branch_id, r.from_time, r.to_time) for r in leaves],
            closures=[Closure(r.holiday_date, r.branch_id, r.open_from, r.open_to) for r in closures],
            busy=busy,
            his_slots=his_slots,
        )
        return Loaded(calendar, doctors, branches, his_down)

    @staticmethod
    async def branch_point(session: AsyncSession, branch_id: UUID) -> tuple[bool, GeoPoint | None]:
        """Whether the branch exists for this tenant, and where it is when its coordinates are known."""
        row = (
            await session.execute(select(Branch.latitude, Branch.longitude).where(Branch.id == branch_id))
        ).one_or_none()
        return (False, None) if row is None else (True, GeoPoint.of(row.latitude, row.longitude))

    async def _branches(
        self, session: AsyncSession, scope: Scope, default_zone: ZoneInfo
    ) -> dict[UUID, BranchFacts]:
        conditions = [Branch.status == "active", _in(Branch.id, scope.branch_ids)]
        if scope.audience == "patient":
            conditions.append(Branch.patient_channels_paused.is_(False))
        if scope.department_id is not None:
            conditions.append(
                exists().where(
                    BranchDepartment.branch_id == Branch.id,
                    BranchDepartment.department_id == scope.department_id,
                    BranchDepartment.status == "active",
                )
            )
        rows = await session.execute(
            select(
                Branch.id, Branch.name, Branch.timezone, Branch.latitude, Branch.longitude, Branch.slot_master
            ).where(*conditions)
        )
        return {
            r.id: BranchFacts(
                r.id,
                r.name,
                ZoneInfo(r.timezone) if r.timezone else default_zone,
                GeoPoint.of(r.latitude, r.longitude),
                r.slot_master == "his",
            )
            for r in rows
        }

    @staticmethod
    def _doctor_conditions(scope: Scope) -> list[ColumnElement[bool]]:
        """Active doctors. Publication gates the directory (E09-S03), not booking: a doctor whose profile is
        still a draft keeps the bookable slots Phase 1 gave them."""
        return [Doctor.active.is_(True), _in(Doctor.id, scope.doctor_ids)]

    def _in_department(self, scope: Scope, doctor_id: SQLColumnExpression[UUID]) -> ColumnElement[bool]:
        if scope.department_id is None:
            return true()
        return exists().where(
            DoctorDepartment.doctor_id == doctor_id, DoctorDepartment.department_id == scope.department_id
        )

    async def _roster(
        self, session: AsyncSession, scope: Scope, window: Window, branches: Mapping[UUID, BranchFacts]
    ) -> tuple[dict[UUID, DoctorFacts], list[RosterBlock]]:
        start, end = _bounds(window)
        local_branches = [b.id for b in branches.values() if not b.his_mastered]
        if not local_branches:
            return {}, []
        department: ColumnElement[bool] = true()
        if scope.department_id is not None:
            department = or_(
                DoctorSchedule.department_id == scope.department_id,
                and_(
                    DoctorSchedule.department_id.is_(None),
                    self._in_department(scope, DoctorSchedule.doctor_id),
                ),
            )
        rows = await session.execute(
            # ix_doctor_schedules_tenant_doctor_weekday; doctor_branches' primary key
            select(
                DoctorSchedule.doctor_id,
                DoctorSchedule.branch_id,
                DoctorSchedule.department_id,
                DoctorSchedule.weekday,
                DoctorSchedule.start_time,
                DoctorSchedule.end_time,
                DoctorSchedule.slot_minutes,
                DoctorSchedule.valid_from,
                DoctorSchedule.valid_to,
                Doctor.name,
                Doctor.languages,
            )
            .join(Doctor, Doctor.id == DoctorSchedule.doctor_id)
            .join(
                DoctorBranch,
                and_(
                    DoctorBranch.doctor_id == DoctorSchedule.doctor_id,
                    DoctorBranch.branch_id == DoctorSchedule.branch_id,
                ),
            )
            .where(
                *self._doctor_conditions(scope),
                DoctorBranch.status == "active",
                DoctorSchedule.branch_id.in_(local_branches),
                DoctorSchedule.consult_mode == "in_person",
                or_(DoctorSchedule.valid_from.is_(None), DoctorSchedule.valid_from <= end.date()),
                or_(DoctorSchedule.valid_to.is_(None), DoctorSchedule.valid_to >= start.date()),
                department,
            )
        )
        doctors: dict[UUID, DoctorFacts] = {}
        blocks: list[RosterBlock] = []
        for r in rows:
            if r.branch_id is None:  # a Phase 1 row without a branch cannot pass the join above
                continue
            doctors.setdefault(r.doctor_id, DoctorFacts(r.doctor_id, r.name, tuple(r.languages)))
            blocks.append(
                RosterBlock(
                    r.doctor_id,
                    r.branch_id,
                    r.department_id if r.department_id is not None else scope.department_id,
                    r.weekday,
                    r.start_time,
                    r.end_time,
                    r.slot_minutes,
                    r.valid_from,
                    r.valid_to,
                )
            )
        return doctors, blocks

    async def _his_slots(
        self, session: AsyncSession, scope: Scope, window: Window, his_branches: list[UUID]
    ) -> tuple[list[OpenSlot], dict[UUID, DoctorFacts]]:
        start, end = _bounds(window)
        rows = await session.execute(
            # ix_his_slots_search (tenant_id, branch_id, start_time) WHERE status = 'free'
            select(
                HisSlot.doctor_id,
                HisSlot.branch_id,
                HisSlot.start_time,
                HisSlot.end_time,
                Doctor.name,
                Doctor.languages,
            )
            .join(Doctor, Doctor.id == HisSlot.doctor_id)
            .where(
                *self._doctor_conditions(scope),
                HisSlot.branch_id.in_(his_branches),
                HisSlot.status == "free",
                HisSlot.start_time >= start,
                HisSlot.start_time < end,
                self._in_department(scope, HisSlot.doctor_id),
            )
        )
        slots: list[OpenSlot] = []
        doctors: dict[UUID, DoctorFacts] = {}
        for r in rows:
            doctors.setdefault(r.doctor_id, DoctorFacts(r.doctor_id, r.name, tuple(r.languages)))
            slots.append(OpenSlot(r.doctor_id, r.branch_id, scope.department_id, r.start_time, r.end_time))
        return slots, doctors

    async def _his_down(self, session: AsyncSession, his_branches: list[UUID]) -> frozenset[UUID]:
        """Branches whose newest HIS copy is older than the limit on the database's clock, or missing."""
        rows = await session.execute(
            select(HisSlot.branch_id)
            .where(HisSlot.branch_id.in_(his_branches))
            .group_by(HisSlot.branch_id)
            .having(func.max(HisSlot.synced_at) >= func.now() - self._his_stale_after)
        )
        return frozenset(his_branches) - set(rows.scalars())
