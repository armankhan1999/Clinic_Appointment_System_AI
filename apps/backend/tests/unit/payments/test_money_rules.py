"""The money rules: refund tiers, the approval threshold, rule validation, capture decisions and the
Razorpay event reader (E19-S07-AC1, AC2; E19-S09-AC1, AC2; E19-S02-AC3)."""

import json
import uuid
from datetime import UTC, datetime, timedelta

import pytest

from clinic.payments.app.gateway_accounts import OauthStates
from clinic.payments.domain.rules import (
    DEFAULT_RULES,
    RefundTier,
    needs_approval,
    refund_quote,
    rule_problems,
    rules_of,
)
from clinic.payments.domain.state_machine import (
    CaptureDecision,
    IntentState,
    on_capture,
    payment_status_after_refunds,
)
from clinic.payments.infra.razorpay_events import MalformedEventError, parse_event

SLOT = datetime(2026, 12, 24, 10, 0, tzinfo=UTC)
TIERS = (RefundTier(4, 100), RefundTier(0, 50))


def test_six_hours_before_with_a_full_refund_tier_allows_the_whole_fee() -> None:
    quote = refund_quote(TIERS, 80000, SLOT, SLOT - timedelta(hours=6))

    assert (quote.allowed_paise, quote.percent, quote.tier) == (80000, 100, RefundTier(4, 100))
    assert not needs_approval(80000, quote)


def test_under_four_hours_falls_to_the_half_tier_and_more_waits_for_approval() -> None:
    quote = refund_quote(TIERS, 80001, SLOT, SLOT - timedelta(hours=3, minutes=59))

    assert (quote.allowed_paise, quote.percent) == (40000, 50)  # floor: never a paisa more than the rule
    assert not needs_approval(40000, quote)
    assert needs_approval(40001, quote)


def test_exactly_on_a_tier_boundary_takes_that_tier() -> None:
    assert refund_quote(TIERS, 1000, SLOT, SLOT - timedelta(hours=4)).percent == 100


def test_after_the_slot_or_without_a_slot_nothing_is_allowed_by_rule() -> None:
    late = refund_quote((RefundTier(4, 100),), 50000, SLOT, SLOT + timedelta(minutes=1))
    counter = refund_quote(TIERS, 50000, None, SLOT)

    assert (late.allowed_paise, late.tier) == (0, None)
    assert (counter.allowed_paise, counter.hours_before) == (0, None)
    assert needs_approval(1, late)


def test_no_tiers_means_every_refund_needs_a_finance_manager() -> None:
    quote = refund_quote((), 50000, SLOT, SLOT - timedelta(days=3))

    assert quote.allowed_paise == 0
    assert needs_approval(100, quote)


def test_tiers_are_read_largest_first_whatever_order_they_were_saved_in() -> None:
    stored = {
        "payments": {
            "refund_tiers": [{"min_hours_before": 0, "percent": 50}, {"min_hours_before": 24, "percent": 100}]
        }
    }

    rules = rules_of(stored)

    assert rules.refund_tiers == (RefundTier(24, 100), RefundTier(0, 50))


@pytest.mark.parametrize(
    "stored",
    [
        {},
        {"payments": "x"},
        {"payments": {"hold_minutes": 90, "refund_tiers": [{"min_hours_before": 1, "percent": 150}]}},
        {"payments": {"hold_minutes": True, "refund_tiers": [{"min_hours_before": "4", "percent": 100}]}},
    ],
)
def test_a_damaged_document_reads_as_defaults_and_never_as_a_larger_refund(stored: dict[str, object]) -> None:
    rules = rules_of(stored)

    assert rules.hold_minutes == DEFAULT_RULES.hold_minutes
    assert rules.refund_tiers == ()


def test_rule_problems_name_every_bad_field() -> None:
    problems = rule_problems(31, [RefundTier(4, 101), RefundTier(4, 50), RefundTier(-1, 10)], 4, "free")

    assert {(p.pointer, p.code) for p in problems} == {
        ("/hold_minutes", "hold_window_out_of_range"),
        ("/counter_qr_expiry_minutes", "counter_qr_expiry_out_of_range"),
        ("/fallback_mode", "unknown_fallback"),
        ("/refund_tiers/0/percent", "percent_out_of_range"),
        ("/refund_tiers/1/min_hours_before", "duplicate_tier"),
        ("/refund_tiers/2/min_hours_before", "hours_out_of_range"),
    }
    assert rule_problems(15, list(TIERS), 15, "pay_at_counter") == []
    assert rule_problems(30, [], 60, "pause") == []


