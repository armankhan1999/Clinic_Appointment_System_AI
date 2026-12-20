"""The one order of search results: time, then distance, then language (E01-S08-AC1; NMC advertising rules).

Nothing a hospital pays for, charges or prefers is an input. A fee, a payment, a sponsorship or a boost cannot
reach this order because the key below has no parameter for it; tests/unit/scheduling/test_ranking.py fails
when one is added.
"""

import math
from dataclasses import dataclass
from datetime import datetime
from typing import Final
from uuid import UUID

# The text key a screen shows to state the rule; the words live in each app's message catalogue.
ORDER_RULE: Final = "time_distance_language"


@dataclass(frozen=True, slots=True)
class RankFacts:
    """The only facts the order may use."""

    start: datetime | None  # the slot, or a doctor's next free slot; None sorts last
    distance_km: float | None  # from the caller's chosen area to the branch; None sorts after every distance
    language_match: bool  # the doctor speaks the language asked for (always True when none was asked)


def rank_key(facts: RankFacts, tie_break: tuple[UUID, ...]) -> tuple[float, float, int, tuple[UUID, ...]]:
    """Sort key. `tie_break` (ids) only makes equal results come back in the same order every time."""
    start = facts.start.timestamp() if facts.start is not None else math.inf
    distance = facts.distance_km if facts.distance_km is not None else math.inf
    return (start, distance, 0 if facts.language_match else 1, tie_break)
