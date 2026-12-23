"""The payment state machine: what one verified gateway event does to an intent (E19-S03-T02; backend LLD 10.9
rules table).

Every source feeds the same rules: the signed webhook, the status poller and a replay. The decision depends on
the state stored for the intent, never on the browser or on a clock in the event: a hold that the expiry job
has not yet released is still ours, so a capture then confirms the booking.

| Event | State | Decision |
|---|---|---|
| captured, amount and currency match | intent open, appointment still held | CONFIRM |
| captured, amount and currency match | intent expired or cancelled | LATE: book if free, else refund |
| captured, amount or currency differs | any | MISMATCH: not confirmed, a gap for finance |
| captured | intent already paid by another payment | DUPLICATE: a gap for finance |
| failed | open | the patient may pay again while the link lives: nothing changes |
| link expired or cancelled | open | EXPIRE: release the hold |
"""

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Final, Literal

type EventKind = Literal[
    "captured",
    "failed",
    "link_expired",
    "link_cancelled",
    "refund_processed",
    "refund_failed",
    "authorization_revoked",
]
EVENT_KINDS: Final[tuple[EventKind, ...]] = (
    "captured",
    "failed",
    "link_expired",
    "link_cancelled",
    "refund_processed",
    "refund_failed",
    "authorization_revoked",
)
OPEN_INTENT: Final = frozenset({"created", "link_sent"})
PAID_INTENT: Final = frozenset({"paid", "refunded", "partially_refunded"})
CURRENCY: Final = "INR"


@dataclass(frozen=True, slots=True)
class GatewayEvent:
    """One gateway event, normalised by the adapter (backend LLD 10.9). `reference` is our intent id as we
    gave it to the gateway; `occurred_at` is the gateway's own time."""

    provider_event_id: str
    kind: EventKind
    occurred_at: datetime
    reference: str | None = None
    link_ref: str | None = None  # the gateway's link or QR id, for a QR payment that carries no reference
    provider_payment_id: str | None = None
    provider_refund_id: str | None = None
    refund_reference: str | None = None  # the refund request id we sent as the refund's receipt
    amount_paise: int | None = None
    currency: str | None = None
    method: str | None = None
    account_ref: str | None = None  # the merchant account the gateway signed it for (top-level account_id)


class CaptureDecision(StrEnum):
    CONFIRM = "confirm"
    LATE = "late"
    MISMATCH = "mismatch"
    DUPLICATE = "duplicate"


@dataclass(frozen=True, slots=True)
class IntentState:
    status: str
    amount_paise: int
    currency: str


def on_capture(intent: IntentState, amount_paise: int | None, currency: str | None) -> CaptureDecision:
    if intent.status in PAID_INTENT:
        return CaptureDecision.DUPLICATE
    if amount_paise != intent.amount_paise or (currency or CURRENCY) != intent.currency:
        return CaptureDecision.MISMATCH
    if intent.status in OPEN_INTENT:
        return CaptureDecision.CONFIRM
    return CaptureDecision.LATE


def ends_open_intent(kind: EventKind, status: str) -> bool:
    """A link that expired or was cancelled at the gateway ends an intent still waiting for payment."""
    return kind in ("link_expired", "link_cancelled") and status in OPEN_INTENT


def payment_status_after_refunds(captured_paise: int, refunded_paise: int) -> str:
    if refunded_paise <= 0:
        return "captured"
    return "refunded" if refunded_paise >= captured_paise else "partially_refunded"