@pytest.mark.parametrize(
    ("status", "amount", "currency", "decision"),
    [
        ("link_sent", 50000, "INR", CaptureDecision.CONFIRM),
        ("created", 50000, None, CaptureDecision.CONFIRM),
        ("expired", 50000, "INR", CaptureDecision.LATE),
        ("cancelled", 50000, "INR", CaptureDecision.LATE),
        ("link_sent", 49999, "INR", CaptureDecision.MISMATCH),
        ("link_sent", None, "INR", CaptureDecision.MISMATCH),
        ("link_sent", 50000, "USD", CaptureDecision.MISMATCH),
        ("paid", 50000, "INR", CaptureDecision.DUPLICATE),
        ("partially_refunded", 50000, "INR", CaptureDecision.DUPLICATE),
    ],
)
def test_a_capture_confirms_only_the_exact_amount_of_an_open_intent(
    status: str, amount: int | None, currency: str | None, decision: CaptureDecision
) -> None:
    assert on_capture(IntentState(status, 50000, "INR"), amount, currency) is decision


def test_payment_status_follows_processed_refunds() -> None:
    assert payment_status_after_refunds(50000, 0) == "captured"
    assert payment_status_after_refunds(50000, 1) == "partially_refunded"
    assert payment_status_after_refunds(50000, 50000) == "refunded"


def _body(event: str, payload: dict[str, object], *, event_id: str | None = "evt_1") -> bytes:
    doc: dict[str, object] = {"event": event, "payload": payload, "created_at": 1766556000}
    if event_id is not None:
        doc["id"] = event_id
    return json.dumps(doc).encode()


def test_a_paid_link_event_reads_reference_amount_and_method_never_notes() -> None:
    body = _body(
        "payment_link.paid",
        {
            "payment": {
                "entity": {
                    "id": "pay_1",
                    "amount": 50000,
                    "currency": "INR",
                    "method": "upi",
                    "created_at": 1766556001,
                    "notes": {"reference": "attacker"},
                }
            },
            "payment_link": {"entity": {"id": "plink_1", "reference_id": "intent-1"}},
        },
    )

    event = parse_event(body, {})

    assert event is not None
    assert (event.kind, event.reference, event.link_ref, event.provider_payment_id) == (
        "captured",
        "intent-1",
        "plink_1",
        "pay_1",
    )
    assert (event.amount_paise, event.currency, event.method) == (50000, "INR", "upi")
    assert event.occurred_at == datetime.fromtimestamp(1766556001, UTC)


def test_the_event_id_header_wins_and_unknown_events_are_ignored() -> None:
    body = _body(
        "refund.processed", {"refund": {"entity": {"id": "rfnd_1", "amount": 100, "payment_id": "pay_1"}}}
    )

    event = parse_event(body, {"x-razorpay-event-id": "evt_header"})

    assert event is not None
    assert event.provider_event_id == "evt_header"
    assert parse_event(_body("order.paid", {}), {}) is None


@pytest.mark.parametrize(
    "body",
    [b"not json", b"[1]", _body("payment.failed", {}, event_id=None)],
)
def test_an_unreadable_event_is_refused_rather_than_guessed(body: bytes) -> None:
    with pytest.raises(MalformedEventError):
        parse_event(body, {})


def test_a_bad_amount_type_is_no_amount_so_the_capture_is_a_mismatch() -> None:
    body = _body(
        "payment_link.paid",
        {
            "payment": {"entity": {"id": "pay_1", "amount": "50000", "created_at": 1}},
            "payment_link": {"entity": {}},
        },
    )

    event = parse_event(body, {})

    assert event is not None
    assert event.amount_paise is None
    assert on_capture(IntentState("link_sent", 50000, "INR"), event.amount_paise, event.currency) is (
        CaptureDecision.MISMATCH
    )


class _Clock:
    def __init__(self) -> None:
        self.now = 1_000_000.0

    def __call__(self) -> float:
        return self.now


def test_oauth_state_is_bound_to_tenant_and_session_and_expires_in_ten_minutes() -> None:
    clock = _Clock()
    states = OauthStates(b"k" * 32, clock=clock)
    tenant, other_tenant, session = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    state = states.issue(tenant, session, "idem-1")

    assert states.check(state, tenant, session) is None
    assert states.check(state, other_tenant, session) == "foreign"
    assert states.check(state, tenant, uuid.uuid4()) == "foreign"
    assert states.check(state, tenant, None) == "foreign"
    assert states.check(state[:-2] + "xx", tenant, session) == "signature"
    assert states.check(None, tenant, session) == "missing"
    assert OauthStates(b"j" * 32, clock=clock).check(state, tenant, session) == "signature"
    clock.now += 601
    assert states.check(state, tenant, session) == "expired"
