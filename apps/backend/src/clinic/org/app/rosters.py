"""Weekly rosters per branch and department (E01-S04; backend LLD 7.3 schedule rows).

A save replaces the doctor's in-person sessions at one branch. In order: the doctor row is locked (bookings
under way finish first), the caller's reach is checked for every branch and department the change touches
(another branch's roster is 404), an HIS-mastered branch refuses with MANAGED_BY_HIS, the sessions are checked
on their own (422), against each other (422, as in Phase 1) and against the doctor's sessions elsewhere
(409 ROSTER_OVERLAP or TRAVEL_BUFFER_TOO_SHORT; only ROSTER_OVERLAP when the other session is hidden).
Upcoming bookings the new hours no longer hold are never cancelled: without `confirm_affected` the save is
refused with their list, with it they are flagged for the front desk to reschedule. The audit row and the
`roster.changed` event commit with the change.
"""

from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from datetime import date, datetime, time
from typing import Final, Protocol
from uuid import UUID

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from clinic.db.models import Appointment, DoctorSchedule
from clinic.identity.app.access import Place, StaffPrincipal
from clinic.identity.domain.permissions import Permission
from clinic.org.domain.errors import (
    AffectedBookingsError,
    ManagedByHisError,
    RosterOverlapError,
    TravelBufferTooShortError,
)
from clinic.org.domain.roster import (
    MAX_SESSIONS,
    Booking,
    RosterProblem,
    Session,
    check_roster,
    describe,
    uncovered,
)
from clinic.org.infra import rosters_repo as repo
from clinic.services.clinic_settings import ClinicSettingsView
from clinic.shared.db.unit_of_work import SessionSource, UnitOfWork
from clinic.shared.errors import FieldProblem, NotFound, PreconditionFailed, ProblemError, ValidationProblem
from clinic.shared.events import ROSTER_CHANGED
from clinic.shared.outbox import DomainEvent
from clinic.shared.ports import AuditEntry, AuditWriter
from clinic.shared.tenancy import current_tenant

QUEUE_REASON: Final = (
    "roster_changed"  # the front-desk reschedule list reads appointments.staff_attention_reason
)
ROSTER_EXCLUSION: Final = "ex_doctor_schedules_no_overlap"
HIDDEN_CLASH: Final = "The doctor has another commitment at that time."

_FIELD_OF: Final = {
    "weekday_out_of_range": "weekday",
    "end_before_start": "end",
    "shorter_than_one_slot": "end",
    "slot_minutes_out_of_range": "slot_minutes",
    "valid_to_before_valid_from": "valid_to",
}


class SettingsSource(Protocol):
    async def get(self) -> ClinicSettingsView: ...


@dataclass(frozen=True, slots=True)
class SessionView:
    id: UUID
    branch_id: UUID
    department_id: UUID | None
    weekday: int
    start: time
    end: time
    slot_minutes: int
    valid_from: date | None
    valid_to: date | None
    consult_mode: str
    source: str
    synced_at: datetime | None


@dataclass(frozen=True, slots=True)
class BranchRoster:
    branch_id: UUID
    branch_name: str
    managed_by_his: bool
    last_synced_at: datetime | None


@dataclass(frozen=True, slots=True)
class RosterView:
    doctor_id: UUID
    version: int
    branches: list[BranchRoster]
    sessions: list[SessionView]


@dataclass(frozen=True, slots=True)
class AffectedView:
    appointment_id: UUID
    reference: str
    branch_id: UUID
    start: datetime
    end: datetime


@dataclass(frozen=True, slots=True)
class RosterChange:
    doctor_id: UUID
    branch_id: UUID
    sessions: tuple[Session, ...]
    confirm_affected: bool = False


@dataclass(frozen=True, slots=True)
class RosterSaved:
    roster: RosterView
    queued: list[AffectedView]


@dataclass(frozen=True, slots=True)
class _Prepared:
    doctor_version: int
    branch: repo.BranchFacts
    replaced: list[DoctorSchedule]
    affected: list[tuple[Appointment, Booking]]


