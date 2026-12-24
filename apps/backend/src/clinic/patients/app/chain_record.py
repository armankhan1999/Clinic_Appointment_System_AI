"""One patient record across a chain's branches (E01-S07; backend LLD 6.9; data LLD 3.5).

A record group is where one phone number is one record: the whole tenant when the clinic setting
`share_patient_record_across_branches` is on, else one legal entity. `record_group_for` in revision 0034 is
the one rule; this module asks it rather than repeating it.

A person is seen only by staff whose `patients.read` reaches a branch of the person's record group, and only
their appointments at that group's branches; anything else is 404. Their appointments at branches the
viewer's role does not reach are minimised to branch, date and
department (E01-S07-AC3, Proposed), and each such branch shown is audited (AC4).
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time
from typing import Final
from uuid import UUID
from zoneinfo import ZoneInfo

import structlog
from sqlalchemy import ColumnElement, Text, exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from clinic.db.models import Appointment, ClinicSettings, Doctor, DoctorSchedule, Patient
from clinic.identity.app.access import Place, Reach, StaffPrincipal
from clinic.identity.app.staff_auth import Client
from clinic.identity.domain.permissions import Permission
from clinic.org.infra.models import Branch, Department
from clinic.platform.domain.settings import SHARE_RECORD_ACROSS_BRANCHES
from clinic.shared.db.unit_of_work import SessionSource, UnitOfWork
from clinic.shared.errors import NotFound
from clinic.shared.ports import AuditEntry, AuditWriter
from clinic.shared.tenancy import current_tenant

log = structlog.get_logger(__name__)

DEFAULT_TIMEZONE: Final = "Asia/Kolkata"
PAGE_SIZE: Final = 50
DEFAULT_RECORD_GROUP: Final = "default"  # the hospital's primary legal entity (revision 0013's default)
CROSS_BRANCH_VIEWED: Final = "patient.cross_branch_viewed"


def _schema(session: AsyncSession) -> str:
    """The tenant schema the session's engine maps tables to; a function call needs it spelled out."""
    return str(session.get_bind().get_execution_options()["schema_translate_map"][None])


async def record_group_for(session: AsyncSession, branch_id: UUID) -> str | None:
    """The record group of a branch, or None for a branch this tenant does not have."""
    call = getattr(func, _schema(session)).record_group_for(branch_id, type_=Text())
    group: str | None = await session.scalar(select(call))
    return group


async def group_of_slot(
    session: AsyncSession, doctor_id: UUID, start: datetime, rosters: ColumnElement[bool]
) -> str:
    """The record group of the branch where the doctor's roster has `start` (E01-S07-AC1), for a person first
    registered by booking them. A Phase 1 roster names no branch: its one clinic is the default group. Raises
    LookupError when no roster session the caller reaches (`rosters`) covers `start`."""
    zone = ZoneInfo(await session.scalar(select(ClinicSettings.timezone)) or DEFAULT_TIMEZONE)
    local = start.astimezone(zone)
    session_row = (
        await session.execute(
            select(DoctorSchedule.branch_id)
            .where(
                DoctorSchedule.doctor_id == doctor_id,
                DoctorSchedule.weekday == local.weekday(),
                DoctorSchedule.start_time <= local.time(),
                DoctorSchedule.end_time > local.time(),
                or_(DoctorSchedule.valid_from.is_(None), DoctorSchedule.valid_from <= local.date()),
                or_(DoctorSchedule.valid_to.is_(None), DoctorSchedule.valid_to >= local.date()),
                rosters,
            )
            .order_by(DoctorSchedule.branch_id.is_(None))
            .limit(1)
        )
    ).first()
    if session_row is None:
        raise LookupError("no roster session covers this slot")
    if session_row.branch_id is None:
        return DEFAULT_RECORD_GROUP
    group = await record_group_for(session, session_row.branch_id)
    if group is None:
        raise LookupError("the roster names a branch this tenant does not have")
    return group


async def records_shared(session: AsyncSession) -> bool:
    """The hospital setting that makes the whole tenant one record group."""
    doc = await session.scalar(select(ClinicSettings.settings_doc))
    return bool((doc or {}).get(SHARE_RECORD_ACROSS_BRANCHES, False))


async def branch_groups(session: AsyncSession) -> dict[UUID, str]:
    """Every branch of the tenant with its record group."""
    group = getattr(func, _schema(session)).record_group_for(Branch.id, type_=Text())
    return {row.id: row.group for row in await session.execute(select(Branch.id, group.label("group")))}


async def several_record_groups(session: AsyncSession) -> bool:
    """Whether the tenant's patients fall into more than one record group: its branches' groups with the
    default one (Phase 1 rosters and the bot register there), or a record kept in another group from before
    the hospital turned sharing on."""
    groups = set((await branch_groups(session)).values()) | {DEFAULT_RECORD_GROUP}
    if len(groups) > 1:
        return True
    elsewhere = await session.scalar(select(exists().where(Patient.record_group.not_in(groups))))
    return bool(elsewhere)


async def reached_groups(session: AsyncSession, reach: Reach) -> set[str] | None:
    """The record groups `reach` covers a branch of; None when it covers every record, as when the hospital
    keeps one record for all its branches."""
    if await records_shared(session):
        return None
    groups = await branch_groups(session)
    if reach.everywhere:
        return set(groups.values())
    return {groups[g.branch_id] for g in reach.grants if g.branch_id is not None and g.branch_id in groups}


