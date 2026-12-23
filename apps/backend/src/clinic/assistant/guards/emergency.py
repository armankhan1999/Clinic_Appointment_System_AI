"""The emergency filter: the first input-guard step on every message (E10-S02-T01; backend LLD 9.4 step 1).

Phase 1's `normalise` and `is_emergency` (D-10, E5-S3), moved here; `clinic.agent.guardrails` re-exports them
for the Phase 1 chat. It runs before any model call, even when AI is switched off, staff own the chat or the
sender is rate limited, and a hit never reaches a model. Matching reads through characters that draw as
nothing, wherever they stand (security review E10-S02-T08): a missed emergency is far worse than a false
alarm.
"""

import hashlib
import re
import unicodedata
from collections.abc import Iterable, Mapping
from functools import lru_cache
from typing import Final

from clinic.platform.domain.texts import names_numbers
from clinic.shared.unicode_safety import ignorable

# Stands for a character that draws as nothing in `matchable` text: private use, so no letter is it.
HIDDEN: Final = "\ue000"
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


def _drop_ignorable(text: str) -> str:
    return "".join(c for c in text if not ignorable(c))


def normalise(text: str) -> str:
    """The key form of a phrase: compatibility forms folded (NFKC: full-width letters match plain ones) and
    case folded; characters that draw as nothing dropped (`ignorable`); apostrophes removed ("can't" ==
    "cant"); other punctuation and spacing → one space."""
    folded = unicodedata.normalize("NFKC", _drop_ignorable(text)).casefold()
    characters = []
    for character in _drop_ignorable(folded):
        if character in _APOSTROPHES:
            continue
        separator = unicodedata.category(character).startswith(_SEPARATOR_CATEGORIES)
        characters.append(" " if separator else character)
    return " ".join("".join(characters).split())


def matchable(text: str) -> str:
    """A message as the guards read it (security review E10-S02-T08). Case and compatibility forms folded and
    decomposed (NFKD, so a nukta letter typed either way is one form); every character that draws as nothing,
    and every apostrophe, is one `HIDDEN`; punctuation, symbols, spacing and other controls are a space each;
    letters, marks and digits stay. A private-use `HIDDEN` typed by the sender becomes a space."""
    out = []
    for character in unicodedata.normalize("NFKD", unicodedata.normalize("NFKD", text).casefold()):
        if ignorable(character) or character in _APOSTROPHES:
            out.append(HIDDEN)
        elif unicodedata.category(character).startswith(_SEPARATOR_CATEGORIES):
            out.append(" ")
        else:
            out.append(character)
    return "".join(out)


@lru_cache(maxsize=4096)
def _phrase_pattern(phrase: str) -> re.Pattern[str] | None:
    """A phrase as a tolerant whole-word pattern over `matchable` text: any hidden characters between two
    letters, any run of spaces and hidden characters between two words, so neither a hidden character inside
    a word nor one standing in for a space, in any mix, can hide it."""
    words = matchable(normalise(phrase)).split()
    if not words:
        return None
    inside, between = f"{HIDDEN}*", f"[ {HIDDEN}]+"
    body = between.join(inside.join(map(re.escape, word)) for word in words)
    return re.compile(f"(?<![^ {HIDDEN}]){body}(?![^ {HIDDEN}])")


def is_emergency(text: str, phrases: Iterable[str]) -> bool:
    """True when any configured phrase appears as whole words in the message (E5-S3-AC1)."""
    return matched_phrase(text, phrases) is not None


def matched_phrase(text: str, phrases: Iterable[str]) -> str | None:
    """The first configured phrase found as whole words in the message, normalised; None when none is."""
    read = matchable(text)
    for phrase in phrases:
        pattern = _phrase_pattern(phrase)
        if pattern is not None and pattern.search(read):
            return normalise(phrase)
    return None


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
