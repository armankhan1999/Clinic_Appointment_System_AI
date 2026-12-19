"""Rupee amounts as staff type them, held as integer paise (E01-S05-AC2; ADR-215 prices only from SQL)."""

import re
from typing import Final

# Whole rupees without a leading zero, then at most two decimals: "800", "800.5", "1250.00". No sign, no
# grouping commas, no exponent: "-5", "12.345" and "abc" are refused, so a typo never becomes a price.
RUPEES: Final = re.compile(r"(0|[1-9][0-9]{0,8})(?:\.([0-9]{1,2}))?")
MAX_PAISE: Final = 99_999_999_999  # Rs 99,99,99,999.99: nine digits of rupees


def paise_of(rupees: str) -> int | None:
    """The amount in paise, or None when the text is not a plain non-negative rupee amount."""
    found = RUPEES.fullmatch(rupees.strip())
    if found is None:
        return None
    whole, fraction = found.group(1), found.group(2) or ""
    return int(whole) * 100 + int(fraction.ljust(2, "0"))
