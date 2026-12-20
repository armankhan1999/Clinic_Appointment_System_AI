"""E01-S08-AC1: results are ordered by time, then distance, then language, and nothing paid is an input."""

import dataclasses
import inspect
import uuid
from datetime import UTC, datetime, timedelta

from clinic.scheduling.domain.ranking import ORDER_RULE, RankFacts, rank_key

T0 = datetime(2031, 3, 17, 4, 0, tzinfo=UTC)
IDS = tuple(uuid.UUID(int=n) for n in range(1, 6))

# Words that would mean a hospital could buy or set a better place in the list.
PAID_WORDS = (
    "fee",
    "price",
    "paise",
    "pay",
    "sponsor",
    "boost",
    "promot",
    "featured",
    "rank_weight",
    "priority",
)


def ordered(*facts: RankFacts) -> list[int]:
    keyed = sorted(range(len(facts)), key=lambda i: rank_key(facts[i], (IDS[i],)))
    return keyed


def test_time_first_then_distance_then_language() -> None:
    later_but_near = RankFacts(T0 + timedelta(minutes=15), 1.0, True)
    earlier_far = RankFacts(T0, 30.0, False)
    same_time_nearer = RankFacts(T0, 5.0, False)
    same_time_same_distance_speaks = RankFacts(T0, 5.0, True)
    assert ordered(later_but_near, earlier_far, same_time_nearer, same_time_same_distance_speaks) == [
        3,
        2,
        1,
        0,
    ]


def test_unknown_distance_and_no_slot_sort_last() -> None:
    no_location = RankFacts(T0, None, True)
    located = RankFacts(T0, 40.0, False)
    no_slot = RankFacts(None, 0.0, True)
    assert ordered(no_slot, no_location, located) == [2, 1, 0]


def test_equal_facts_keep_a_stable_order_by_id() -> None:
    same = RankFacts(T0, 2.0, True)
    assert ordered(same, same, same) == [0, 1, 2]


def test_ac1_the_order_has_no_input_for_fees_payment_or_placement() -> None:
    inputs = [f.name for f in dataclasses.fields(RankFacts)] + list(inspect.signature(rank_key).parameters)
    offending = [name for name in inputs if any(word in name.lower() for word in PAID_WORDS)]
    assert offending == [], f"ranking inputs must stay neutral (NMC, Oct 2026): {offending}"
    assert {f.name for f in dataclasses.fields(RankFacts)} == {"start", "distance_km", "language_match"}
    assert ORDER_RULE == "time_distance_language"
