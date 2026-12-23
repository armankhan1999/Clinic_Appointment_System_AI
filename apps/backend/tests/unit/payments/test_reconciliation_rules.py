"""E19-S08-AC2: every gap of a day lands in exactly one category, with the amounts that show it."""

import uuid
from collections.abc import Mapping, Sequence

from clinic.payments.domain.reconciliation import (
    Gap,
    KnownIntent,
    Line,
    Recorded,
    RecordedRefund,
    find_gaps,
)

FEE = 80_000


def _paid(
    ref: str,
    amount: int = FEE,
    *,
    visit_kept: bool = True,
    refunded_paise: int = 0,
    receipt_missing: bool = False,
) -> Recorded:
    return Recorded(
        payment_id=uuid.uuid7(),
        intent_id=uuid.uuid7(),
        provider_ref=ref,
        amount_paise=amount,
        refunded_paise=refunded_paise,
        appointment_id=uuid.uuid7(),
        visit_kept=visit_kept,
        receipt_missing=receipt_missing,
        captured_that_day=True,
    )


def _gaps(
    lines: list[Line],
    recorded: list[Recorded],
    *,
    refunds: Sequence[RecordedRefund] = (),
    intents: Mapping[uuid.UUID, KnownIntent] | None = None,
    lists: bool = True,
) -> list[Gap]:
    return find_gaps(lines, recorded, refunds, intents or {}, lists_captures=lists)


def test_a_day_that_matches_has_no_gap() -> None:
    assert _gaps([Line("payment", "pay_1", FEE)], [_paid("pay_1")]) == []


def test_each_mismatch_is_listed_once_under_its_own_category() -> None:
    intent = KnownIntent(uuid.uuid7(), uuid.uuid7(), FEE)
    cancelled = _paid("pay_gone", visit_kept=False)
    refunded = _paid("pay_back", visit_kept=False, refunded_paise=FEE)
    no_receipt = _paid("pay_his", receipt_missing=True)
    short = _paid("pay_short")
    unseen = _paid("pay_unseen")
    lines = [
        Line("payment", "pay_gone", FEE),
        Line("payment", "pay_back", FEE),
        Line("payment", "pay_his", FEE),
        Line("payment", "pay_short", 70_000),
        Line("payment", "pay_lost", FEE, reference=str(intent.intent_id)),
        Line("payment", "pay_stranger", 5_000, reference="not-an-intent"),
        Line("payment", "pay_gone", FEE),  # the report repeats a line
    ]

    gaps = _gaps(
        lines,
        [cancelled, refunded, no_receipt, short, unseen],
        intents={intent.intent_id: intent},
    )

    found = {(gap.category, gap.provider_ref, gap.expected_paise, gap.actual_paise) for gap in gaps}
    assert found == {
        ("paid_not_booked", "pay_gone", None, FEE),
        ("missing_his_receipt", "pay_his", None, FEE),
        ("amount_mismatch", "pay_short", FEE, 70_000),
        ("paid_not_booked", "pay_lost", FEE, FEE),  # paid for our intent, but no payment was recorded
        ("unknown_payment", "pay_stranger", None, 5_000),
        ("booked_not_paid", "pay_unseen", FEE, None),
    }
    assert len(gaps) == len(found)


def test_refunds_match_by_the_gateway_s_id_and_amount() -> None:
    payment = uuid.uuid7()
    ours = [
        RecordedRefund(uuid.uuid7(), payment, "rfnd_ok", 40_000, True),
        RecordedRefund(uuid.uuid7(), payment, "rfnd_short", 40_000, True),
        RecordedRefund(uuid.uuid7(), payment, "rfnd_missing", 10_000, True),
        RecordedRefund(uuid.uuid7(), payment, "rfnd_older", 10_000, False),
    ]
    lines = [
        Line("refund", "rfnd_ok", 40_000),
        Line("refund", "rfnd_short", 30_000),
        Line("refund", "rfnd_unknown", 5_000),
    ]

    gaps = _gaps(lines, [], refunds=ours)

    assert {(g.category, g.provider_ref, g.expected_paise, g.actual_paise) for g in gaps} == {
        ("refund_mismatch", "rfnd_short", 40_000, 30_000),
        ("refund_mismatch", "rfnd_unknown", None, 5_000),
        ("refund_mismatch", "rfnd_missing", 10_000, None),
    }


def test_a_settlement_is_checked_against_its_items_less_fees_and_tax() -> None:
    items = [
        Line("payment", "pay_1", FEE, fees_paise=1_600, tax_paise=288, settlement_ref="setl_1"),
        Line("payment", "pay_2", FEE, fees_paise=1_600, tax_paise=288, settlement_ref="setl_1"),
        Line("refund", "rfnd_1", 20_000, settlement_ref="setl_1"),
    ]
    net = 2 * FEE - 2 * (1_600 + 288) - 20_000
    recorded = [_paid("pay_1"), _paid("pay_2")]
    refunds = [RecordedRefund(uuid.uuid7(), recorded[0].payment_id, "rfnd_1", 20_000, True)]

    right = _gaps([*items, Line("settlement", "setl_1", net)], recorded, refunds=refunds)
    wrong = _gaps([*items, Line("settlement", "setl_1", net - 100)], recorded, refunds=refunds)
    untagged = _gaps([Line("settlement", "setl_2", 1)], [], lists=False)

    assert right == []
    assert [(g.category, g.expected_paise, g.actual_paise, g.settlement_ref) for g in wrong] == [
        ("settlement_differs", net, net - 100, "setl_1")
    ]
    assert untagged == []  # nothing to compare it with


def test_a_settlement_file_does_not_flag_captures_it_has_not_settled_yet() -> None:
    gaps = _gaps(
        [],
        [_paid("pay_today")],
        refunds=[RecordedRefund(uuid.uuid7(), uuid.uuid7(), "r", 1, True)],
        lists=False,
    )

    assert gaps == []
