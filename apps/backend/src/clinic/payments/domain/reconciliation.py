"""Matching one business day of the gateway's report against our records (E19-S08-AC1, AC2; backend LLD 8.5).

Each gateway line gives at most one gap, in exactly one category, so a gap is never counted twice:

- a payment we never recorded is `paid_not_booked` when it carries the reference of one of our intents (the
  patient paid, but no booking was confirmed from it), else `unknown_payment`;
- a payment we recorded for another amount is `amount_mismatch`;
- a payment whose visit no longer holds its slot, and was not refunded in full, is `paid_not_booked`;
- a payment at a branch whose hospital system keeps the receipts, with no receipt posted there, is
  `missing_his_receipt`;
- a refund we do not know, or know for another amount, is `refund_mismatch`;
- a settlement batch whose amount is not the sum of the items it lists, less their fees and tax, is
  `settlement_differs`.

When the report lists the day's captures and refunds (`lists_captures`), a gateway payment we recorded as
captured that day but the report leaves out is `booked_not_paid`, and a refund we recorded as processed that
day but the report leaves out is `refund_mismatch`. A settlement file lists what was settled, which can be
days after the capture, so those two checks do not run on one.
"""

import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Final, Literal

type Category = Literal[
    "paid_not_booked",
    "booked_not_paid",
    "missing_his_receipt",
    "amount_mismatch",
    "refund_mismatch",
    "settlement_differs",
    "unknown_payment",
]

CATEGORIES: Final[tuple[Category, ...]] = (
    "paid_not_booked",
    "booked_not_paid",
    "missing_his_receipt",
    "amount_mismatch",
    "refund_mismatch",
    "settlement_differs",
    "unknown_payment",
)


@dataclass(frozen=True, slots=True)
class Line:
    """One line of the gateway's day: a payment, a refund or a settlement batch, in paise."""

    kind: Literal["payment", "refund", "settlement"]
    provider_ref: str
    amount_paise: int
    reference: str | None = None  # our intent id, when the gateway kept it
    fees_paise: int = 0
    tax_paise: int = 0
    settlement_ref: str | None = None  # the batch an item was settled in


@dataclass(frozen=True, slots=True)
class Recorded:
    """One gateway payment we recorded."""

    payment_id: uuid.UUID
    intent_id: uuid.UUID
    provider_ref: str
    amount_paise: int
    refunded_paise: int
    appointment_id: uuid.UUID | None
    visit_kept: bool  # its visit holds its slot or took place; True for a payment without a visit
    receipt_missing: bool  # its branch's hospital system keeps receipts and none was posted there
    captured_that_day: bool


@dataclass(frozen=True, slots=True)
class RecordedRefund:
    refund_id: uuid.UUID
    payment_id: uuid.UUID
    provider_ref: str | None
    amount_paise: int
    processed_that_day: bool


@dataclass(frozen=True, slots=True)
class KnownIntent:
    """An intent a gateway payment names by its reference."""

    intent_id: uuid.UUID
    appointment_id: uuid.UUID | None
    amount_paise: int


@dataclass(frozen=True, slots=True)
class Gap:
    category: Category
    provider_ref: str | None = None
    expected_paise: int | None = None
    actual_paise: int | None = None
    payment_id: uuid.UUID | None = None
    intent_id: uuid.UUID | None = None
    refund_id: uuid.UUID | None = None
    appointment_id: uuid.UUID | None = None
    settlement_ref: str | None = None