class Rosters:
    def __init__(
        self,
        router: SessionSource,
        settings: SettingsSource,
        audit: AuditWriter,
        clock: Callable[[], datetime],
    ) -> None:
        self._router = router
        self._settings = settings
        self._audit = audit
        self._clock = clock

    async def read(
        self, principal: StaffPrincipal, doctor_id: UUID, branch_id: UUID | None = None
    ) -> RosterView:
        """The doctor's sessions at the branches the caller may see; one branch when `branch_id` is given."""
        principal.access.authorize(Permission.DOCTORS_READ, Place(branch_id) if branch_id else None)
        async with UnitOfWork(self._router, current_tenant()) as uow:
            return await _load_view(uow.session, principal, doctor_id, branch_id)

    async def preview(self, principal: StaffPrincipal, change: RosterChange) -> list[AffectedView]:
        """The upcoming bookings the change would leave outside the doctor's hours; writes nothing."""
        change = _at_its_branch(change)
        async with UnitOfWork(self._router, current_tenant()) as uow:
            prepared = await self._prepare(uow.session, principal, change, lock=False)
            return [_affected(row) for row, _ in prepared.affected]

    async def save(
        self, principal: StaffPrincipal, change: RosterChange, expected_version: int
    ) -> RosterSaved:
        change = _at_its_branch(change)
        try:
            async with UnitOfWork(self._router, current_tenant()) as uow:
                prepared = await self._prepare(
                    uow.session, principal, change, lock=True, expected_version=expected_version
                )
                if prepared.affected and not change.confirm_affected:
                    listed = [_affected(row) for row, _ in prepared.affected]
                    raise AffectedBookingsError(
                        f"{len(listed)} booked appointment(s) fall outside the new hours. Confirm to send "
                        "them to the front desk to reschedule; nothing is cancelled.",
                        reason="affected_bookings",
                        affected=[wire(item) for item in listed],
                    )
                queued = await self._write(uow, principal, change, prepared)
                roster = await _load_view(uow.session, principal, change.doctor_id, None)
                return RosterSaved(roster, queued)
        except IntegrityError as error:
            if ROSTER_EXCLUSION not in str(error.orig):
                raise
            raise RosterOverlapError(
                "The doctor already has a session at that time; it was saved by someone else meanwhile."
            ) from None

    async def _prepare(
        self,
        session: AsyncSession,
        principal: StaffPrincipal,
        change: RosterChange,
        *,
        lock: bool,
        expected_version: int | None = None,
    ) -> _Prepared:
        view = await self._settings.get()
        doctor = await repo.find_doctor(session, change.doctor_id, lock=lock)
        if doctor is None:
            raise NotFound("Doctor not found.")
        branch = await repo.branch_facts(session, change.doctor_id, change.branch_id, view.tz)
        stored = list(await repo.sessions_of(session, change.doctor_id))
        replaced = [
            row for row in stored if row.branch_id == change.branch_id and row.consult_mode == repo.IN_PERSON
        ]
        _authorize(principal, change, replaced)
        if branch is None:
            raise NotFound("Branch not found.")
        if expected_version is not None and doctor.version != expected_version:
            raise PreconditionFailed("This roster was changed meanwhile. Please reload it and try again.")
        if branch.his_mastered:
            raise ManagedByHisError(
                "This branch's rosters come from the hospital system. Change them there.",
                last_synced_at=branch.last_synced_at.isoformat() if branch.last_synced_at else None,
            )
        await _check_fields(session, change, branch)
        others = [repo.as_session(row) for row in stored if row not in replaced]
        buffer = await repo.travel_buffer_minutes(session)
        problem = check_roster(change.sessions, others, buffer)
        if problem is not None:
            raise _clash(principal, problem, buffer)
        bookings = await repo.upcoming_bookings(
            session, change.doctor_id, change.branch_id, self._clock(), lock=lock
        )
        left = {booking.id for booking in uncovered((b for _, b in bookings), change.sessions, branch.zone)}
        return _Prepared(doctor.version, branch, replaced, [pair for pair in bookings if pair[1].id in left])

    async def _write(
        self, uow: UnitOfWork, principal: StaffPrincipal, change: RosterChange, prepared: _Prepared
    ) -> list[AffectedView]:
        session = uow.session
        before = [describe(repo.as_session(row)) for row in prepared.replaced]
        for row in prepared.replaced:
            await session.delete(row)
        await session.flush()
        session.add_all(
            DoctorSchedule(
                doctor_id=change.doctor_id,
                branch_id=change.branch_id,
                department_id=item.department_id,
                weekday=item.weekday,
                start_time=item.start,
                end_time=item.end,
                slot_minutes=item.slot_minutes,
                valid_from=item.valid_from,
                valid_to=item.valid_to,
            )
            for item in change.sessions
        )
        await session.flush()
        now = self._clock()
        for appointment, _ in prepared.affected:
            if appointment.staff_attention_reason is None:
                appointment.staff_attention_reason = QUEUE_REASON
            appointment.staff_attention_at = now
        doctor = await repo.find_doctor(session, change.doctor_id, lock=True)
        if doctor is None:  # locked by _prepare in this transaction, so it cannot have gone
            raise NotFound("Doctor not found.")
        doctor.version += 1
        doctor.updated_by = principal.user_id
        await session.flush()
        uow.outbox.add(
            DomainEvent.of(
                ROSTER_CHANGED,
                change.doctor_id,
                {"doctor_id": change.doctor_id, "branch_id": change.branch_id, "effective_at": now},
            )
        )
        self._audit.write(
            session,
            AuditEntry(
                action="roster.changed",
                entity_type="doctor",
                entity_id=str(change.doctor_id),
                branch_id=change.branch_id,
                before={"sessions": before},
                after={"sessions": [describe(item) for item in change.sessions]},
                args={
                    "doctor_id": str(change.doctor_id),
                    "branch_id": str(change.branch_id),
                    "sessions": len(change.sessions),
                    "queued": len(prepared.affected),
                },
            ),
        )
        return [_affected(row) for row, _ in prepared.affected]


