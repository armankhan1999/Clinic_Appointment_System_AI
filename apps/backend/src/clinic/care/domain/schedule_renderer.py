"""The patient's medicine schedule, rendered from structured fields and approved phrases (E15-S04-T01, D-98).

Deterministic: the same lines and phrases always give the same text, and no model is involved. Each line is
rendered whole in one language: the patient's, when every phrase the line needs is approved in it, else
English, and the gap is logged as `rx_phrase_missing` (E15-S04-AC5). A machine draft is never a phrase here:
the caller passes approved rows only. Drug names are shown as the doctor wrote them, never translated.

A line that cannot be rendered even in English (a frequency or instruction code without an English phrase)
raises UnrenderableLineError, so a schedule is never sent with a line left out; the pad accepts only the known
codes.
"""

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Final, Literal

import structlog

from clinic.care.domain.medicine_phrases import (
    ENGLISH,
    LINE,
    PRODUCT_PHRASES,
    SEPARATOR,
    dose_key,
    duration_key,
    frequency_key,
    instruction_key,
    phrase_problem,
)

log = structlog.get_logger(__name__)

# locale -> key -> phrase a person approved for this hospital.
type HospitalPhrases = Mapping[str, Mapping[str, str]]
type MissingReason = Literal["missing", "refused", "dose_not_structured"]

_FRACTIONS: Final = {"½": Decimal("0.5"), "¼": Decimal("0.25"), "¾": Decimal("0.75")}
_UNIT_WORDS: Final = {
    "tablet": "tablet", "tablets": "tablet", "tab": "tablet", "tabs": "tablet",
    "capsule": "capsule", "capsules": "capsule", "cap": "capsule", "caps": "capsule",
    "ml": "ml", "drop": "drop", "drops": "drop", "puff": "puff", "puffs": "puff",
    "sachet": "sachet", "sachets": "sachet", "unit": "unit", "units": "unit",
}  # fmt: skip
_DOSE: Final = re.compile(r"\s*(?P<amount>\d+(?:\.\d+)?(?:/\d+)?|\d*[½¼¾])\s*(?P<unit>[A-Za-z]+)\s*")


class UnrenderableLineError(ValueError):
    """A line needs a phrase that has no English wording either."""

    def __init__(self, key: str) -> None:
        super().__init__(f"no English phrase for {key}")
        self.key = key


@dataclass(frozen=True, slots=True)
class ScheduleInput:
    generic_name: str
    strength: str | None
    dose: str
    frequency_code: str
    instruction_code: str | None
    duration_days: int | None


@dataclass(frozen=True, slots=True)
class ScheduleLine:
    medicine: str
    how_to_take: str
    locale: str  # the language how_to_take is in
    fell_back: bool  # English stood in for the patient's language


@dataclass(frozen=True, slots=True)
class _Dose:
    amount: str
    unit: str
    one: bool


def parse_dose(dose: str) -> _Dose | None:
    """`1 tablet`, `½ tab`, `5 ml`, `0.5 tablet` or `1/2 tablet`; None for anything else."""
    match = _DOSE.fullmatch(dose)
    if match is None:
        return None
    unit = _UNIT_WORDS.get(match["unit"].lower())
    value = _amount(match["amount"])
    if unit is None or value is None or value <= 0:
        return None
    return _Dose(match["amount"], unit, value <= 1)


def _amount(text: str) -> Decimal | None:
    try:
        if text[-1] in _FRACTIONS:
            return (Decimal(text[:-1]) if text[:-1] else Decimal(0)) + _FRACTIONS[text[-1]]
        if "/" in text:
            top, bottom = text.split("/")
            return Decimal(top) / Decimal(bottom) if int(bottom) else None
        return Decimal(text)
    except InvalidOperation:
        return None


class _Phrases:
    """Approved wording of each key in one locale: the hospital's, else the product's."""

    def __init__(self, hospital: HospitalPhrases, locale: str) -> None:
        self._hospital = hospital.get(locale, {})
        self._product = PRODUCT_PHRASES.get(locale, {})

    def get(self, key: str) -> tuple[str | None, MissingReason]:
        own = self._hospital.get(key)
        if own is not None and phrase_problem(key, own) is None:
            return own, "missing"
        product = self._product.get(key)
        if product is not None:
            return product, "missing"
        return None, "missing" if own is None else "refused"


def _render(
    item: ScheduleInput, phrases: _Phrases, *, raw_dose: bool
) -> tuple[str, None] | tuple[None, tuple[str, MissingReason]]:
    """The line in the phrases' locale, or the first key without a usable wording. With `raw_dose` a dose the
    phrases cannot express is shown as the doctor wrote it (English only)."""
    dose = parse_dose(item.dose)
    if dose is None and not raw_dose:
        return None, ("dose", "dose_not_structured")
    keys = [LINE, SEPARATOR, frequency_key(item.frequency_code)]
    if dose is not None:
        keys.append(dose_key(dose.unit, one=dose.one))
    if item.instruction_code is not None:
        keys.append(instruction_key(item.instruction_code))
    if item.duration_days is not None:
        keys.append(duration_key(one=item.duration_days == 1))
    found: dict[str, str] = {}
    for key in keys:
        text, reason = phrases.get(key)
        if text is None:
            return None, (key, reason)
        found[key] = text
    dose_text = item.dose.strip() if dose is None else found[keys[3]].replace("{n}", dose.amount)
    parts = [found[LINE].replace("{dose}", dose_text).replace("{frequency}", found[keys[2]])]
    if item.instruction_code is not None:
        parts.append(found[instruction_key(item.instruction_code)])
    if item.duration_days is not None:
        parts.append(found[duration_key(one=item.duration_days == 1)].replace("{n}", str(item.duration_days)))
    return found[SEPARATOR].join(parts), None


def medicine_label(item: ScheduleInput) -> str:
    return f"{item.generic_name} {item.strength}" if item.strength else item.generic_name


def render_schedule(
    items: Sequence[ScheduleInput], locale: str, hospital: HospitalPhrases
) -> tuple[ScheduleLine, ...]:
    """One line per medicine, each wholly in `locale` or wholly in English."""
    wanted, english = _Phrases(hospital, locale), _Phrases(hospital, ENGLISH)
    lines: list[ScheduleLine] = []
    for item in items:
        label = medicine_label(item)
        if locale != ENGLISH:
            text, gap = _render(item, wanted, raw_dose=False)
            if text is not None:
                lines.append(ScheduleLine(label, text, locale, fell_back=False))
                continue
            if gap is not None:
                # Keys and codes only: no patient, drug or prescription detail in the log.
                log.warning("rx_phrase_missing", locale=locale, phrase_key=gap[0], reason=gap[1])
        text, gap = _render(item, english, raw_dose=True)
        if text is None:
            raise UnrenderableLineError(gap[0] if gap is not None else "")
        lines.append(ScheduleLine(label, text, ENGLISH, fell_back=locale != ENGLISH))
    return tuple(lines)
