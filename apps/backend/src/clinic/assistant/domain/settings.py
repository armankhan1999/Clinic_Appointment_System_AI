"""The assistant settings of one hospital (E10-S12, E10-S06; data LLD 3.4).

Pure rules, no I/O. The section lives in `clinic_settings.settings_doc["assistant"]`. A key the section lacks
has its default, so a new hospital gets English and Hindi, handoff hours 09:00-18:00 IST Monday to Saturday,
and the assistant off until it has an emergency number (E10-S12-AC1). The emergency number and phrases keep
their Phase 1 columns, which the Phase 1 chat reads too.
"""

import re
import unicodedata
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, time
from types import MappingProxyType
from typing import Any, Final, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict

from clinic.agent.guardrails import is_emergency, normalise
from clinic.shared.errors import FieldProblem, ValidationProblem

SECTION: Final = "assistant"

type Weekday = Literal["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
WEEKDAYS: Final[tuple[Weekday, ...]] = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")

type Language = Literal["en", "hi", "mr", "ta", "te", "bn", "kn", "gu"]
ENGLISH: Final = "en"
# English and Hindi are in every plan; the others are regional languages, plan feature F10.regional, each
# offered once its evaluation has passed (E10-S06). First wave as the E10-S06 notes propose (Proposed).
BASE_LANGUAGES: Final[tuple[Language, ...]] = ("en", "hi")
REGIONAL_LANGUAGES: Final[tuple[Language, ...]] = ("mr", "ta", "te", "bn", "kn", "gu")
LANGUAGES: Final[tuple[Language, ...]] = BASE_LANGUAGES + REGIONAL_LANGUAGES
# The regional languages whose evaluation subset passed (E10-S06-AC2), each with the run that certified it.
# The backend LLD's languages gate: at least 40 scenarios in the language, passing within 5 points of the
# English subset. None has passed yet.
CERTIFIED_LANGUAGES: Final[Mapping[Language, str]] = MappingProxyType({})

MAX_PHRASES: Final = 100
# What a person may type around the digits of a phone number; the stored number keeps the digits and a
# leading +.
_NUMBER_SEPARATORS: Final = re.compile(r"[\s().-]")
_DIALLABLE: Final = re.compile(r"\+?[0-9]{3,15}")


@dataclass(frozen=True, slots=True)
class HandoffHours:
    """When staff take over a chat, on the hospital's clock: from `start` up to, not including, `end`."""

    time_zone: str
    days: tuple[Weekday, ...]
    start: time
    end: time

    def is_open(self, at: datetime) -> bool:
        if at.utcoffset() is None:
            raise ValueError("handoff hours need an aware datetime")
        local = at.astimezone(ZoneInfo(self.time_zone))
        return WEEKDAYS[local.weekday()] in self.days and self.start <= local.time() < self.end


@dataclass(frozen=True, slots=True)
class AssistantSettings:
    enabled: bool
    languages: tuple[Language, ...]
    handoff_hours: HandoffHours


DEFAULT_SETTINGS: Final = AssistantSettings(
    enabled=False,
    languages=BASE_LANGUAGES,
    handoff_hours=HandoffHours("Asia/Kolkata", WEEKDAYS[:6], time(9), time(18)),
)


class _StoredHours(BaseModel):
    # Keys another release adds are ignored here and kept by the writer (`section_doc` merges).
    model_config = ConfigDict(extra="ignore", frozen=True)

    time_zone: str = DEFAULT_SETTINGS.handoff_hours.time_zone
    days: tuple[Weekday, ...] = DEFAULT_SETTINGS.handoff_hours.days
    start: time = DEFAULT_SETTINGS.handoff_hours.start
    end: time = DEFAULT_SETTINGS.handoff_hours.end


class _Stored(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)

    enabled: bool = DEFAULT_SETTINGS.enabled
    languages: tuple[Language, ...] = DEFAULT_SETTINGS.languages
    handoff_hours: _StoredHours = _StoredHours()


def section_of(settings_doc: Mapping[str, Any]) -> AssistantSettings:
    """The hospital's assistant settings from its settings document, with defaults for what it lacks."""
    raw = settings_doc.get(SECTION)
    stored = _Stored.model_validate(raw if isinstance(raw, Mapping) else {})
    hours = stored.handoff_hours
    return AssistantSettings(
        stored.enabled, stored.languages, HandoffHours(hours.time_zone, hours.days, hours.start, hours.end)
    )


def section_doc(settings: AssistantSettings, stored: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """The JSON section to store; keys of `stored` this module does not know are kept."""
    hours = settings.handoff_hours
    return {
        **(stored or {}),
        "enabled": settings.enabled,
        "languages": list(settings.languages),
        "handoff_hours": {
            "time_zone": hours.time_zone,
            "days": list(hours.days),
            "start": hours.start.isoformat(timespec="minutes"),
            "end": hours.end.isoformat(timespec="minutes"),
        },
    }


def _invalid(detail: str, pointer: str, code: str, message: str) -> ValidationProblem:
    return ValidationProblem(detail, [FieldProblem(pointer, code, message)])


def checked_phrases(values: Iterable[str]) -> tuple[str, ...]:
    """The phrases as stored: NFC, single spaces, each once as the emergency check compares them.

    Never empty (E10-S12-AC2, CTL-47): with no phrase, no message would be recognised as an emergency.
    """
    kept: dict[str, str] = {}
    for value in values:
        phrase = " ".join(unicodedata.normalize("NFC", value).split())
        key = normalise(phrase)
        if key and key not in kept:
            kept[key] = phrase
    if not kept:
        raise _invalid(
            "Keep at least one emergency phrase.",
            "/emergency_phrases",
            "required",
            "Add a phrase made of words; the list cannot be empty.",
        )
    if len(kept) > MAX_PHRASES:
        raise _invalid(
            f"Keep at most {MAX_PHRASES} emergency phrases.",
            "/emergency_phrases",
            "too_many",
            f"At most {MAX_PHRASES} phrases.",
        )
    return tuple(kept.values())


def matches_emergency(text: str, phrases: Iterable[str]) -> bool:
    """A configured phrase appears as whole words in the message, in whatever script it was written.

    Phase 1's matcher, with both sides in NFC first, so a phrase typed on one keyboard matches a message typed
    on another that composes the same letters differently.
    """
    return is_emergency(
        unicodedata.normalize("NFC", text), (unicodedata.normalize("NFC", phrase) for phrase in phrases)
    )


def _diallable(value: str) -> str | None:
    digits = _NUMBER_SEPARATORS.sub("", value)
    return digits if _DIALLABLE.fullmatch(digits) else None


def checked_emergency_number(value: str) -> str:
    number = _diallable(value)
    if number is None:
        raise _invalid(
            "Enter a number that can be dialled, for example 112 or +91 80 4567 8900.",
            "/emergency_number",
            "invalid",
            "Use 3 to 15 digits, with an optional + in front.",
        )
    return number


def require_number_to_enable(enabled: bool, number: str) -> None:
    """E10-S12-AC1: the assistant answers no patient until it can tell one in an emergency whom to call."""
    if enabled and _diallable(number) is None:
        raise _invalid(
            "Set the hospital's emergency number before you turn the assistant on.",
            "/enabled",
            "emergency_number_required",
            "The assistant needs an emergency number first.",
        )


def checked_languages(values: Sequence[str]) -> tuple[Language, ...]:
    """Each offered language once, English always: it stands in for any text not yet approved in another."""
    unsupported = [
        FieldProblem(f"/languages/{index}", "unsupported", "This language is not offered.")
        for index, value in enumerate(values)
        if value not in LANGUAGES
    ]
    if unsupported:
        raise ValidationProblem("Choose languages from the offered list.", unsupported)
    if len(set(values)) != len(values):
        raise _invalid("Name each language once.", "/languages", "duplicate", "A language is listed twice.")
    if ENGLISH not in values:
        raise _invalid(
            "Keep English on: it is used while a translation waits for approval.",
            "/languages",
            "english_required",
            "English must stay on.",
        )
    return tuple(language for language in LANGUAGES for value in values if value == language)


def uncertified(languages: Iterable[Language]) -> tuple[Language, ...]:
    return tuple(language for language in languages if language not in CERTIFIED_LANGUAGES)


def added_regional(current: Iterable[str], new: Iterable[str]) -> tuple[Language, ...]:
    """The regional languages `new` turns on: only these need the plan feature and a passed evaluation, so a
    hospital whose plan changed can still edit its other settings."""
    turned_on = set(new) - set(current)
    return tuple(language for language in REGIONAL_LANGUAGES if language in turned_on)


def checked_handoff_hours(time_zone: str, days: Sequence[str], start: time, end: time) -> HandoffHours:
    try:
        ZoneInfo(time_zone)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise _invalid(
            "Choose a time zone such as Asia/Kolkata.",
            "/handoff_hours/time_zone",
            "invalid",
            "Unknown time zone.",
        ) from exc
    if not days or len(set(days)) != len(days) or not set(days) <= set(WEEKDAYS):
        raise _invalid(
            "Choose each working day once.",
            "/handoff_hours/days",
            "invalid",
            "At least one day, each once.",
        )
    if end <= start:
        raise _invalid(
            "Handoff hours must end after they start.",
            "/handoff_hours/end",
            "before_start",
            "The end must be later than the start on the same day.",
        )
    return HandoffHours(time_zone, tuple(day for day in WEEKDAYS if day in days), start, end)
