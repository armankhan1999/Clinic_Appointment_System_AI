"""The OPD call order (E13-S01-AC1, AC2): priority first, booked by booked time, and at most `ratio` booked
patients between two walk-ins, counted across calls."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest

from clinic.scheduling.domain.queue import TokenKind, Waiting, call_order, next_up

NINE = datetime(2031, 3, 17, 3, 30, tzinfo=UTC)


def token(name: str, kind: TokenKind, arrived: int, booked: int | None = None, seq: int = 1) -> Waiting:
    return Waiting(
        uuid.uuid5(uuid.NAMESPACE_URL, name), kind, seq, NINE + timedelta(minutes=arrived),
        None if booked is None else NINE + timedelta(minutes=booked),
    )  # fmt: skip


def names(order: list[Waiting], tokens: dict[str, Waiting]) -> list[str]:
    by_id = {value.token_id: key for key, value in tokens.items()}
    return [by_id[item.token_id] for item in order]


def test_booked_patients_go_by_booked_time_and_walk_ins_after_two_of_them() -> None:
    tokens = {
        "b10": token("b10", "appointment", arrived=0, booked=30),
        "b9": token(
            "b9", "appointment", arrived=10, booked=0
        ),  # late for 09:00, still before 09:30's patient
        "b11": token("b11", "appointment", arrived=5, booked=60),
        "w1": token("w1", "walk_in", arrived=1),
        "w2": token("w2", "walk_in", arrived=2),
    }
    order = call_order(list(tokens.values()), ratio=2)
    assert names(order, tokens) == ["b9", "b10", "w1", "b11", "w2"]


def test_the_count_carries_across_calls_so_a_waiting_walk_in_is_not_pushed_back() -> None:
    tokens = {
        "b1": token("b1", "appointment", arrived=0, booked=0),
        "b2": token("b2", "appointment", arrived=0, booked=15),
        "w1": token("w1", "walk_in", arrived=1),
    }
    assert names(call_order(list(tokens.values()), ratio=2, booked_since_walk_in=2), tokens)[0] == "w1"
    assert names(call_order(list(tokens.values()), ratio=2, booked_since_walk_in=1), tokens)[:2] == [
        "b1",
        "w1",
    ]


def test_priority_tokens_come_first_and_one_kind_alone_keeps_its_order() -> None:
    elderly = Waiting(
        uuid.uuid4(), "priority", 9, NINE + timedelta(minutes=20), None, NINE + timedelta(minutes=25)
    )
    walk_ins = [token("w1", "walk_in", arrived=1, seq=1), token("w2", "walk_in", arrived=2, seq=2)]
    assert call_order([*walk_ins, elderly], ratio=2) == [elderly, *walk_ins]
    assert next_up([], ratio=2) is None


@pytest.mark.parametrize("ratio", [0, 11])
def test_a_ratio_outside_its_bounds_is_refused(ratio: int) -> None:
    with pytest.raises(ValueError, match="interleave"):
        call_order([], ratio=ratio)
