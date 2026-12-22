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
from datetime import UTC, date, datetime
from typing import Final
from uuid import UUID
from zoneinfo import ZoneInfo

import structlog
from sqlalchemy import Text, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from clinic.db.models import Appointment, ClinicSettings, Doctor, Patient
from clinic.identity.app.access import Place, StaffPrincipal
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
CROSS_BRANCH_VIEWED: Final = "patient.cross_branch_viewed"


def _schema(session: AsyncSession) -> str:
    """The tenant schema the session's engine maps tables to; a function call needs it spelled out."""
    return str(session.get_bind().get_execution_options()["schema_translate_map"][None])


async def record_group_for(session: AsyncSession, branch_id: UUID) -> str | None:
    """The record group of a branch, or None for a branch this tenant does not have."""
    call = getattr(func, _schema(session)).record_group_for(branch_id, type_=Text())
    group: str | None = await session.scalar(select(call))
    return group


async def records_shared(session: AsyncSession) -> bool:
    """The hospital setting that makes the whole tenant one record group."""
    doc = await session.scalar(select(ClinicSettings.settings_doc))
    return bool((doc or {}).get(SHARE_RECORD_ACROSS_BRANCHES, False))


async def branch_groups(session: AsyncSession) -> dict[UUID, str]:
    """Every branch of the tenant with its record group."""
    group = getattr(func, _schema(session)).record_group_for(Branch.id, type_=Text())
    return {row.id: row.group for row in await session.execute(select(Branch.id, group.label("group")))}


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
    next_before: datetime | None  # pass as `before` for the older page; None when this is the last


class PersonRecord:
    """The staff view of one person with their appointments at every branch (E01-S07-AC3, AC4)."""

    def __init__(self, sessions: SessionSource, audit: AuditWriter) -> None:
        self._sessions = sessions
        self._audit = audit

    async def view(
        self, principal: StaffPrincipal, person_id: UUID, client: Client, *, before: datetime | None = None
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
            same_group: list[UUID] | None = None  # None: every branch, as when records are shared
            if not await records_shared(session):
                groups = await branch_groups(session)
                reached = (
                    groups.keys()
                    if patients.everywhere
                    else {grant.branch_id for grant in patients.grants if grant.branch_id is not None}
                )
                if person.record_group not in {groups[branch] for branch in reached if branch in groups}:
                    # Another legal entity's record: the same answer as an unknown id (E01-S07-AC5, CTL-15).
                    log.warning("access_denied", permission=str(Permission.PATIENTS_READ), outside_scope=True)
                    raise NotFound()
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
                .limit(PAGE_SIZE + 1)
            )
            if before is not None:
                query = query.where(Appointment.start_time < before)
            if same_group is not None:
                query = query.where(Appointment.branch_id.in_(same_group))
            rows = (await session.execute(query)).all()
            page = rows[:PAGE_SIZE]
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
        more = len(rows) > PAGE_SIZE
        return PersonView(
            person.id,
            person.full_name or "",
            person.date_of_birth,
            person.sex,
            person.phone_last4,
            person.preferred_locale,
            tuple(shown),
            page[-1].Appointment.start_time if more and page else None,
        )


async def _doctor_names(session: AsyncSession, ids: Sequence[UUID] | set[UUID]) -> dict[UUID, str]:
    if not ids:
        return {}
    rows = await session.execute(select(Doctor.id, Doctor.name).where(Doctor.id.in_(ids)))
    return {row.id: row.name for row in rows}
