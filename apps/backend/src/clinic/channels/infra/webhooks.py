"""What the gateway stores from a verified WhatsApp or Telegram delivery (P4-S04-T02; backend LLD 7.6, 10.2,
10.3).

Only the shape is read here, never the meaning: the worker's processors do that.

WhatsApp (Meta's Cloud API webhook payload pages, read 19 Dec 2026): one delivery can
carry changes for several of our numbers, so it is split into one inbox row per message and per status, each
routed by `value.metadata.phone_number_id` and deduplicated by the message id (`wamid`), or `wamid:status` for
a status, since one message moves through sent, delivered and read. Each row keeps that change's metadata, the
sender's contact entry and the one message or status. A template's status change (`message_template_status_
update`, E03-S04-T02) is routed by the entry's id, the business account, whose route operations approve as
they approve a number's (Graph ids do not collide), and deduplicated by template id, event and time. Changes
for other fields (quality and account updates, E03-S11) are counted, not stored.

Telegram: the update is stored whole; `{bot_id}:{update_id}` is its event id (E03-S08-AC3).

Neither keeps an Aadhaar number (NFR-PRIV-7): before a body is stored, an Aadhaar number in any string
field is replaced with `[AADHAAR]`, so a field a provider adds later is scrubbed too. Only the identity,
routing and phone keys in `KEPT_KEYS` are left as sent: a 12-digit Indian phone number with its 91 prefix
can pass the Aadhaar checksum, and an id or hash must not change. A Telegram update without a number keeps
its own bytes; after a replacement its `entities` offsets past the number no longer line up, which no
processor reads.

A delivery that verifies but cannot be read is acknowledged and logged without its content: Meta and
Telegram would send the same bytes again, which cannot help.
"""

import json
import re
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final

import structlog

from clinic.shared.aadhaar import scrub_aadhaar
from clinic.shared.webhooks.inbox import InboundEvent

log = structlog.get_logger(__name__)

_PHONE_NUMBER_ID: Final = re.compile(r"[0-9]{1,32}")
_WAMID: Final = re.compile(r"[\x21-\x7e]{1,200}")  # printable ASCII, no spaces
_STATUS: Final = re.compile(r"[a-z_]{1,30}")
_BOT_ID: Final = re.compile(r"[0-9]{1,20}")
_UPDATE_KINDS: Final = re.compile(r"[a-z_]{1,40}")
_TEMPLATE_EVENT: Final = re.compile(r"[A-Z_]{1,40}")
TEMPLATE_FIELD: Final = "message_template_status_update"
# String fields left as sent: phone numbers, ids, routing keys, hashes and codes of WhatsApp and Telegram.
KEPT_KEYS: Final = frozenset(
    {
        *(
            "from",
            "wa_id",
            "recipient_id",
            "phone",
            "phone_number",
            "display_phone_number",
            "phone_number_id",
        ),
        *("id", "message_id", "update_id", "file_id", "file_unique_id", "media_id", "sha256", "mime_type"),
        *("timestamp", "date", "type", "status", "event", "field", "object", "messaging_product"),
        *("chat_instance", "inline_message_id", "business_connection_id", "language_code"),
    }
)


@dataclass(frozen=True, slots=True)
class RoutedEvent:
    """One event and the identity of our account that received it, for `InboundChannels`."""

    external_key: str
    event: InboundEvent


@dataclass(frozen=True, slots=True)
class WhatsAppDelivery:
    events: Sequence[RoutedEvent]
    skipped_changes: int  # other fields, or entries that could not be read


def _compact(value: Mapping[str, Any]) -> bytes:
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False).encode()


def scrubbed(value: Any, key: str | None = None) -> Any:
    """`value` with every Aadhaar number replaced in each string not under one of `KEPT_KEYS`."""
    if isinstance(value, dict):
        return {name: scrubbed(item, name) for name, item in value.items()}
    if isinstance(value, list):
        return [scrubbed(item, key) for item in value]
    if isinstance(value, str) and key not in KEPT_KEYS:
        return scrub_aadhaar(value)
    return value


def _dicts(value: object) -> Iterator[dict[str, Any]]:
    if isinstance(value, list):
        yield from (each for each in value if isinstance(each, dict))