async def reaches_group(
    session: AsyncSession, reach: Reach, record_group: str, permission: Permission
) -> bool:
    """Whether `reach` covers the person's record group. Another legal entity's record must answer like an
    unknown id (E01-S07-AC5, CTL-15)."""
    reached = await reached_groups(session, reach)
    if reached is None or record_group in reached:
        return True
    log.warning("access_denied", permission=str(permission), outside_scope=True)
    return False


@dataclass(frozen=True, slots=True)
class PersonAppointment:
    """`full` is False for a branch the viewer does not reach: only branch, date and department are set."""

    branch_id: UUID
    branch_name: str
    on: date
    department_name: str | None
    full: bool
    appointment_id: UUID | None = None
    ref: str | None = None
    start_time: datetime | None = None
    status: str | None = None
    doctor_name: str | None = None
    consult_mode: str | None = None


@dataclass(frozen=True, slots=True)
class PersonView:
    person_id: UUID
    full_name: str
    date_of_birth: date | None
    sex: str | None
    phone_last4: str | None
    preferred_locale: str | None
    appointments: tuple[PersonAppointment, ...]
    next_before: date | None  # a hospital day: pass as `before` for the older page; None on the last page
    version: int  # the ETag a correction sends back as If-Match (PATCH /persons/{person_id})


class PersonRecord:
    """The staff view of one person with their appointments at every branch (E01-S07-AC3, AC4)."""

    def __init__(self, sessions: SessionSource, audit: AuditWriter) -> None:
        self._sessions = sessions
        self._audit = audit

    async def view(
        self, principal: StaffPrincipal, person_id: UUID, client: Client, *, before: date | None = None
    ) -> PersonView:
        patients = principal.access.authorize(Permission.PATIENTS_READ)
        reads = principal.access.reach(Permission.APPOINTMENTS_READ)
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            session = uow.session
            person = await session.scalar(
                select(Patient).where(Patient.id == person_id, Patient.deleted_at.is_(None))
            )
            if person is None:
                raise NotFound()
            if not await reaches_group(session, patients, person.record_group, Permission.PATIENTS_READ):
                raise NotFound()
            same_group: list[UUID] | None = None  # None: every branch, as when records are shared
            if not await records_shared(session):
                groups = await branch_groups(session)
                same_group = [branch for branch, group in groups.items() if group == person.record_group]
            zone = ZoneInfo(await session.scalar(select(ClinicSettings.timezone)) or DEFAULT_TIMEZONE)
            query = (
                select(
                    Appointment, Branch.name.label("branch_name"), Department.name.label("department_name")
                )
                .join(Branch, Branch.id == Appointment.branch_id)
                .outerjoin(Department, Department.id == Appointment.department_id)
                .where(Appointment.patient_id == person_id)
                .order_by(Appointment.start_time.desc(), Appointment.id.desc())
            )
            if before is not None:
                query = query.where(Appointment.start_time < _midnight(before, zone))
            if same_group is not None:
                query = query.where(Appointment.branch_id.in_(same_group))
            rows = (await session.execute(query.limit(PAGE_SIZE + 1))).all()
            # Pages end at a whole day of the hospital's calendar and the cursor is that day, so paging never
            # reveals the time of a minimised appointment (E01-S07-AC3).
            last_day: date | None = None
            page = rows
            if len(rows) > PAGE_SIZE:
                last_day = rows[PAGE_SIZE - 1].Appointment.start_time.astimezone(zone).date()
                whole_day = query.where(Appointment.start_time >= _midnight(last_day, zone))
                page = (await session.execute(whole_day)).all()
            doctors = await _doctor_names(session, {row.Appointment.doctor_id for row in page})
            shown: list[PersonAppointment] = []
            elsewhere: set[UUID] = set()
            for row in page:
                visit: Appointment = row.Appointment
                on = visit.start_time.astimezone(zone).date()
                place = Place(visit.branch_id, visit.department_id)
                if reads.grants and principal.access.reaches(Permission.APPOINTMENTS_READ, place):
                    shown.append(
                        PersonAppointment(
                            visit.branch_id,
                            row.branch_name,
                            on,
                            row.department_name,
                            True,
                            visit.id,
                            visit.ref,
                            visit.start_time.astimezone(UTC),
                            visit.status,
                            doctors.get(visit.doctor_id),
                            visit.consult_mode,
                        )
                    )
                else:
                    shown.append(
                        PersonAppointment(visit.branch_id, row.branch_name, on, row.department_name, False)
                    )
                    elsewhere.add(visit.branch_id)
            for branch_id in sorted(elsewhere):
                self._audit.write(
                    session,
                    AuditEntry(
                        action=CROSS_BRANCH_VIEWED,
                        entity_type="patient",
                        entity_id=str(person_id),
                        patient_id=person_id,
                        branch_id=branch_id,
                        args={"view": "minimised"},
                        ip=client.ip,
                        user_agent=client.user_agent,
                    ),
                )
        return PersonView(
            person.id,
            person.full_name or "",
            person.date_of_birth,
            person.sex,
            person.phone_last4,
            person.preferred_locale,
            tuple(shown),
            last_day,
            person.version,
        )


def _midnight(day: date, zone: ZoneInfo) -> datetime:
    return datetime.combine(day, time.min, tzinfo=zone)


async def _doctor_names(session: AsyncSession, ids: Sequence[UUID] | set[UUID]) -> dict[UUID, str]:
    if not ids:
        return {}
    rows = await session.execute(select(Doctor.id, Doctor.name).where(Doctor.id.in_(ids)))
    return {row.id: row.name for row in rows}
