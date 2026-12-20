"""Provider events to the transport-neutral model (E03-S02-T03, E03-S08; backend LLD 10.1, 10.2, 10.3).

Reads the one event the gateway stored (`clinic.channels.infra.webhooks`). Shapes, read 19 Dec 2026:
- WhatsApp messages carry `from`, `id`, `timestamp` (Unix seconds, as text) and `type`; text in
  `text.body`; a tapped reply button or list row in `interactive.button_reply` / `interactive.list_reply`
  with `id` and `title`. Statuses carry `id`, `status`, `timestamp`, `errors[]` when failed, and `pricing`.
- Telegram updates carry `message` (`message_id`, `date`, `chat.id`, `chat.type`, `text`, `from`) or
  `callback_query` (`data`, `from.id`, `message.chat`). Only private chats are served (Phase 1's rule).

Anything else, or anything malformed, is None: the processor marks the row ignored.
"""

import json
import re
from datetime import UTC, datetime
from typing import Any, Final, get_args

from clinic.channels.domain.messages import (
    MAX_TEXT_CHARS,
    Address,
    DeliveryStatus,
    InboundKind,
    InboundMessage,
    StatusUpdate,
)

_WA_ID: Final = re.compile(r"[0-9]{6,20}")
_CODE: Final = re.compile(r"[A-Za-z0-9_.:-]{1,60}")
_STATUSES: Final[dict[object, DeliveryStatus]] = {each: each for each in get_args(DeliveryStatus.__value__)}
_MEDIA: Final = frozenset({"image", "audio", "video", "document", "sticker"})


def _object(body: bytes) -> dict[str, Any] | None:
    try:
        value = json.loads(body)
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def _time(value: object) -> datetime | None:
    try:
        seconds = int(str(value))
    except ValueError:
        return None
    return datetime.fromtimestamp(seconds, UTC) if seconds > 0 else None


def _text(value: object) -> str | None:
    return value[:MAX_TEXT_CHARS] if isinstance(value, str) and value else None


def whatsapp_event(body: bytes) -> InboundMessage | StatusUpdate | None:
    event = _object(body)
    metadata = event.get("metadata") if event else None
    if (
        event is None
        or not isinstance(metadata, dict)
        or not isinstance(metadata.get("phone_number_id"), str)
    ):
        return None
    if isinstance(status := event.get("status"), dict):
        return _whatsapp_status(status)
    message = event.get("message")
    if not isinstance(message, dict):
        return None
    sender, wamid, sent_at = message.get("from"), message.get("id"), _time(message.get("timestamp"))
    if not (isinstance(sender, str) and _WA_ID.fullmatch(sender) and isinstance(wamid, str) and sent_at):
        return None
    names = [
        each.get("profile", {}).get("name")
        for each in event.get("contacts") or []
        if isinstance(each, dict) and isinstance(each.get("profile"), dict)
    ]
    kind: InboundKind
    text = action = None
    match message.get("type"):
        case "text":
            kind, text = "text", _text((message.get("text") or {}).get("body"))
        case "interactive":
            reply = message.get("interactive") or {}
            chosen = reply.get("button_reply") or reply.get("list_reply") or {}
            kind, text, action = "interactive", _text(chosen.get("title")), _text(chosen.get("id"))
        case "button":  # a template's quick reply; Not verified beyond `text`
            kind, text = "interactive", _text((message.get("button") or {}).get("text"))
        case "location":
            kind = "location"
        case media if media in _MEDIA:
            kind = "media"
        case _:
            return None
    return InboundMessage(
        channel="whatsapp",
        account_key=metadata["phone_number_id"],
        sender=Address("whatsapp", sender),
        provider_message_id=wamid,
        sent_at=sent_at,
        kind=kind,
        text=text,
        action=action,
        sender_name=_text(names[0]) if names else None,
    )


def _whatsapp_status(status: dict[str, Any]) -> StatusUpdate | None:
    wamid, state, at = status.get("id"), status.get("status"), _time(status.get("timestamp"))
    if not isinstance(wamid, str) or state not in _STATUSES or at is None:
        return None
    errors = status.get("errors")
    code = (
        str(errors[0].get("code"))
        if isinstance(errors, list) and errors and isinstance(errors[0], dict)
        else None
    )
    pricing = status.get("pricing")
    pricing = pricing if isinstance(pricing, dict) else {}
    category = pricing.get("category")
    return StatusUpdate(
        channel="whatsapp",
        provider_message_id=wamid,
        status=_STATUSES[state],
        at=at,
        error_code=code if code and _CODE.fullmatch(code) else None,
        pricing_category=category if isinstance(category, str) and _CODE.fullmatch(category) else None,
        billable=pricing.get("billable") if isinstance(pricing.get("billable"), bool) else None,
    )


def telegram_event(bot_id: str, body: bytes) -> InboundMessage | None:
    update = _object(body)
    if update is None:
        return None
    callback = update.get("callback_query")
    message = update.get("message") if not isinstance(callback, dict) else callback.get("message")
    if not isinstance(message, dict) or not isinstance(chat := message.get("chat"), dict):
        return None
    chat_id, message_id = chat.get("id"), message.get("message_id")
    if chat.get("type") != "private" or not isinstance(chat_id, int) or not isinstance(message_id, int):
        return None
    sent_at = _time(message.get("date"))
    if sent_at is None:
        return None
    sender = message.get("from") if not isinstance(callback, dict) else callback.get("from")
    first_name = sender.get("first_name") if isinstance(sender, dict) else None
    kind: InboundKind
    if isinstance(callback, dict):
        callback_id = callback.get("id")
        if not isinstance(callback_id, str):
            return None
        provider_id, kind, text, action = (
            f"cb:{callback_id}",
            "interactive",
            None,
            _text(callback.get("data")),
        )
    else:
        text = _text(message.get("text"))
        provider_id, kind, action = f"{chat_id}:{message_id}", "text" if text else "media", None
    return InboundMessage(
        channel="telegram",
        account_key=bot_id,
        sender=Address("telegram", str(chat_id)),
        provider_message_id=provider_id,
        sent_at=sent_at,
        kind=kind,
        text=text,
        action=action,
        sender_name=_text(first_name),
    )
