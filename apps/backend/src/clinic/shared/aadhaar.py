"""Aadhaar numbers never stored (NFR-PRIV-7; P6-S03-T05, backend LLD 9.8 scrub point 1).

A message's Aadhaar number is replaced with `[AADHAAR]` before the message is stored, logged, traced or
checkpointed, and nothing keeps the number. Twelve digits, the first 2 to 9, alone or in groups of four split
by a space or a hyphen, with a valid Verhoeff check digit: a phone number or a random twelve digits is left
alone. Digits in any script count, so Devanagari numerals are caught too.
"""

import re
from typing import Final

MARK: Final = "[AADHAAR]"

_CANDIDATE: Final = re.compile(r"(?<![\d])(\d{4})([ -]?)(\d{4})\2(\d{4})(?![\d])")

# Verhoeff's dihedral group D5: multiplication and permutation tables.
_D: Final = (
    (0, 1, 2, 3, 4, 5, 6, 7, 8, 9),
    (1, 2, 3, 4, 0, 6, 7, 8, 9, 5),
    (2, 3, 4, 0, 1, 7, 8, 9, 5, 6),
    (3, 4, 0, 1, 2, 8, 9, 5, 6, 7),
    (4, 0, 1, 2, 3, 9, 5, 6, 7, 8),
    (5, 9, 8, 7, 6, 0, 4, 3, 2, 1),
    (6, 5, 9, 8, 7, 1, 0, 4, 3, 2),
    (7, 6, 5, 9, 8, 2, 1, 0, 4, 3),
    (8, 7, 6, 5, 9, 3, 2, 1, 0, 4),
    (9, 8, 7, 6, 5, 4, 3, 2, 1, 0),
)
_P: Final = (
    (0, 1, 2, 3, 4, 5, 6, 7, 8, 9),
    (1, 5, 7, 6, 2, 8, 3, 0, 9, 4),
    (5, 8, 0, 3, 7, 9, 6, 1, 4, 2),
    (8, 9, 1, 6, 0, 4, 3, 5, 2, 7),
    (9, 4, 5, 3, 1, 2, 6, 8, 7, 0),
    (4, 2, 8, 6, 5, 7, 3, 9, 0, 1),
    (2, 7, 9, 3, 8, 0, 6, 4, 1, 5),
    (7, 0, 4, 6, 9, 1, 3, 2, 5, 8),
)


def is_aadhaar(digits: str) -> bool:
    """Twelve decimal digits, the first 2 to 9, whose Verhoeff checksum holds."""
    if len(digits) != 12 or not digits.isdecimal():
        return False
    values = [int(d) for d in digits]
    if values[0] < 2:
        return False
    check = 0
    for i, value in enumerate(reversed(values)):
        check = _D[check][_P[i % 8][value]]
    return check == 0


def scrub_aadhaar(text: str) -> str:
    """The text with every Aadhaar number replaced by `[AADHAAR]`."""

    def replace(match: re.Match[str]) -> str:
        digits = match.group(1) + match.group(3) + match.group(4)
        return MARK if is_aadhaar(digits) else match.group(0)

    return _CANDIDATE.sub(replace, text)
