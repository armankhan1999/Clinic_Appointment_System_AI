"""The doctor directory's one neutral order (E09-S03-AC1, AC2): the next free slot first, then the distance
from the patient's place to the branch, then whether the doctor speaks the patient's language. Nothing else
moves a doctor: there is no field for paid placement, sponsorship or boosting, and the name and id only break
ties so the order is stable."""

from dataclasses import dataclass
from datetime import datetime
from typing import Final
from uuid import UUID

ORDER_RULE: Final = "next_free_slot_then_distance_then_language"


@dataclass(frozen=True, slots=True)
class RankFacts:
    doctor_id: UUID
    name: str
    next_free: datetime | None
    distance_km: float | None
    language_match: bool


def directory_key(facts: RankFacts) -> tuple[bool, float, bool, float, bool, str, str]:
    """A doctor with no free slot, or no known distance, comes after those with one."""
    return (
        facts.next_free is None,
        facts.next_free.timestamp() if facts.next_free else 0.0,
        facts.distance_km is None,
        facts.distance_km or 0.0,
        not facts.language_match,
        facts.name.casefold(),
        str(facts.doctor_id),
    )
