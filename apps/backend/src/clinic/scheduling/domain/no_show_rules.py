"""Transparent no-show risk rules, version rules-v1 (E14-S05-AC1; classical rules, no LLM).

Three facts give points that add up to a 0-100 score: visits the patient missed in the last 12 months, how
many days ahead the visit was booked, and whether a reminder that was sent went unconfirmed. Every fact that
adds points becomes a reason, with its code and its words in English and Hindi, so the front desk sees why.
The band comes from the tenant's `noshow.risk_bands` thresholds (0-1, ascending; default High at 0.60).

The score informs a call to the patient and nothing else: booking, ranking and fees never read it
(E14-S05-AC3), and it never reaches a patient (AC2). Changed points are a new rule version, stored with
every score.
"""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import StrEnum
from typing import Final, Literal

RULE_VERSION: Final = "rules-v1"
MAX_SCORE: Final = 100

type Language = Literal["en", "hi"]


class Band(StrEnum):
    """The values of no_show_scores.band."""

    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class Confirmation(StrEnum):
    CONFIRMED = "confirmed"
    NOT_CONFIRMED = "not_confirmed"  # a reminder went out and the patient did not confirm
    NOT_SENT = "not_sent"  # no reminder yet, for example right after booking


class ReasonCode(StrEnum):
    PRIOR_NO_SHOWS = "prior_no_shows"
    LONG_LEAD_TIME = "long_lead_time"
    REMINDER_NOT_CONFIRMED = "reminder_not_confirmed"


# rules-v1 points (Proposed; to be revisited with the first model card, E14-S08).
NO_SHOW_POINTS: Final = (0, 20, 35, 45)  # by missed visits in 12 months: 0, 1, 2, 3 or more
LEAD_POINTS: Final = ((2, 0), (7, 5), (14, 10), (30, 15))  # (up to this many days ahead, points); then 20
LONGEST_LEAD_POINTS: Final = 20
NOT_CONFIRMED_POINTS: Final = 15

_TEXT: Final[dict[ReasonCode, dict[Language, tuple[str, str]]]] = {
    # (one, many): the count fills {n}.
    ReasonCode.PRIOR_NO_SHOWS: {
        "en": ("1 missed visit in 12 months", "{n} missed visits in 12 months"),
        "hi": ("12 महीनों में 1 बार अपॉइंटमेंट पर नहीं आए", "12 महीनों में {n} बार अपॉइंटमेंट पर नहीं आए"),
    },
    ReasonCode.LONG_LEAD_TIME: {
        "en": ("Booked 1 day ahead", "Booked {n} days ahead"),
        "hi": ("1 दिन पहले बुक किया गया", "{n} दिन पहले बुक किया गया"),
    },
    ReasonCode.REMINDER_NOT_CONFIRMED: {
        "en": ("Reminder not confirmed", "Reminder not confirmed"),
        "hi": ("रिमाइंडर की पुष्टि नहीं हुई", "रिमाइंडर की पुष्टि नहीं हुई"),
    },
}


@dataclass(frozen=True, slots=True)
class RiskBands:
    """The tenant's `noshow.risk_bands` (0-1): at or over `high` is High, at or over `medium` Medium."""

    medium: Decimal
    high: Decimal

    def __post_init__(self) -> None:
        if not Decimal(0) < self.medium < self.high <= Decimal(1):
            raise ValueError("risk bands need 0 < medium < high <= 1")

    def band(self, score: int) -> Band:
        share = Decimal(score) / MAX_SCORE
        if share >= self.high:
            return Band.HIGH
        return Band.MEDIUM if share >= self.medium else Band.LOW


DEFAULT_BANDS: Final = RiskBands(medium=Decimal("0.30"), high=Decimal("0.60"))  # High at 60 (E14-S05-AC1)


@dataclass(frozen=True, slots=True)
class BookingFacts:
    """The only facts the rules read: no clinical data, no fee, nothing a patient said."""

    lead_days: int
    no_shows_12_months: int
    confirmation: Confirmation

    def __post_init__(self) -> None:
        if self.lead_days < 0 or self.no_shows_12_months < 0:
            raise ValueError("lead days and missed visits cannot be negative")


@dataclass(frozen=True, slots=True)
class Reason:
    code: ReasonCode
    points: int
    count: int | None = None  # the number the words name, when they name one

    def text(self, language: Language = "en") -> str:
        one, many = _TEXT[self.code][language]
        return one if self.count == 1 else many.format(n=self.count)


@dataclass(frozen=True, slots=True)
class RiskScore:
    score: int  # 0-100
    band: Band
    reasons: tuple[Reason, ...]  # the most points first
    rule_version: str = RULE_VERSION

    @property
    def stored_score(self) -> Decimal:
        """no_show_scores.score, which holds 0-1."""
        return (Decimal(self.score) / MAX_SCORE).quantize(Decimal("0.0001"))

    @property
    def reason_codes(self) -> list[str]:
        """no_show_scores.reason_codes: codes only, never words."""
        return [reason.code.value for reason in self.reasons]


def lead_days(booked_on: date, visit_on: date) -> int:
    """Calendar days from booking to visit, both dates in the hospital's time zone; never negative."""
    return max(0, (visit_on - booked_on).days)


def _lead_points(days: int) -> int:
    for up_to, points in LEAD_POINTS:
        if days <= up_to:
            return points
    return LONGEST_LEAD_POINTS


def score_booking(facts: BookingFacts, bands: RiskBands = DEFAULT_BANDS) -> RiskScore:
    reasons = [
        Reason(
            ReasonCode.PRIOR_NO_SHOWS,
            NO_SHOW_POINTS[min(facts.no_shows_12_months, 3)],
            facts.no_shows_12_months,
        ),
        Reason(ReasonCode.LONG_LEAD_TIME, _lead_points(facts.lead_days), facts.lead_days),
        Reason(
            ReasonCode.REMINDER_NOT_CONFIRMED,
            NOT_CONFIRMED_POINTS if facts.confirmation is Confirmation.NOT_CONFIRMED else 0,
        ),
    ]
    counted = sorted((reason for reason in reasons if reason.points > 0), key=lambda reason: -reason.points)
    total = min(MAX_SCORE, sum(reason.points for reason in counted))
    return RiskScore(total, bands.band(total), tuple(counted))
