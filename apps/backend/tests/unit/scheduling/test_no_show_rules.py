"""rules-v1 no-show scoring (E14-S05-AC1): a 0-100 score, the tenant's bands and a reason for every point."""

from datetime import date
from decimal import Decimal

import pytest

from clinic.scheduling.domain.no_show_rules import (
    RULE_VERSION,
    Band,
    BookingFacts,
    Confirmation,
    ReasonCode,
    RiskBands,
    lead_days,
    score_booking,
)


def test_the_ac1_booking_is_high_with_its_reasons_in_english_and_hindi() -> None:
    """21 days' lead time, 2 no-shows in the last 12 months and no reminder confirmation."""
    risk = score_booking(BookingFacts(21, 2, Confirmation.NOT_CONFIRMED))

    assert (risk.score, risk.band, risk.rule_version) == (65, Band.HIGH, RULE_VERSION)
    assert [reason.text() for reason in risk.reasons] == [
        "2 missed visits in 12 months",
        "Booked 21 days ahead",
        "Reminder not confirmed",
    ]
    assert [reason.text("hi") for reason in risk.reasons] == [
        "12 महीनों में 2 बार अपॉइंटमेंट पर नहीं आए",
        "21 दिन पहले बुक किया गया",
        "रिमाइंडर की पुष्टि नहीं हुई",
    ]
    assert risk.reason_codes == ["prior_no_shows", "long_lead_time", "reminder_not_confirmed"]
    assert risk.stored_score == Decimal("0.6500")


def test_the_band_follows_the_tenant_s_thresholds() -> None:
    facts = BookingFacts(21, 2, Confirmation.NOT_CONFIRMED)
    assert score_booking(facts, RiskBands(Decimal("0.40"), Decimal("0.70"))).band is Band.MEDIUM
    assert score_booking(facts, RiskBands(Decimal("0.66"), Decimal("0.90"))).band is Band.LOW
    assert score_booking(facts, RiskBands(Decimal("0.30"), Decimal("0.65"))).band is Band.HIGH  # at the line


def test_a_booking_with_nothing_against_it_is_low_and_gives_no_reasons() -> None:
    for confirmation in (Confirmation.CONFIRMED, Confirmation.NOT_SENT):
        risk = score_booking(BookingFacts(2, 0, confirmation))
        assert (risk.score, risk.band, risk.reasons) == (0, Band.LOW, ())


@pytest.mark.parametrize(
    ("days", "points"),
    [(0, 0), (2, 0), (3, 5), (7, 5), (8, 10), (14, 10), (15, 15), (30, 15), (31, 20), (400, 20)],
)
def test_lead_time_points_rise_by_steps(days: int, points: int) -> None:
    assert score_booking(BookingFacts(days, 0, Confirmation.NOT_SENT)).score == points


@pytest.mark.parametrize(("missed", "points"), [(1, 20), (2, 35), (3, 45), (12, 45)])
def test_missed_visits_count_up_to_three(missed: int, points: int) -> None:
    risk = score_booking(BookingFacts(0, missed, Confirmation.CONFIRMED))
    assert risk.score == points
    assert [(reason.code, reason.count) for reason in risk.reasons] == [(ReasonCode.PRIOR_NO_SHOWS, missed)]


def test_one_missed_visit_reads_in_the_singular() -> None:
    [reason] = score_booking(BookingFacts(0, 1, Confirmation.NOT_SENT)).reasons
    assert reason.text() == "1 missed visit in 12 months"


def test_lead_days_are_calendar_days_and_never_negative() -> None:
    assert lead_days(date(2027, 1, 1), date(2027, 1, 22)) == 21
    assert lead_days(date(2027, 1, 22), date(2027, 1, 1)) == 0


@pytest.mark.parametrize(
    ("medium", "high"), [("0.60", "0.60"), ("0.70", "0.60"), ("0", "0.60"), ("0.30", "1.01")]
)
def test_bands_out_of_order_or_range_are_refused(medium: str, high: str) -> None:
    with pytest.raises(ValueError, match="risk bands"):
        RiskBands(Decimal(medium), Decimal(high))


def test_negative_facts_are_refused() -> None:
    with pytest.raises(ValueError, match="negative"):
        BookingFacts(-1, 0, Confirmation.NOT_SENT)
