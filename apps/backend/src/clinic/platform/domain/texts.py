"""Rules every wording of a fixed text keeps, whoever wrote it (E10-S05-T02, T03).

Placeholders such as `{number}` are filled in by code when the text is sent. Some texts must also name fixed
numbers, such as 108 and 112 in the emergency reply; a digit counts in any script, so ४ is 4.
"""

import re
import unicodedata
from collections import Counter
from collections.abc import Iterable
from typing import Final

_PLACEHOLDER = re.compile(r"\{[a-z_]+\}")
_NUMBER = re.compile(r"\d+(?:[:.]\d+)*")  # 108, 10:30 or 4.5; grouping commas are dropped first


# Indic scripts need the zero-width joiner and non-joiner to shape conjuncts; every other format character is
# invisible, and these fillers look like blanks.
_JOINERS: Final = frozenset("\u200c\u200d")
_FILLERS: Final = frozenset("\u115f\u1160\u2800\u3164\uffa0")


def has_hidden_characters(text: str) -> bool:
    """Invisible or filler characters a reader cannot see in the text; line breaks and tabs are allowed."""
    return any(
        (unicodedata.category(c) in ("Cf", "Cc", "Co", "Cs", "Cn") and c not in _JOINERS and c not in "\n\t")
        or c in _FILLERS
        for c in text
    )


def placeholders(text: str) -> Counter[str]:
    return Counter(_PLACEHOLDER.findall(text))


def ascii_digits(text: str) -> str:
    return "".join(str(unicodedata.digit(c)) if c.isdigit() else c for c in text)


def numbers(text: str) -> Counter[str]:
    """The numbers of a text outside its placeholders, in ASCII digits and without grouping commas."""
    return Counter(_NUMBER.findall(ascii_digits(_PLACEHOLDER.sub(" ", text)).replace(",", "")))


def names_numbers(text: str, required: Iterable[str]) -> bool:
    """The text names each of `required` as a number of its own (108, not 1080)."""
    found = numbers(text)
    return all(found[number] > 0 for number in required)