def split_whatsapp(body: bytes) -> WhatsAppDelivery:
    try:
        delivery = json.loads(body)
    except ValueError:
        log.warning("webhook_unreadable", provider="whatsapp")
        return WhatsAppDelivery((), 0)
    if not isinstance(delivery, dict) or delivery.get("object") != "whatsapp_business_account":
        log.warning("webhook_unreadable", provider="whatsapp")
        return WhatsAppDelivery((), 0)
    events: list[RoutedEvent] = []
    skipped = 0
    for entry in _dicts(delivery.get("entry")):
        for change in _dicts(entry.get("changes")):
            value = change.get("value")
            if change.get("field") == TEMPLATE_FIELD and isinstance(value, dict):
                routed = _template_event(entry, value)
                if routed is None:
                    skipped += 1
                else:
                    events.append(routed)
                continue
            if change.get("field") != "messages" or not isinstance(value, dict):
                skipped += 1
                continue
            metadata = value.get("metadata")
            number_id = metadata.get("phone_number_id") if isinstance(metadata, dict) else None
            if not isinstance(number_id, str) or not _PHONE_NUMBER_ID.fullmatch(number_id):
                skipped += 1
            elif isinstance(metadata, dict):
                events.extend(_change_events(number_id, metadata, value))
    if skipped:
        log.info("webhook_changes_skipped", provider="whatsapp", count=skipped)
    return WhatsAppDelivery(tuple(events), skipped)


def _template_event(entry: dict[str, Any], value: dict[str, Any]) -> RoutedEvent | None:
    account, event, template_id = entry.get("id"), value.get("event"), value.get("message_template_id")
    if isinstance(template_id, int) and not isinstance(template_id, bool):
        template_id = str(template_id)
    if not (
        isinstance(account, str)
        and _PHONE_NUMBER_ID.fullmatch(account)
        and isinstance(event, str)
        and _TEMPLATE_EVENT.fullmatch(event)
        and isinstance(template_id, str)
        and _PHONE_NUMBER_ID.fullmatch(template_id)
    ):
        log.warning("webhook_event_unreadable", provider="whatsapp", event_type="template_status")
        return None
    body = _compact(scrubbed({"business_account_id": account, "template_status": value}))
    event_id = f"{template_id}:{event}:{entry.get('time')}"[:200]
    return RoutedEvent(account, InboundEvent("whatsapp", event_id, "template_status", body))


def _change_events(number_id: str, metadata: dict[str, Any], value: dict[str, Any]) -> Iterator[RoutedEvent]:
    contacts = list(_dicts(value.get("contacts")))
    for message in _dicts(value.get("messages")):
        wamid = message.get("id")
        if not isinstance(wamid, str) or not _WAMID.fullmatch(wamid):
            log.warning("webhook_event_unreadable", provider="whatsapp", event_type="message")
            continue
        sender = [each for each in contacts if each.get("wa_id") == message.get("from")]
        body = _compact(scrubbed({"metadata": metadata, "contacts": sender, "message": message}))
        yield RoutedEvent(number_id, InboundEvent("whatsapp", wamid, "message", body))
    for status in _dicts(value.get("statuses")):
        wamid, state = status.get("id"), status.get("status")
        if not (isinstance(wamid, str) and _WAMID.fullmatch(wamid)) or not (
            isinstance(state, str) and _STATUS.fullmatch(state)
        ):
            log.warning("webhook_event_unreadable", provider="whatsapp", event_type="status")
            continue
        body = _compact(scrubbed({"metadata": metadata, "status": status}))
        yield RoutedEvent(number_id, InboundEvent("whatsapp", f"{wamid}:{state}", "status", body))


def is_bot_id(value: str) -> bool:
    return _BOT_ID.fullmatch(value) is not None


def telegram_event(bot_id: str, body: bytes) -> InboundEvent | None:
    """The update as one inbox event, or None when it cannot be read."""
    try:
        update = json.loads(body)
    except ValueError:
        update = None
    if not isinstance(update, dict):
        log.warning("webhook_unreadable", provider="telegram")
        return None
    update_id = update.get("update_id")
    if not isinstance(update_id, int) or isinstance(update_id, bool) or update_id < 0:
        log.warning("webhook_unreadable", provider="telegram")
        return None
    kinds = [key for key in update if key != "update_id" and _UPDATE_KINDS.fullmatch(key)]
    kept = scrubbed(update)
    stored = body if kept == update else _compact(kept)
    return InboundEvent("telegram", f"{bot_id}:{update_id}", kinds[0] if kinds else None, stored)
