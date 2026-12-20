"""When doctors are free at which branch (data LLD 3.4, 3.6; E01-S04-AC3, E01-S08). Pure functions, no I/O.

A doctor is one person: a booking or hold at any branch makes them busy at every branch, and leave without a
branch applies at every branch. Local times (rosters, leave, holidays) are read on the clock of the branch
they belong to; busy intervals are exact instants. Every range is start inclusive and end exclusive.
"""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from uuid import UUID
from zoneinfo import ZoneInfo


@dataclass(frozen=True, slots=True)
class RosterBlock:
    """One weekly OPD session of `doctor_schedules`. `valid_to` is the last day it applies, as the roster's
    exclusion constraint reads it (daterange with '[]')."""

    doctor_id: UUID
    branch_id: UUID
    department_id: UUID | None
    weekday: int  # 0 = Monday
    start: time
    end: time
    slot_minutes: int
    valid_from: date | None = None
    valid_to: date | None = None

    def applies_on(self, day: date) -> bool:
        return (
            day.weekday() == self.weekday
            and (self.valid_from is None or self.valid_from <= day)
            and (self.valid_to is None or day <= self.valid_to)
        )


@dataclass(frozen=True, slots=True)
class Leave:
    """A day off, or part of one; without a branch it applies at every branch (E01-S04-AC3)."""

    doctor_id: UUID
    day: date
    branch_id: UUID | None = None
    from_time: time | None = None  # both None: the whole day
    to_time: time | None = None


@dataclass(frozen=True, slots=True)
class Closure:
    """A holiday of one branch, or of every branch: closed, or open only between two local times."""

    day: date
    branch_id: UUID | None = None
    open_from: time | None = None  # both None: closed all day
    open_to: time | None = None


@dataclass(frozen=True, slots=True)
class Interval:
    start: datetime  # aware
    end: datetime

    def overlaps(self, start: datetime, end: datetime) -> bool:
        return self.start < end and start < self.end


@dataclass(frozen=True, slots=True)
class OpenSlot:
    """A slot nobody holds. `unconfirmed` marks a slot copied from a HIS that does not answer now: it may be
    shown but not booked instantly (E01-S08-AC3)."""

    doctor_id: UUID
    branch_id: UUID
    department_id: UUID | None
    start: datetime  # aware, on the branch's clock
    end: datetime
    unconfirmed: bool = False


@dataclass(frozen=True)
class Calendar:
    """Everything that decides when some doctors are free, loaded once for a window."""

    zones: Mapping[UUID, ZoneInfo]  # per branch
    blocks: Sequence[RosterBlock] = ()
    leaves: Sequence[Leave] = ()
    closures: Sequence[Closure] = ()
    busy: Mapping[UUID, Sequence[Interval]] = field(default_factory=dict)  # per doctor, every branch
    # Slots a HIS reported free at a branch it masters; they replace that branch's roster (E04).
    his_slots: Sequence[OpenSlot] = ()


@dataclass(frozen=True, slots=True)
class Window:
    """The local days to search: today on each branch's clock and the `days - 1` that follow, never past the
    hospital's booking window."""

    now: datetime  # aware
    days: int

    def days_at(self, tz: ZoneInfo) -> tuple[date, date]:
        first = self.now.astimezone(tz).date()
        return first, first + timedelta(days=self.days - 1)


def _local(day: date, clock: time, tz: ZoneInfo) -> datetime:
    return datetime.combine(day, clock, tzinfo=tz)


def _leave_covers(leave: Leave, slot_start: datetime, slot_end: datetime, tz: ZoneInfo) -> bool:
    if leave.from_time is None or leave.to_time is None:
        return True
    return (
        slot_start < _local(leave.day, leave.to_time, tz)
        and _local(leave.day, leave.from_time, tz) < slot_end
    )


def _closure_allows(closure: Closure, slot_start: datetime, slot_end: datetime, tz: ZoneInfo) -> bool:
    if closure.open_from is None or closure.open_to is None:
        return False
    return _local(closure.day, closure.open_from, tz) <= slot_start and slot_end <= _local(
        closure.day, closure.open_to, tz
    )


class _Rules:
    """Leave, closures and busy intervals, indexed for the slot loop."""

    def __init__(self, calendar: Calendar) -> None:
        self._leaves: dict[tuple[UUID, date], list[Leave]] = {}
        for leave in calendar.leaves:
            self._leaves.setdefault((leave.doctor_id, leave.day), []).append(leave)
        self._closures: dict[date, list[Closure]] = {}
        for closure in calendar.closures:
            self._closures.setdefault(closure.day, []).append(closure)
        self._busy = calendar.busy

    def free(self, doctor_id: UUID, branch_id: UUID, start: datetime, end: datetime, tz: ZoneInfo) -> bool:
        day = start.date()
        for leave in self._leaves.get((doctor_id, day), ()):
            if (leave.branch_id is None or leave.branch_id == branch_id) and _leave_covers(
                leave, start, end, tz
            ):
                return False
        for closure in self._closures.get(day, ()):
            if (closure.branch_id is None or closure.branch_id == branch_id) and not _closure_allows(
                closure, start, end, tz
            ):
                return False
        return not any(interval.overlaps(start, end) for interval in self._busy.get(doctor_id, ()))


def block_slots(block: RosterBlock, day: date, tz: ZoneInfo) -> Iterable[tuple[datetime, datetime]]:
    """Whole slots of one session on one day; a partial slot at the end is dropped, as in Phase 1."""
    step = timedelta(minutes=block.slot_minutes)
    cursor, block_end = _local(day, block.start, tz), _local(day, block.end, tz)
    while cursor + step <= block_end:
        yield cursor, cursor + step
        cursor += step


def free_slots(
    calendar: Calendar, window: Window, *, unconfirmed: frozenset[UUID] = frozenset()
) -> list[OpenSlot]:
    """Every slot in the window that a roster or a HIS offers and that no leave, holiday, booking or hold
    takes, starting after `window.now`. `unconfirmed` names branches whose HIS does not answer now."""
    rules = _Rules(calendar)
    found: list[OpenSlot] = []
    for block in calendar.blocks:
        tz = calendar.zones[block.branch_id]
        first, last = window.days_at(tz)
        day = first
        while day <= last:
            if block.applies_on(day):
                for start, end in block_slots(block, day, tz):
                    if start > window.now and rules.free(block.doctor_id, block.branch_id, start, end, tz):
                        found.append(
                            OpenSlot(block.doctor_id, block.branch_id, block.department_id, start, end)
                        )
            day += timedelta(days=1)
    for slot in calendar.his_slots:
        tz = calendar.zones[slot.branch_id]
        start, end = slot.start.astimezone(tz), slot.end.astimezone(tz)
        first, last = window.days_at(tz)
        if (
            start > window.now
            and first <= start.date() <= last
            and not any(interval.overlaps(start, end) for interval in calendar.busy.get(slot.doctor_id, ()))
        ):
            found.append(
                OpenSlot(
                    slot.doctor_id,
                    slot.branch_id,
                    slot.department_id,
                    start,
                    end,
                    unconfirmed=slot.branch_id in unconfirmed,
                )
            )
    found.sort(key=lambda slot: (slot.start, slot.doctor_id, slot.branch_id))
    return found