def find_gaps(
    lines: Sequence[Line],
    recorded: Iterable[Recorded],
    refunds: Iterable[RecordedRefund],
    intents: Mapping[uuid.UUID, KnownIntent],
    *,
    lists_captures: bool,
) -> list[Gap]:
    payments = {row.provider_ref: row for row in recorded}
    known_refunds = {row.provider_ref: row for row in refunds if row.provider_ref is not None}
    gaps: list[Gap] = []
    seen: set[tuple[str, str]] = set()  # a line the report repeats is matched once
    for line in lines:
        if (line.kind, line.provider_ref) in seen:
            continue
        seen.add((line.kind, line.provider_ref))
        gap = None
        if line.kind == "payment":
            gap = _payment_gap(line, payments.get(line.provider_ref), intents)
        elif line.kind == "refund":
            gap = _refund_gap(line, known_refunds.get(line.provider_ref))
        else:
            gap = _settlement_gap(line, lines)
        if gap is not None:
            gaps.append(gap)
    if lists_captures:
        listed = {ref for kind, ref in seen if kind == "payment"}
        gaps.extend(
            Gap(
                "booked_not_paid",
                row.provider_ref,
                expected_paise=row.amount_paise,
                payment_id=row.payment_id,
                intent_id=row.intent_id,
                appointment_id=row.appointment_id,
            )
            for row in payments.values()
            if row.captured_that_day and row.provider_ref not in listed
        )
        refunded = {ref for kind, ref in seen if kind == "refund"}
        gaps.extend(
            Gap(
                "refund_mismatch",
                row.provider_ref,
                expected_paise=row.amount_paise,
                payment_id=row.payment_id,
                refund_id=row.refund_id,
            )
            for row in known_refunds.values()
            if row.processed_that_day and row.provider_ref not in refunded
        )
    return gaps


def _payment_gap(line: Line, ours: Recorded | None, intents: Mapping[uuid.UUID, KnownIntent]) -> Gap | None:
    if ours is None:
        intent = intents.get(_uuid(line.reference)) if line.reference else None
        if intent is None:
            return Gap("unknown_payment", line.provider_ref, actual_paise=line.amount_paise)
        return Gap(
            "paid_not_booked",
            line.provider_ref,
            expected_paise=intent.amount_paise,
            actual_paise=line.amount_paise,
            intent_id=intent.intent_id,
            appointment_id=intent.appointment_id,
        )
    category: Category
    expected = None
    if ours.amount_paise != line.amount_paise:
        category, expected = "amount_mismatch", ours.amount_paise
    elif not ours.visit_kept and ours.refunded_paise < ours.amount_paise:
        category = "paid_not_booked"
    elif ours.receipt_missing:
        category = "missing_his_receipt"
    else:
        return None
    return Gap(
        category,
        line.provider_ref,
        expected_paise=expected,
        actual_paise=line.amount_paise,
        payment_id=ours.payment_id,
        intent_id=ours.intent_id,
        appointment_id=ours.appointment_id,
    )


def _refund_gap(line: Line, ours: RecordedRefund | None) -> Gap | None:
    if ours is None:
        return Gap("refund_mismatch", line.provider_ref, actual_paise=line.amount_paise)
    if ours.amount_paise != line.amount_paise:
        return Gap(
            "refund_mismatch",
            line.provider_ref,
            expected_paise=ours.amount_paise,
            actual_paise=line.amount_paise,
            payment_id=ours.payment_id,
            refund_id=ours.refund_id,
        )
    return None


def _settlement_gap(batch: Line, lines: Sequence[Line]) -> Gap | None:
    """Only a batch whose items the report lists can be checked."""
    items = {
        (line.kind, line.provider_ref): line
        for line in lines
        if line.kind != "settlement" and line.settlement_ref == batch.provider_ref
    }
    if not items:
        return None
    expected = sum(
        (item.amount_paise if item.kind == "payment" else -item.amount_paise)
        - item.fees_paise
        - item.tax_paise
        for item in items.values()
    )
    if expected == batch.amount_paise:
        return None
    return Gap(
        "settlement_differs",
        batch.provider_ref,
        expected_paise=expected,
        actual_paise=batch.amount_paise,
        settlement_ref=batch.provider_ref,
    )


def _uuid(value: str | None) -> uuid.UUID:
    try:
        return uuid.UUID(value or "")
    except ValueError:
        return uuid.UUID(int=0)  # no intent has the nil id
