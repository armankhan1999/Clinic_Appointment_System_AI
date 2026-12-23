"""The order a doctor's OPD queue is called in (E13-S01-AC1, AC2; backend LLD 7.3 call-next and the
`queue.interleave_ratio` setting).

Priority tokens come first, in the order they were moved up (E13-S03). Then booked and walk-in patients share
one sequence: arrived booked patients by their booked time, walk-ins by arrival, with at most `ratio` booked
patients called between two walk-ins. The count carries across calls (`booked_since_walk_in`), so a waiting
walk-in is not pushed back each time the order is worked out again. When one kind has nobody waiting, the
other is called in its own order.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Final, Literal
from uuid import UUID

type TokenKind = Literal["appointment", "walk_in", "priority"]

MAX_INTERLEAVE: Final = 10  # the branch setting allows 1 to 5; this bounds any caller


@dataclass(frozen=True, slots=True)
class Waiting:
    token_id: UUID
    kind: TokenKind
    sequence_no: int
    arrived_at: datetime
    scheduled_at: datetime | None = None  # the booked time; None for a walk-in
    prioritised_at: datetime | None = None


def call_order(waiting: Sequence[Waiting], *, ratio: int, booked_since_walk_in: int = 0) -> list[Waiting]:
    if not 1 <= ratio <= MAX_INTERLEAVE:
        raise ValueError(f"the interleave ratio is 1 to {MAX_INTERLEAVE}")
    first = sorted(
        (token for token in waiting if token.kind == "priority"),
        key=lambda token: (token.prioritised_at or token.arrived_at, token.sequence_no),
    )
    booked = sorted(
        (token for token in waiting if token.kind == "appointment"),
        key=lambda token: (token.scheduled_at or token.arrived_at, token.arrived_at, token.sequence_no),
    )
    walk_ins = sorted(
        (token for token in waiting if token.kind == "walk_in"),
        key=lambda token: (token.arrived_at, token.sequence_no),
    )
    order = list(first)
    since = min(max(booked_since_walk_in, 0), ratio)
    while booked or walk_ins:
        if walk_ins and (since >= ratio or not booked):
            order.append(walk_ins.pop(0))
            since = 0
        else:
            order.append(booked.pop(0))
            since += 1
    return order


def next_up(waiting: Sequence[Waiting], *, ratio: int, booked_since_walk_in: int = 0) -> Waiting | None:
    order = call_order(waiting, ratio=ratio, booked_since_walk_in=booked_since_walk_in)
    return order[0] if order else None