def _at_its_branch(change: RosterChange) -> RosterChange:
    """Every session belongs to the roster's branch: one naming another is refused (422), so the checks that
    follow (reach, overlap, HIS master, bookings) all look at the branch the caller was authorized for."""
    problems = [
        FieldProblem(
            f"/sessions/{index}/branch_id", "branch_mismatch", "Save each branch's sessions on its own."
        )
        for index, item in enumerate(change.sessions)
        if item.branch_id != change.branch_id
    ]
    if problems:
        raise ValidationProblem("Some sessions are not valid. Nothing was saved.", problems)
    sessions = tuple(replace(item, branch_id=change.branch_id) for item in change.sessions)
    return replace(change, sessions=sessions)


def _clash(principal: StaffPrincipal, problem: RosterProblem, buffer: int) -> ProblemError:
    """The clashing session is described only to a caller who may read its branch and department; anyone
    else learns only that the doctor is busy, not where or when (AC7). For them an overlap and a short travel
    buffer are the same answer: a different code would tell that the other session is close, not on top."""
    other = problem.other
    if not _can_read(principal, other):
        return RosterOverlapError(HIDDEN_CLASH)
    shown = {"session": describe(other)}
    if problem.kind == "roster_overlap":
        return RosterOverlapError("The doctor already has a session at that time.", **shown)
    detail = "The doctor needs more time to travel between these branches."
    return TravelBufferTooShortError(detail, buffer_minutes=buffer, **shown)


def _can_read(principal: StaffPrincipal, other: Session) -> bool:
    place = Place(other.branch_id, other.department_id)
    return any(
        Permission.DOCTORS_READ in grant.permissions and grant.covers(place)
        for grant in principal.access.grants
    )


def _authorize(principal: StaffPrincipal, change: RosterChange, replaced: Iterable[DoctorSchedule]) -> None:
    """Every branch and department the change touches must be in the caller's reach (404 outside it)."""
    places = {Place(change.branch_id, item.department_id) for item in change.sessions}
    places |= {Place(change.branch_id, row.department_id) for row in replaced}
    for place in places or {Place(change.branch_id)}:
        principal.access.authorize(Permission.DOCTORS_SCHEDULE_MANAGE, place)


