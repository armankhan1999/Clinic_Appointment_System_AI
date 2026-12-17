"""Time (backend LLD 6.7, ADR-229; P4-S08-T01): instants are aware UTC datetimes, and a branch's local time
exists only where a person writes or reads it.

`ZoneInfo(name)` of the branch's IANA zone name turns one into the other, so nothing here depends on the
server's own zone.
"""

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Protocol
from zoneinfo import ZoneInfo


class Clock(Protocol):
    def now(self) -> datetime:
        """The current instant in UTC."""
        ...


class SystemClock:
    def now(self) -> datetime:
        return datetime.now(UTC)


@dataclass(slots=True)
class FixedClock:
    """A clock that stands still until a test moves it."""

    instant: datetime

    def now(self) -> datetime:
        return self.instant.astimezone(UTC)

    def advance(self, by: timedelta) -> None:
        self.instant += by


def to_utc(day: date, at: time, zone: ZoneInfo) -> datetime:
    """The instant at which the clocks of `zone` show `at` on `day`.

    Where daylight saving repeats an hour it is the first of the two. A time that the change skips becomes
    the instant as long after the change as the time is into the gap.
    """
    return datetime.combine(day, at.replace(tzinfo=None, fold=0), zone).astimezone(UTC)


def to_local(instant: datetime, zone: ZoneInfo) -> datetime:
    _require_aware(instant)
    return instant.astimezone(zone)


def due_before(start: datetime, lead: timedelta) -> datetime:
    """The instant `lead` before `start`, in UTC.

    Subtracted in UTC because Python subtracts from a local datetime on the wall clock: 24 hours before an
    appointment on the day after a daylight saving change would be 23 or 25.
    """
    _require_aware(start)
    return start.astimezone(UTC) - lead


def _require_aware(instant: datetime) -> None:
    if instant.utcoffset() is None:
        raise ValueError("expected a datetime with a time zone")
