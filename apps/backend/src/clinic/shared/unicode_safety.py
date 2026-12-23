"""Characters that draw as nothing: one list for every guard that folds text (security review).

Every format character (Unicode category Cf: the zero-width space, joiner and non-joiner, the soft hyphen,
the byte-order mark and others) and every other Default_Ignorable_Code_Point (Unicode 16.0
DerivedCoreProperties): the combining grapheme joiner, Hangul fillers, variation selectors, tags. The ordinary
combining marks of Indic scripts (vowel signs, virama, nukta) are not among them.
"""

import unicodedata
from typing import Final

# Default_Ignorable_Code_Point outside category Cf.
IGNORABLE_RANGES: Final = (
    (0x034F, 0x034F),  # combining grapheme joiner
    (0x115F, 0x1160),  # Hangul choseong and jungseong fillers
    (0x17B4, 0x17B5),  # Khmer inherent vowels
    (0x180B, 0x180F),  # Mongolian free variation selectors and vowel separator
    (0x2065, 0x2065),
    (0x3164, 0x3164),  # Hangul filler
    (0xFE00, 0xFE0F),  # variation selectors
    (0xFFA0, 0xFFA0),  # half-width Hangul filler
    (0xFFF0, 0xFFF8),
    (0xE0000, 0xE0FFF),  # tags and variation selectors supplement, with their unassigned neighbours
)


def ignorable(character: str) -> bool:
    """Drawn as nothing: a format character or another Default_Ignorable_Code_Point."""
    if unicodedata.category(character) == "Cf":
        return True
    point = ord(character)
    return any(low <= point <= high for low, high in IGNORABLE_RANGES)
