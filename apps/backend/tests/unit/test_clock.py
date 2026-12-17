"""UTC instants and a branch's local time (P4-S08-T01, P4-S08-AC1; backend LLD 6.7)."""

from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest

from clinic.shared.clock import FixedClock, SystemClock, due_before, to_local, to_utc

KOLKATA = ZoneInfo("Asia/Kolkata")
DUBAI = ZoneInfo("Asia/Dubai")
BERLIN = ZoneInfo("Europe/Berlin")  # has daylight saving, which no branch zone of today has


def test_a_ten_oclock_appointment_in_kolkata_has_its_two_hour_reminder_due_at_half_past_two_utc() -> None:
    start = to_utc(date(2030, 1, 9), time(10, 0), KOLKATA)
    assert start == datetime(2030, 1, 9, 4, 30, tzinfo=UTC)
    due = due_before(start, timedelta(hours=2))
    assert (due, due.tzinfo) == (datetime(2030, 1, 9, 2, 30, tzinfo=UTC), UTC)
    assert to_local(due, KOLKATA).time() == time(8, 0)


def test_the_same_wall_clock_time_is_another_instant_in_another_branch() -> None:
    assert to_utc(date(2030, 1, 9), time(10, 0), DUBAI) == datetime(2030, 1, 9, 6, 0, tzinfo=UTC)
    # Half past midnight in Kolkata is still the day before in UTC.
    assert to_utc(date(2030, 1, 9), time(0, 30), KOLKATA) == datetime(2030, 1, 8, 19, 0, tzinfo=UTC)


def test_a_lead_time_is_elapsed_hours_across_a_daylight_saving_change() -> None:
    start = datetime(2030, 3, 31, 10, 0, tzinfo=BERLIN)  # the clocks went from 02:00 to 03:00 that night
    due = due_before(start, timedelta(hours=24))
    assert start.astimezone(UTC) - due == timedelta(hours=24)
    assert to_local(due, BERLIN).time() == time(9, 0)


def test_a_skipped_and_a_repeated_wall_clock_time_are_each_one_instant() -> None:
    assert to_utc(date(2030, 3, 31), time(2, 30), BERLIN) == datetime(2030, 3, 31, 1, 30, tzinfo=UTC)
    assert to_utc(date(2030, 10, 27), time(2, 30), BERLIN) == datetime(2030, 10, 27, 0, 30, tzinfo=UTC)


def test_a_datetime_without_a_zone_is_refused() -> None:
    naive = datetime(2030, 1, 9, 10, 0, tzinfo=UTC).replace(tzinfo=None)
    with pytest.raises(ValueError, match="time zone"):
        to_local(naive, KOLKATA)
    with pytest.raises(ValueError, match="time zone"):
        due_before(naive, timedelta(hours=2))


def test_clocks_tell_utc() -> None:
    assert SystemClock().now().tzinfo is UTC
    clock = FixedClock(datetime(2030, 1, 9, 10, 0, tzinfo=KOLKATA))
    assert (clock.now(), clock.now().tzinfo) == (datetime(2030, 1, 9, 4, 30, tzinfo=UTC), UTC)
    clock.advance(timedelta(minutes=1))
    assert clock.now() == datetime(2030, 1, 9, 4, 31, tzinfo=UTC)
