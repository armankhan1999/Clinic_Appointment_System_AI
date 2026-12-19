"""E01-S04: one doctor's sessions never overlap across branches, and a branch change keeps a travel buffer."""

import uuid
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from clinic.org.domain.roster import Booking, Session, check_roster, uncovered

IST = ZoneInfo("Asia/Kolkata")
WHITEFIELD, KORAMANGALA = uuid.UUID(int=11), uuid.UUID(int=12)
ORTHO = uuid.UUID(int=21)
MONDAY = date(2031, 3, 17)


def monday(branch: uuid.UUID, start: tuple[int, int], end: tuple[int, int], **dates: date) -> Session:
    return Session(branch, ORTHO, 0, time(*start), time(*end), 15, **dates)


def test_ac1_a_session_overlapping_another_branchs_session_is_refused_naming_it() -> None:
    whitefield = monday(WHITEFIELD, (9, 0), (13, 0))
    koramangala = monday(KORAMANGALA, (12, 0), (16, 0))
    problem = check_roster([koramangala], [whitefield], 30)
    assert problem is not None
    assert (problem.kind, problem.other) == ("roster_overlap", whitefield)


def test_ac2_fifteen_minutes_between_branches_is_too_short_and_the_same_branch_needs_no_buffer() -> None:
    whitefield = monday(WHITEFIELD, (9, 0), (13, 0))
    too_soon = check_roster([monday(KORAMANGALA, (13, 15), (16, 0))], [whitefield], 30)
    assert too_soon is not None
    assert too_soon.kind == "travel_buffer_too_short"
    assert check_roster([monday(KORAMANGALA, (13, 30), (16, 0))], [whitefield], 30) is None
    assert check_roster([whitefield, monday(WHITEFIELD, (13, 0), (16, 0))], [], 30) is None


def test_sessions_on_other_days_or_in_other_date_ranges_never_clash() -> None:
    whitefield = monday(WHITEFIELD, (9, 0), (13, 0), valid_to=date(2031, 3, 31))
    later = monday(KORAMANGALA, (9, 0), (13, 0), valid_from=date(2031, 4, 1))
    tuesday = Session(KORAMANGALA, ORTHO, 1, time(9), time(13), 15)
    assert check_roster([later, tuesday], [whitefield], 30) is None
    touching = monday(KORAMANGALA, (9, 0), (13, 0), valid_from=date(2031, 3, 31))
    assert check_roster([touching], [whitefield], 30) is not None


def test_a_payload_that_overlaps_itself_is_refused() -> None:
    problem = check_roster(
        [monday(WHITEFIELD, (9, 0), (11, 0)), monday(WHITEFIELD, (10, 0), (12, 0))], [], 30
    )
    assert problem is not None
    assert problem.kind == "roster_overlap"


def test_a_session_checks_its_own_fields() -> None:
    assert monday(WHITEFIELD, (9, 0), (9, 0)).problems() == ["end_before_start"]
    assert Session(WHITEFIELD, None, 7, time(9), time(9, 10), 15).problems() == [
        "weekday_out_of_range",
        "shorter_than_one_slot",
    ]
    assert Session(WHITEFIELD, None, 0, time(9), time(10), 1).problems() == ["slot_minutes_out_of_range"]


def test_ac4_bookings_outside_the_new_hours_are_listed_soonest_first() -> None:
    def booking(hour: int, branch: uuid.UUID = WHITEFIELD) -> Booking:
        start = datetime.combine(MONDAY, time(hour), tzinfo=IST).astimezone(UTC)
        return Booking(
            uuid.UUID(int=hour + (100 if branch == KORAMANGALA else 0)),
            branch,
            start,
            start + timedelta(minutes=15),
        )

    kept = [monday(WHITEFIELD, (9, 0), (11, 0))]
    left = uncovered([booking(12), booking(9), booking(11), booking(10, KORAMANGALA)], kept, IST)
    assert [b.start.astimezone(IST).hour for b in left] == [10, 11, 12]
    assert left[0].branch_id == KORAMANGALA