async def _check_fields(session: AsyncSession, change: RosterChange, branch: repo.BranchFacts) -> None:
    problems: list[FieldProblem] = []
    if not branch.doctor_linked:
        problems.append(FieldProblem("/branch_id", "doctor_not_at_branch", "The doctor does not work here."))
    if len(change.sessions) > MAX_SESSIONS:
        problems.append(FieldProblem("/sessions", "too_long", f"At most {MAX_SESSIONS} sessions."))
    for index, item in enumerate(change.sessions):
        for code in item.problems():
            problems.append(FieldProblem(f"/sessions/{index}/{_FIELD_OF[code]}", code, _MESSAGES[code]))
    wanted = {item.department_id for item in change.sessions if item.department_id is not None}
    open_here = await repo.departments_open(session, change.doctor_id, change.branch_id, wanted)
    for index, item in enumerate(change.sessions):
        if item.department_id is not None and item.department_id not in open_here:
            problems.append(
                FieldProblem(
                    f"/sessions/{index}/department_id",
                    "department_not_at_branch",
                    "The doctor does not work in this department at this branch.",
                )
            )
    if not problems:
        clash = check_roster(change.sessions, (), 0)
        if clash is not None:
            index = change.sessions.index(clash.session)
            problems.append(
                FieldProblem(f"/sessions/{index}", "overlaps_another_session", "Two sessions overlap.")
            )
    if problems:
        raise ValidationProblem("Some sessions are not valid. Nothing was saved.", problems)


_MESSAGES: Final = {
    "weekday_out_of_range": "Use 0 (Monday) to 6 (Sunday).",
    "end_before_start": "The session must end after it starts.",
    "shorter_than_one_slot": "The session is shorter than one slot.",
    "slot_minutes_out_of_range": "Use 5 to 240 minutes per slot.",
    "valid_to_before_valid_from": "The last day is before the first day.",
}


async def _load_view(
    session: AsyncSession, principal: StaffPrincipal, doctor_id: UUID, branch_id: UUID | None
) -> RosterView:
    reach = principal.access.authorize(Permission.DOCTORS_READ)
    doctor = await repo.find_doctor(session, doctor_id, lock=False)
    if doctor is None:
        raise NotFound("Doctor not found.")
    rows = [
        row
        for row in await repo.sessions_of(session, doctor_id)
        if row.branch_id is not None
        and (branch_id is None or row.branch_id == branch_id)
        and any(grant.covers(Place(row.branch_id, row.department_id)) for grant in reach.grants)
    ]
    shown = {row.branch_id for row in rows if row.branch_id is not None}
    if branch_id is not None:
        shown.add(branch_id)
    branches = await repo.branches_named(session, shown)
    synced = await repo.last_synced(session, list(branches))
    return RosterView(
        doctor_id=doctor_id,
        version=doctor.version,
        branches=[
            BranchRoster(branch, name, master == "his", synced.get(branch))
            for branch, (name, master) in sorted(branches.items(), key=lambda item: item[1][0])
        ],
        sessions=[_session_view(row) for row in rows],
    )


def _session_view(row: DoctorSchedule) -> SessionView:
    if row.branch_id is None:
        raise ValueError(f"roster row {row.id} has no branch")
    return SessionView(
        id=row.id,
        branch_id=row.branch_id,
        department_id=row.department_id,
        weekday=row.weekday,
        start=row.start_time,
        end=row.end_time,
        slot_minutes=row.slot_minutes,
        valid_from=row.valid_from,
        valid_to=row.valid_to,
        consult_mode=row.consult_mode,
        source=row.source,
        synced_at=row.synced_at,
    )


def _affected(row: Appointment) -> AffectedView:
    if row.branch_id is None:
        raise ValueError(f"appointment {row.id} has no branch")
    return AffectedView(row.id, row.ref, row.branch_id, row.start_time, row.end_time)


def wire(item: AffectedView) -> dict[str, str]:
    """An affected booking as a problem extension: ids, the reference and UTC times."""
    return {
        "appointment_id": str(item.appointment_id),
        "reference": item.reference,
        "branch_id": str(item.branch_id),
        "start": item.start.isoformat().replace("+00:00", "Z"),
        "end": item.end.isoformat().replace("+00:00", "Z"),
    }
