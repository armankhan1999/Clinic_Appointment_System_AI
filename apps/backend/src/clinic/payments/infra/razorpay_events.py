"""Razorpay webhook bodies, normalised to `GatewayEvent` (E19-S03-T01; backend LLD 10.9).

Called only after the gateway process verified `X-Razorpay-Signature` over these exact bytes. The tenant was
already taken from the path and the route mapping; nothing here decides it, and payload `notes` are never
read. The shapes follow Razorpay's webhook payloads (razorpay.com/docs/webhooks/payloads/): an `event` name,
`created_at` in Unix seconds and the entities under `payload.<entity>.entity`, amounts in paise.

Which events count:
- `payment_link.paid` and `qr_code.credited` carry our reference (the link's `reference_id`, or the QR id we
  stored), so they are the captures. A bare `payment.captured` names no reference of ours and is ignored:
  the link or QR event of the same payment confirms it, and the poller catches a lost one.
- `payment_link.expired` and `payment_link.cancelled` end the link; `refund.processed` and `refund.failed`
  settle a refund, matched by its id or by the receipt we sent (our refund id);
  `account.app.authorization_revoked` is the merchant disconnecting our app.
- Every body names the merchant account it was sent for (top-level `account_id`): the gateway process refuses
  one that is not the routed account's, and the processor acts only on that account.

Not verified (backend LLD 10.9): the exact event names for QR codes and partner-app revocation, and whether a
partner app's webhooks carry one secret per app or per merchant. Unknown events return None and are stored as
ignored.
"""

import json
from collections.abc import Mapping
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any, Final

from clinic.payments.domain.state_machine import EventKind, GatewayEvent

EVENT_ID_HEADER: Final = "x-razorpay-event-id"
_KINDS: Final[Mapping[str, EventKind]] = {
    "payment_link.paid": "captured",
    "qr_code.credited": "captured",
    "payment.failed": "failed",
    "payment_link.expired": "link_expired",
    "payment_link.cancelled": "link_cancelled",
    "refund.processed": "refund_processed",
    "refund.failed": "refund_failed",
    "account.app.authorization_revoked": "authorization_revoked",
}
_MAX_REF: Final = 255
_METHODS: Final = frozenset({"upi", "card", "netbanking", "wallet"})


class MalformedEventError(ValueError):
    """A verified body that is not a Razorpay event we can read; stored as failed, never guessed."""


def event_type_of(body: bytes) -> str | None:
    """The event name, for the inbox row; None when the body has none."""
    try:
        found = json.loads(body).get("event")
    except ValueError, AttributeError:
        return None
    return found if isinstance(found, str) and 0 < len(found) <= 100 else None


def account_of(body: bytes) -> str | None:
    """The merchant account a body was sent for (its top-level `account_id`); None when it names none."""
    try:
        doc = json.loads(body)
    except ValueError:
        return None
    return _text(doc.get("account_id")) if isinstance(doc, dict) else None


def parse_event(body: bytes, headers: Mapping[str, str]) -> GatewayEvent | None:
    found = _parse(body, headers)
    return None if found is None else replace(found, account_ref=account_of(body))


def _parse(body: bytes, headers: Mapping[str, str]) -> GatewayEvent | None:
    try:
        doc = json.loads(body)
    except ValueError as error:
        raise MalformedEventError("not JSON") from error
    if not isinstance(doc, dict):
        raise MalformedEventError("not an object")
    kind = _KINDS.get(str(doc.get("event", "")))
    if kind is None:
        return None
    event_id = _text(headers.get(EVENT_ID_HEADER)) or _text(doc.get("id"))
    if event_id is None:
        raise MalformedEventError("no event id")
    occurred = _instant(doc.get("created_at"))
    found = doc.get("payload")
    payload: Mapping[str, Any] = found if isinstance(found, dict) else {}
    payment = _entity(payload, "payment")
    if kind == "captured":
        link = _entity(payload, "payment_link")
        qr = _entity(payload, "qr_code")
        return GatewayEvent(
            provider_event_id=event_id,
            kind=kind,
            occurred_at=_instant(payment.get("created_at")) or occurred or _missing_time(),
            reference=_text(link.get("reference_id")),
            link_ref=_text(link.get("id")) or _text(qr.get("id")),
            provider_payment_id=_text(payment.get("id")),
            amount_paise=_paise(payment.get("amount")),
            currency=_text(payment.get("currency")),
            method=_method(payment.get("method")),
        )
    if kind in ("link_expired", "link_cancelled"):
        link = _entity(payload, "payment_link")
        return GatewayEvent(
            provider_event_id=event_id,
            kind=kind,
            occurred_at=occurred or _missing_time(),
            reference=_text(link.get("reference_id")),
            link_ref=_text(link.get("id")),
        )
    if kind in ("refund_processed", "refund_failed"):
        refund = _entity(payload, "refund")
        return GatewayEvent(
            provider_event_id=event_id,
            kind=kind,
            occurred_at=_instant(refund.get("created_at")) or occurred or _missing_time(),
            provider_refund_id=_text(refund.get("id")),
            refund_reference=_text(refund.get("receipt")),
            provider_payment_id=_text(refund.get("payment_id")),
            amount_paise=_paise(refund.get("amount")),
        )
    if kind == "failed":
        return GatewayEvent(
            provider_event_id=event_id,
            kind=kind,
            occurred_at=_instant(payment.get("created_at")) or occurred or _missing_time(),
            provider_payment_id=_text(payment.get("id")),
            amount_paise=_paise(payment.get("amount")),
        )
    return GatewayEvent(provider_event_id=event_id, kind=kind, occurred_at=occurred or _missing_time())


def _entity(payload: Mapping[str, Any], name: str) -> Mapping[str, Any]:
    wrapper = payload.get(name)
    entity = wrapper.get("entity") if isinstance(wrapper, dict) else None
    return entity if isinstance(entity, dict) else {}


def _text(value: object) -> str | None:
    return value if isinstance(value, str) and 0 < len(value) <= _MAX_REF else None


def _paise(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def _method(value: object) -> str:
    return value if isinstance(value, str) and value in _METHODS else "other"


def _instant(value: object) -> datetime | None:
    if isinstance(value, int) and not isinstance(value, bool) and value > 0:
        return datetime.fromtimestamp(value, UTC)
    return None


def _missing_time() -> datetime:
    raise MalformedEventError("no event time")
