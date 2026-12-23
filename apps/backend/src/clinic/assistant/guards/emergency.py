"""The emergency filter: the first input-guard step on every message (E10-S02-T01; backend LLD 9.4 step 1).

Phase 1's `normalise` and `is_emergency` (D-10, E5-S3), moved here unchanged; `clinic.agent.guardrails`
re-exports them for the Phase 1 chat. It runs before any model call, even when AI is switched off, staff own
the chat or the sender is rate limited, and a hit never reaches a model.
"""

import hashlib
import unicodedata
from collections.abc import Iterable, Mapping
from typing import Final

from clinic.platform.domain.texts import names_numbers

_APOSTROPHES = frozenset("'`\N{RIGHT SINGLE QUOTATION MARK}\N{LEFT SINGLE QUOTATION MARK}")
# Punctuation, symbols, separators and control characters split words. Letters and combining marks in
# any script are kept, so phrases configured in Hindi or other languages still match.
_SEPARATOR_CATEGORIES = ("P", "S", "Z", "C")

# The national emergency numbers every reply names besides the hospital's casualty desk (E10-S02-AC1).
NATIONAL_NUMBERS: Final = ("108", "112")

# The key of the emergency reply among the fixed texts a hospital may word its own way (E10-S05-T02).
EMERGENCY_KEY: Final = "emergency"
_REPLIES: Final = {
    "en": (
        "This sounds like an emergency. Please call {number} now, or call 108 or 112, or go to the nearest "
        "emergency department. This chat cannot help with emergencies. We have also told the hospital staff."
    ),
    "hi": (
        "यह आपातकालीन स्थिति लगती है। कृपया अभी {number} पर कॉल करें, या 108 या 112 पर कॉल करें, या नज़दीकी "
        "आपातकालीन विभाग में जाएँ। यह चैट आपात स्थिति में मदद नहीं कर सकती। हमने अस्पताल के कर्मचारियों को भी बता "
        "दिया है।"
    ),
}


def _invisible(text: str, replacement: str) -> str:
    return "".join(replacement if unicodedata.category(c) == "Cf" else c for c in text)


def normalise(text: str, *, invisible: str = "") -> str:
    """Compatibility forms folded (NFKC: full-width letters match plain ones) and case folded; apostrophes
    removed ("can't" == "cant"); other punctuation and spacing → one space. Invisible format characters
    (zero-width space and joiners, soft hyphen, BOM) become `invisible`: dropped by default, so they never
    split a word."""
    folded = unicodedata.normalize("NFKC", _invisible(text, invisible)).casefold()
    characters = []
    for character in _invisible(folded, invisible):
        if character in _APOSTROPHES:
            continue
        separator = unicodedata.category(character).startswith(_SEPARATOR_CATEGORIES)
        characters.append(" " if separator else character)
    return " ".join("".join(characters).split())


def readings(text: str) -> tuple[str, ...]:
    """The message normalised twice (security review E10-S02-T08): invisible characters dropped, as a
    zero-width joiner inside a word types it, and read as a space, as a zero-width space between words does.
    A guard matches either, so neither can hide a phrase."""
    return tuple(dict.fromkeys((normalise(text), normalise(text, invisible=" "))))


def is_emergency(text: str, phrases: Iterable[str]) -> bool:
    """True when any configured phrase appears as whole words in the message (E5-S3-AC1)."""
    return matched_phrase(text, phrases) is not None


def matched_phrase(text: str, phrases: Iterable[str]) -> str | None:
    """The first configured phrase found as whole words in the message, normalised; None when none is."""
    padded = [f" {reading} " for reading in readings(text)]
    return next(
        (
            phrase
            for phrase in map(normalise, phrases)
            if phrase and any(f" {phrase} " in reading for reading in padded)
        ),
        None,
    )


def phrase_code(phrase: str) -> str:
    """The id an alert and its audit row carry instead of any words (`matched_phrase_code`).

    The phrase is the hospital's configured text, never the patient's; a digest keeps the audit row free of
    text and stays the same while the phrase does.
    """
    return "phrase." + hashlib.sha256(normalise(phrase).encode()).hexdigest()[:16]


def emergency_reply(casualty_number: str, language: str, hospital: Mapping[str, str] | None = None) -> str:
    """The approved emergency text with the branch's casualty number, in the conversation's language when
    an approved text exists in it, else in English. `hospital` holds the hospital's approved wordings, each
    with the `{number}` placeholder (platform.app.texts checks it)."""
    product = _REPLIES.get(language, _REPLIES["en"])
    template = (hospital or {}).get(EMERGENCY_KEY) or product
    # A second guard behind the approval checks: a wording without the casualty desk or a national number
    # is never sent; the product's text is.
    if "{number}" not in template or not names_numbers(template, NATIONAL_NUMBERS):
        template = product
    return template.replace("{number}", casualty_number)


def emergency_texts() -> dict[str, str]:
    """The product's approved emergency reply per language, for the fixed text catalogue."""
    return dict(_REPLIES)
