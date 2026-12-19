"""Free slots across branches (E01-S04-AC3, E01-S08-AC3): leave, holidays, bookings and HIS slots."""

import uuid
from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from clinic.scheduling.domain.calendar import (
    Calendar,
    Closure,
    Interval,
    Leave,
    OpenSlot,
    RosterBlock,
    Window,
    free_slots,
)

IST = ZoneInfo("Asia/Kolkata")
RAO, MEHTA = uuid.UUID(int=1), uuid.UUID(int=2)
WHITEFIELD, KORAMANGALA = uuid.UUID(int=11), uuid.UUID(int=12)
ORTHO = uuid.UUID(int=21)
MONDAY = date(2031, 3, 17)  # a Monday
NOW = datetime(2031, 3, 16, 12, 0, tzinfo=UTC)  # Sunday evening in IST: the window starts on Sunday


def session(doctor: uuid.UUID, branch: uuid.UUID, start: int, end: int, weekday: int = 0) -> RosterBlock:
    return RosterBlock(doctor, branch, ORTHO, weekday, time(start), time(end), 30)


def week(
    *blocks: RosterBlock,
    leaves: Sequence[Leave] = (),
    closures: Sequence[Closure] = (),
    busy: Mapping[uuid.UUID, Sequence[Interval]] | None = None,
    his_slots: Sequence[OpenSlot] = (),
    unconfirmed: frozenset[uuid.UUID] = frozenset(),
    days: int = 7,
) -> list[OpenSlot]:
    cal = Calendar(
        zones={WHITEFIELD: IST, KORAMANGALA: IST},
        blocks=blocks,
        leaves=leaves,
        closures=closures,
        busy=busy or {},
        his_slots=his_slots,
    )
    return free_slots(cal, Window(NOW, days), unconfirmed=unconfirmed)


def at(day: date, hour: int, minute: int = 0) -> datetime:
    return datetime.combine(day, time(hour, minute), tzinfo=IST)


def test_a_session_gives_whole_slots_on_its_weekday_only() -> None:
    slots = week(session(RAO, WHITEFIELD, 9, 11))
    assert [s.start for s in slots] == [at(MONDAY, 9), at(MONDAY, 9, 30), at(MONDAY, 10), at(MONDAY, 10, 30)]
    assert {s.branch_id for s in slots} == {WHITEFIELD}
    assert all(s.end - s.start == timedelta(minutes=30) for s in slots)


def test_e01_s04_ac3_leave_without_a_branch_hides_the_doctor_at_every_branch() -> None:
    blocks = (session(RAO, WHITEFIELD, 9, 10), session(RAO, KORAMANGALA, 14, 15))
    assert {s.branch_id for s in week(*blocks)} == {WHITEFIELD, KORAMANGALA}
    assert week(*blocks, leaves=[Leave(RAO, MONDAY)]) == []


def test_leave_at_one_branch_leaves_the_other_branch_open() -> None:
    blocks = (session(RAO, WHITEFIELD, 9, 10), session(RAO, KORAMANGALA, 14, 15))
    slots = week(*blocks, leaves=[Leave(RAO, MONDAY, branch_id=WHITEFIELD)])
    assert {s.branch_id for s in slots} == {KORAMANGALA}


def test_part_day_leave_hides_only_the_slots_it_overlaps() -> None:
    slots = week(
        session(RAO, WHITEFIELD, 9, 11), leaves=[Leave(RAO, MONDAY, None, time(9, 30), time(10, 15))]
    )
    assert [s.start for s in slots] == [at(MONDAY, 9), at(MONDAY, 10, 30)]


def test_leave_of_another_doctor_changes_nothing() -> None:
    assert len(week(session(RAO, WHITEFIELD, 9, 10), leaves=[Leave(MEHTA, MONDAY)])) == 2


def test_a_closed_holiday_and_reduced_hours() -> None:
    blocks = (session(RAO, WHITEFIELD, 9, 11), session(MEHTA, KORAMANGALA, 9, 11))
    closed = week(*blocks, closures=[Closure(MONDAY, WHITEFIELD)])
    assert {s.doctor_id for s in closed} == {MEHTA}
    everywhere = week(*blocks, closures=[Closure(MONDAY)])
    assert everywhere == []
    reduced = week(*blocks, closures=[Closure(MONDAY, None, time(9, 30), time(10, 30))])
    assert sorted({s.start for s in reduced}) == [at(MONDAY, 9, 30), at(MONDAY, 10)]


def test_a_booking_at_one_branch_makes_the_doctor_busy_at_the_other() -> None:
    blocks = (session(RAO, WHITEFIELD, 9, 10), session(RAO, KORAMANGALA, 9, 10, weekday=1))
    tuesday = MONDAY + timedelta(days=1)
    busy = {
        RAO: [Interval(at(MONDAY, 9), at(MONDAY, 9, 30)), Interval(at(tuesday, 9, 15), at(tuesday, 9, 45))]
    }
    slots = week(*blocks, busy=busy)
    assert [(s.branch_id, s.start) for s in slots] == [(WHITEFIELD, at(MONDAY, 9, 30))]


def test_slots_that_started_already_or_lie_past_the_window_are_left_out() -> None:
    now_monday = datetime.combine(MONDAY, time(9, 10), tzinfo=IST).astimezone(UTC)
    cal = Calendar(zones={WHITEFIELD: IST}, blocks=[session(RAO, WHITEFIELD, 9, 10)])
    assert [s.start for s in free_slots(cal, Window(now_monday, 1))] == [at(MONDAY, 9, 30)]
    # Sunday through Sunday: the next Monday is outside a 7-day window that starts on Sunday.
    assert len(week(session(RAO, WHITEFIELD, 9, 10), days=7)) == 2
    assert len(week(session(RAO, WHITEFIELD, 9, 10), days=9)) == 4


def test_validity_dates_bound_a_session() -> None:
    later = RosterBlock(
        RAO, WHITEFIELD, ORTHO, 0, time(9), time(10), 30, valid_from=MONDAY + timedelta(days=7)
    )
    ended = RosterBlock(RAO, WHITEFIELD, ORTHO, 0, time(9), time(10), 30, valid_to=MONDAY - timedelta(days=1))
    assert week(later) == []
    assert week(ended) == []
    assert len(week(later, days=14)) == 2


def test_his_slots_are_free_unless_booked_and_unconfirmed_while_the_his_is_down() -> None:
    his = [
        OpenSlot(MEHTA, KORAMANGALA, ORTHO, at(MONDAY, 11), at(MONDAY, 11, 20)),
        OpenSlot(MEHTA, KORAMANGALA, ORTHO, at(MONDAY, 11, 20), at(MONDAY, 11, 40)),
    ]
    busy = {MEHTA: [Interval(at(MONDAY, 11), at(MONDAY, 11, 20))]}
    up = week(his_slots=his, busy=busy)
    assert [(s.start, s.unconfirmed) for s in up] == [(at(MONDAY, 11, 20), False)]
    down = week(his_slots=his, busy=busy, unconfirmed=frozenset({KORAMANGALA}))
    assert [(s.start, s.unconfirmed) for s in down] == [(at(MONDAY, 11, 20), True)]


def test_results_come_in_time_order_across_branches() -> None:
    slots = week(session(RAO, WHITEFIELD, 10, 11), session(MEHTA, KORAMANGALA, 9, 10))
    assert [s.start for s in slots] == sorted(s.start for s in slots)
    assert slots[0].doctor_id == MEHTA
