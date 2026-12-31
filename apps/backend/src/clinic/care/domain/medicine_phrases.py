"""The approved phrases a patient's medicine schedule is built from (E15-S04-T01, E15-S04-AC1, AC5; D-98).

A schedule line is never written by a model. It is assembled from the prescription line's structured fields
and phrases a person approved, per locale, in `translation_strings` kind `medicine_phrase` under these keys:

- `rx.frequency.<code>`: when to take it, for the codes in FREQUENCY_CODES (`1-0-1` is morning and night).
- `rx.instruction.<code>`: the line's `instruction_phrase_code`, such as `after_food`.
- `rx.dose.<unit>.one` and `rx.dose.<unit>.other`: the dose, with `{n}` for the amount (one for 1 or less).
- `rx.duration.one` and `rx.duration.other`: the course, with `{n}` for the days.
- `rx.line`: the word order of the dose and frequency, with `{dose}` and `{frequency}`.
- `rx.separator`: what joins that core, the instruction and the duration.

The product ships approved English and Hindi (PRODUCT_PHRASES); a hospital words any key its own way, or adds
a language such as Tamil, by approving its own rows. No phrase may carry a Latin dosing abbreviation such as
BD or TDS (E15-S04-AC1).
"""

import re
from collections.abc import Mapping
from typing import Final

from clinic.platform.domain.texts import has_hidden_characters, placeholders

KIND: Final = "medicine_phrase"
ENGLISH: Final = "en"
LINE: Final = "rx.line"
SEPARATOR: Final = "rx.separator"
MAX_PHRASE_CHARS: Final = 200

# Slots are morning-afternoon-night (four slots add evening before night); 1 takes the dose at that time. The
# amount is the dose's, so a slot is 0 or 1. The others are named patterns.
FREQUENCY_CODES: Final = (
    "1-0-0", "0-1-0", "0-0-1", "1-1-0", "1-0-1", "0-1-1", "1-1-1", "1-1-1-1",
    "sos", "stat", "alternate_day", "weekly",
)  # fmt: skip
INSTRUCTION_CODES: Final = ("after_food", "before_food", "with_food", "empty_stomach", "at_bedtime")
DOSE_UNITS: Final = ("tablet", "capsule", "ml", "drop", "puff", "sachet", "unit")


def frequency_key(code: str) -> str:
    return f"rx.frequency.{code}"


def instruction_key(code: str) -> str:
    return f"rx.instruction.{code}"


def dose_key(unit: str, *, one: bool) -> str:
    return f"rx.dose.{unit}.{'one' if one else 'other'}"


def duration_key(*, one: bool) -> str:
    return f"rx.duration.{'one' if one else 'other'}"


def _english() -> dict[str, str]:
    frequencies = {
        "1-0-0": "in the morning",
        "0-1-0": "in the afternoon",
        "0-0-1": "at night",
        "1-1-0": "morning and afternoon",
        "1-0-1": "morning and night",
        "0-1-1": "afternoon and night",
        "1-1-1": "morning, afternoon and night",
        "1-1-1-1": "morning, afternoon, evening and night",
        "sos": "only when needed",
        "stat": "once, straight away",
        "alternate_day": "every other day",
        "weekly": "once a week",
    }
    instructions = {
        "after_food": "after food",
        "before_food": "before food",
        "with_food": "with food",
        "empty_stomach": "on an empty stomach",
        "at_bedtime": "at bedtime",
    }
    doses = {
        "tablet": ("{n} tablet", "{n} tablets"),
        "capsule": ("{n} capsule", "{n} capsules"),
        "ml": ("{n} ml", "{n} ml"),
        "drop": ("{n} drop", "{n} drops"),
        "puff": ("{n} puff", "{n} puffs"),
        "sachet": ("{n} sachet", "{n} sachets"),
        "unit": ("{n} unit", "{n} units"),
    }
    return _phrases(frequencies, instructions, doses, ("{n} day", "{n} days"), "{dose} {frequency}", ", ")


def _hindi() -> dict[str, str]:
    frequencies = {
        "1-0-0": "सुबह",
        "0-1-0": "दोपहर",
        "0-0-1": "रात",
        "1-1-0": "सुबह और दोपहर",
        "1-0-1": "सुबह और रात",
        "0-1-1": "दोपहर और रात",
        "1-1-1": "सुबह, दोपहर और रात",
        "1-1-1-1": "सुबह, दोपहर, शाम और रात",
        "sos": "सिर्फ़ ज़रूरत होने पर",
        "stat": "एक बार, तुरंत",
        "alternate_day": "एक दिन छोड़कर",
        "weekly": "हफ़्ते में एक बार",
    }
    instructions = {
        "after_food": "खाने के बाद",
        "before_food": "खाने से पहले",
        "with_food": "खाने के साथ",
        "empty_stomach": "खाली पेट",
        "at_bedtime": "सोने से पहले",
    }
    doses = {
        "tablet": ("{n} गोली", "{n} गोली"),
        "capsule": ("{n} कैप्सूल", "{n} कैप्सूल"),
        "ml": ("{n} मिलीलीटर", "{n} मिलीलीटर"),
        "drop": ("{n} बूंद", "{n} बूंद"),
        "puff": ("{n} पफ़", "{n} पफ़"),
        "sachet": ("{n} पाउच", "{n} पाउच"),
        "unit": ("{n} यूनिट", "{n} यूनिट"),
    }
    return _phrases(frequencies, instructions, doses, ("{n} दिन", "{n} दिन"), "{dose} {frequency}", ", ")


def _phrases(
    frequencies: Mapping[str, str],
    instructions: Mapping[str, str],
    doses: Mapping[str, tuple[str, str]],
    duration: tuple[str, str],
    line: str,
    separator: str,
) -> dict[str, str]:
    phrases = {frequency_key(code): text for code, text in frequencies.items()}
    phrases |= {instruction_key(code): text for code, text in instructions.items()}
    for unit, (one, other) in doses.items():
        phrases[dose_key(unit, one=True)] = one
        phrases[dose_key(unit, one=False)] = other
    phrases[duration_key(one=True)], phrases[duration_key(one=False)] = duration
    phrases[LINE] = line
    phrases[SEPARATOR] = separator
    return phrases


# locale -> key -> phrase; English holds every key.
PRODUCT_PHRASES: Final[Mapping[str, Mapping[str, str]]] = {ENGLISH: _english(), "hi": _hindi()}
KEYS: Final = frozenset(PRODUCT_PHRASES[ENGLISH])

# Latin dosing shorthand a patient cannot read (E15-S04-AC1), as whole words in any case.
_ABBREVIATION = re.compile(
    r"(?<![A-Za-z])(?:od|bd|bid|tds|tid|qid|qds|hs|sos|stat|ac|pc|prn|qhs|qod|bbf|abf)(?![A-Za-z])",
    re.IGNORECASE,
)


def has_abbreviation(text: str) -> bool:
    return _ABBREVIATION.search(text) is not None


def phrase_problem(key: str, text: str) -> str | None:
    """Why a wording of `key` can't be served, or None: the approval API refuses it, the renderer skips it."""
    if key not in KEYS:
        return "unknown_key"
    if key == SEPARATOR:
        return None if 0 < len(text) <= 5 and not has_hidden_characters(text) else "invalid"
    if not text.strip() or len(text) > MAX_PHRASE_CHARS or has_hidden_characters(text) or "\n" in text:
        return "invalid"
    if has_abbreviation(text):
        return "abbreviation"
    if placeholders(text) != placeholders(PRODUCT_PHRASES[ENGLISH][key]):
        return "placeholders"
    return None
