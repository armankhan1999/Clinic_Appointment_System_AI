"""A hospital's payment rules and the refund arithmetic (E19-S09, E19-S07; backend LLD 10.9, 11.5).

Pure: no I/O. The rules live in `clinic_settings.settings_doc` under `payments` (refund tiers, fallback mode,
counter QR expiry, the default hold) and on `branch_departments` (pay-to-confirm and its hold), so a booking
reads them when it holds a slot.

Money is integer paise and only ever rounds down, so a refund computed by a rule never pays out more than the
rule says. The model never computes or changes an amount (ADR-218).
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final, Literal

from clinic.shared.errors import FieldProblem

type FallbackMode = Literal["pay_at_counter", "pause"]

# A payment link cannot expire sooner than 15 minutes after it is made (backend LLD 10.9, E19-S09-AC1).
HOLD_MINUTES: Final = (15, 30)
DEFAULT_HOLD_MINUTES: Final = 15
# Proposed: long enough to open a UPI app, short enough that an abandoned QR closes within the visit.
COUNTER_QR_MINUTES: Final = (5, 60)
DEFAULT_COUNTER_QR_MINUTES: Final = 15
MAX_TIERS: Final = 6
MAX_TIER_HOURS: Final = 720  # 30 days before the slot
FALLBACK_MODES: Final = ("pay_at_counter", "pause")
DEFAULT_FALLBACK: Final[FallbackMode] = "pay_at_counter"
SECTION: Final = "payments"


@dataclass(frozen=True, slots=True)
class RefundTier:
    """`percent` of the paid amount when the visit is cancelled at least `min_hours_before` its start."""

    min_hours_before: int
    percent: int


@dataclass(frozen=True, slots=True)
class TenantPaymentRules:
    hold_minutes: int
    refund_tiers: tuple[RefundTier, ...]
    fallback: FallbackMode
    counter_qr_minutes: int


DEFAULT_RULES: Final = TenantPaymentRules(
    hold_minutes=DEFAULT_HOLD_MINUTES,
    refund_tiers=(),
    fallback=DEFAULT_FALLBACK,
    counter_qr_minutes=DEFAULT_COUNTER_QR_MINUTES,
)


def rules_of(settings_doc: Mapping[str, Any]) -> TenantPaymentRules:
    """The stored rules; a key missing or unreadable takes its default, so a damaged document pays no more."""
    section = settings_doc.get(SECTION)
    if not isinstance(section, Mapping):
        return DEFAULT_RULES
    hold = _whole(section.get("hold_minutes"), *HOLD_MINUTES)
    qr = _whole(section.get("counter_qr_expiry_minutes"), *COUNTER_QR_MINUTES)
    fallback = section.get("fallback_mode")
    tiers: list[RefundTier] = []
    stored = section.get("refund_tiers")
    if isinstance(stored, list):
        for each in stored:
            if not isinstance(each, Mapping):
                continue
            hours = _whole(each.get("min_hours_before"), 0, MAX_TIER_HOURS)
            percent = _whole(each.get("percent"), 0, 100)
            if hours is not None and percent is not None:
                tiers.append(RefundTier(hours, percent))
    return TenantPaymentRules(
        hold_minutes=DEFAULT_HOLD_MINUTES if hold is None else hold,
        refund_tiers=tuple(sorted(tiers, key=lambda tier: -tier.min_hours_before)),
        fallback="pause" if fallback == "pause" else DEFAULT_FALLBACK,
        counter_qr_minutes=DEFAULT_COUNTER_QR_MINUTES if qr is None else qr,
    )


def section_of(rules: TenantPaymentRules) -> dict[str, object]:
    return {
        "hold_minutes": rules.hold_minutes,
        "refund_tiers": [
            {"min_hours_before": tier.min_hours_before, "percent": tier.percent}
            for tier in rules.refund_tiers
        ],
        "fallback_mode": rules.fallback,
        "counter_qr_expiry_minutes": rules.counter_qr_minutes,
    }


def rule_problems(
    hold_minutes: int, tiers: Sequence[RefundTier], counter_qr_minutes: int, fallback: str
) -> list[FieldProblem]:
    problems: list[FieldProblem] = []
    if not HOLD_MINUTES[0] <= hold_minutes <= HOLD_MINUTES[1]:
        problems.append(_hold_problem("/hold_minutes"))
    if not COUNTER_QR_MINUTES[0] <= counter_qr_minutes <= COUNTER_QR_MINUTES[1]:
        problems.append(
            FieldProblem(
                "/counter_qr_expiry_minutes",
                "counter_qr_expiry_out_of_range",
                f"Pick {COUNTER_QR_MINUTES[0]} to {COUNTER_QR_MINUTES[1]} minutes.",
            )
        )
    if fallback not in FALLBACK_MODES:
        problems.append(FieldProblem("/fallback_mode", "unknown_fallback", "Pick Pay at counter or Pause."))
    if len(tiers) > MAX_TIERS:
        problems.append(FieldProblem("/refund_tiers", "too_many_tiers", f"Use at most {MAX_TIERS} tiers."))
    seen: set[int] = set()
    for index, tier in enumerate(tiers):
        if not 0 <= tier.percent <= 100:
            problems.append(
                FieldProblem(
                    f"/refund_tiers/{index}/percent",
                    "percent_out_of_range",
                    "Pick a percentage from 0 to 100.",
                )
            )
        if not 0 <= tier.min_hours_before <= MAX_TIER_HOURS:
            problems.append(
                FieldProblem(
                    f"/refund_tiers/{index}/min_hours_before",
                    "hours_out_of_range",
                    f"Pick 0 to {MAX_TIER_HOURS} hours.",
                )
            )
        if tier.min_hours_before in seen:
            problems.append(
                FieldProblem(
                    f"/refund_tiers/{index}/min_hours_before",
                    "duplicate_tier",
                    "Two tiers start at the same number of hours.",
                )
            )
        seen.add(tier.min_hours_before)
    return problems


def hold_problem(pointer: str, minutes: int | None) -> FieldProblem | None:
    """A department's own hold: empty uses the hospital's, otherwise 15 to 30 minutes."""
    if minutes is None or HOLD_MINUTES[0] <= minutes <= HOLD_MINUTES[1]:
        return None
    return _hold_problem(pointer)


def _hold_problem(pointer: str) -> FieldProblem:
    return FieldProblem(
        pointer,
        "hold_window_out_of_range",
        f"Pick {HOLD_MINUTES[0]} to {HOLD_MINUTES[1]} minutes: a payment link lasts at least 15 minutes.",
    )


@dataclass(frozen=True, slots=True)
class RefundQuote:
    """What the tenant's tiers allow for one payment. `hours_before` is None when no visit time applies (a
    counter payment), so no tier can apply; `tier` is the tier used, None when none applies."""

    allowed_paise: int
    percent: int
    hours_before: float | None
    tier: RefundTier | None


def refund_quote(
    tiers: Sequence[RefundTier], captured_paise: int, slot_start: datetime | None, reference: datetime
) -> RefundQuote:
    """The refund the rule allows: the tier with the most hours that the time from `reference` (when the visit
    was cancelled, or now) to the slot's start reaches. Under every tier, or without a slot, it allows 0."""
    if slot_start is None:
        return RefundQuote(0, 0, None, None)
    hours = (slot_start - reference).total_seconds() / 3600
    for tier in sorted(tiers, key=lambda each: -each.min_hours_before):
        if hours >= tier.min_hours_before:
            return RefundQuote(captured_paise * tier.percent // 100, tier.percent, hours, tier)
    return RefundQuote(0, 0, hours, None)


def needs_approval(requested_paise: int, quote: RefundQuote) -> bool:
    """A request above what the rule allows waits for a finance manager (E19-S07-AC2)."""
    return requested_paise > quote.allowed_paise


def _whole(value: object, low: int, high: int) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool) and low <= value <= high:
        return value
    return None
