"""Weekly OPD sessions of one doctor across branches (E01-S04; data LLD 3.4). Pure rules, no I/O.

A doctor is one person: two sessions on the same weekday whose validity dates meet may not overlap in
time, whatever their branches (AC1; `ex_doctor_schedules_no_overlap` has the last word on a race).
Between sessions at two different branches the doctor also needs the hospital's travel buffer (AC2);
sessions at the same branch may touch. Validity dates are inclusive, as the exclusion constraint reads them.
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Final, Literal
from uuid import UUID
from zoneinfo import ZoneInfo

MIN_SLOT_MINUTES: Final = 5
MAX_SLOT_MINUTES: Final = 240
DEFAULT_TRAVEL_BUFFER_MINUTES: Final = 30  # E01-S04-AC2, Proposed default of roster.travel_buffer_minutes
MAX_SESSIONS: Final = 70  # ten a day, every day

type ProblemKind = Literal["roster_overlap", "travel_buffer_too_short"]


@dataclass(frozen=True, slots=True)
class Session:
    branch_id: UUID
    department_id: UUID | None
    weekday: int  # 0 = Monday
    start: time
    end: time
    slot_minutes: int
    valid_from: date | None = None
    valid_to: date | None = None

    def problems(self) -> list[str]:
        """Field codes for a session that cannot be saved on its own."""
        found = []
        if not 0 <= self.weekday <= 6:
            found.append("weekday_out_of_range")
        if self.end <= self.start:
            found.append("end_before_start")
        if not MIN_SLOT_MINUTES <= self.slot_minutes <= MAX_SLOT_MINUTES:
            found.append("slot_minutes_out_of_range")
        elif self.start < self.end and _minutes(self.end) - _minutes(self.start) < self.slot_minutes:
            found.append("shorter_than_one_slot")
        if self.valid_from and self.valid_to and self.valid_to < self.valid_from:
            found.append("valid_to_before_valid_from")
        return found

    def dates_meet(self, other: Session) -> bool:
        return (self.valid_to is None or other.valid_from is None or other.valid_from <= self.valid_to) and (
            other.valid_to is None or self.valid_from is None or self.valid_from <= other.valid_to
        )

    def covers(self, branch_id: UUID, start: datetime, end: datetime) -> bool:
        """Whether a booking from `start` to `end` (local, aware) lies inside this session."""
        day = start.date()
        return (
            self.branch_id == branch_id
            and day.weekday() == self.weekday
            and (self.valid_from is None or self.valid_from <= day)
            and (self.valid_to is None or day <= self.valid_to)
            and end.date() == day
            and self.start <= start.time()
            and end.time() <= self.end
        )


@dataclass(frozen=True, slots=True)
class RosterProblem:
    """The first rule a roster breaks, and the session it collides with."""

    kind: ProblemKind
    session: Session
    other: Session


def _minutes(clock: time) -> int:
    return clock.hour * 60 + clock.minute


def _clash(a: Session, b: Session, buffer_minutes: int) -> ProblemKind | None:
    if a.weekday != b.weekday or not a.dates_meet(b):
        return None
    if a.start < b.end and b.start < a.end:
        return "roster_overlap"
    if a.branch_id == b.branch_id:
        return None
    gap = _minutes(b.start) - _minutes(a.end) if a.end <= b.start else _minutes(a.start) - _minutes(b.end)
    return "travel_buffer_too_short" if gap < buffer_minutes else None


def check_roster(
    sessions: Sequence[Session], others: Iterable[Session], buffer_minutes: int
) -> RosterProblem | None:
    """`sessions` replace one branch's roster; `others` are the doctor's sessions at every other branch."""
    kept = list(others)
    for index, session in enumerate(sessions):
        for other in [*sessions[:index], *kept]:
            kind = _clash(session, other, buffer_minutes)
            if kind is not None:
                return RosterProblem(kind, session, other)
    return None


@dataclass(frozen=True, slots=True)
class Booking:
    """An upcoming booking that holds a slot, as the roster check sees it."""

    id: UUID
    branch_id: UUID
    start: datetime  # aware
    end: datetime


def uncovered(bookings: Iterable[Booking], sessions: Sequence[Session], zone: ZoneInfo) -> list[Booking]:
    """The bookings that no session of the new roster holds any more (E01-S04-AC4), soonest first."""
    left = [
        booking
        for booking in bookings
        if not any(
            s.covers(booking.branch_id, booking.start.astimezone(zone), booking.end.astimezone(zone))
            for s in sessions
        )
    ]
    return sorted(left, key=lambda booking: booking.start)


def describe(session: Session) -> dict[str, str | int | None]:
    """The session as the 409 body names it: ids, weekday and times only."""
    return {
        "branch_id": str(session.branch_id),
        "department_id": str(session.department_id) if session.department_id else None,
        "weekday": session.weekday,
        "start": session.start.strftime("%H:%M"),
        "end": session.end.strftime("%H:%M"),
    }


def day_bounds(day: date, zone: ZoneInfo) -> tuple[datetime, datetime]:
    start = datetime.combine(day, time.min, tzinfo=zone)
    return start, start + timedelta(days=1)
