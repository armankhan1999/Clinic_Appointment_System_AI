"""Provider events to the transport-neutral model, and the forward-only status rule (E03-S02-T03, E03-S08)."""

import json
from datetime import UTC, datetime
from typing import Any

import pytest

from clinic.channels.domain.messages import MAX_TEXT_CHARS, InboundMessage, StatusUpdate, moves_forward
from clinic.channels.infra.parsing import telegram_event, whatsapp_event

PHONE_ID = "106540352242922"
SENT = 1_766_200_000
CONTACT = "919800000001"


def wa(**change: Any) -> bytes:
    """One event as the gateway stores it (clinic.channels.infra.webhooks.split_whatsapp)."""
    event: dict[str, Any] = {
        "metadata": {"display_phone_number": "15550000000", "phone_number_id": PHONE_ID},
        "contacts": [{"profile": {"name": "Asha"}, "wa_id": CONTACT}],
        "message": {
            "from": CONTACT,
            "id": "wamid.A1",
            "timestamp": str(SENT),
            "type": "text",
            "text": {"body": "hi"},
        },
    }
    event.update(change)
    return json.dumps(event).encode()


def test_a_whatsapp_text_becomes_an_inbound_message_for_the_receiving_number() -> None:
    message = whatsapp_event(wa())
    assert isinstance(message, InboundMessage)
    assert (message.channel, message.account_key, message.provider_message_id) == (
        "whatsapp",
        PHONE_ID,
        "wamid.A1",
    )
    assert (message.kind, message.text, message.sender_name) == ("text", "hi", "Asha")
    assert message.sender.value == CONTACT
    assert message.sent_at == datetime.fromtimestamp(SENT, UTC)


def test_no_repr_of_an_inbound_message_shows_the_contact_the_name_or_the_text() -> None:
    message = whatsapp_event(wa())
    assert message is not None
    shown = repr(message) + repr(getattr(message, "sender", None))
    assert CONTACT not in shown
    assert "Asha" not in shown
    assert "'hi'" not in shown


def test_a_tapped_button_keeps_its_id_as_the_action() -> None:
    reply = {"type": "button_reply", "button_reply": {"id": "slot-0930", "title": "9:30"}}
    message = whatsapp_event(
        wa(
            message={
                "from": CONTACT,
                "id": "wamid.B",
                "timestamp": str(SENT),
                "type": "interactive",
                "interactive": reply,
            }
        )
    )
    assert isinstance(message, InboundMessage)
    assert (message.kind, message.action, message.text) == ("interactive", "slot-0930", "9:30")


def test_text_longer_than_the_limit_is_cut() -> None:
    long = {
        "from": CONTACT,
        "id": "wamid.L",
        "timestamp": str(SENT),
        "type": "text",
        "text": {"body": "x" * 9000},
    }
    message = whatsapp_event(wa(message=long))
    assert isinstance(message, InboundMessage)
    assert message.text is not None
    assert len(message.text) == MAX_TEXT_CHARS


@pytest.mark.parametrize(
    "message",
    [
        {
            "from": "not-a-number",
            "id": "wamid.X",
            "timestamp": str(SENT),
            "type": "text",
            "text": {"body": "x"},
        },
        {"from": CONTACT, "id": "wamid.X", "timestamp": "soon", "type": "text", "text": {"body": "x"}},
        {"from": CONTACT, "id": 7, "timestamp": str(SENT), "type": "text"},
        {"from": CONTACT, "id": "wamid.X", "timestamp": str(SENT), "type": "reaction"},
    ],
)
def test_malformed_or_unsupported_whatsapp_messages_are_none(message: dict[str, Any]) -> None:
    assert whatsapp_event(wa(message=message)) is None


@pytest.mark.parametrize("body", [b"", b"[]", b"{", json.dumps({"message": {}}).encode()])
def test_bodies_without_a_receiving_number_are_none(body: bytes) -> None:
    assert whatsapp_event(body) is None


def test_a_failed_status_keeps_its_error_code_and_pricing() -> None:
    status = {
        "id": "wamid.OUT",
        "status": "failed",
        "timestamp": str(SENT),
        "recipient_id": CONTACT,
        "errors": [{"code": 131026, "title": "Message undeliverable"}],
        "pricing": {"billable": False, "category": "utility"},
    }
    update = whatsapp_event(wa(status=status, message=None))
    assert update == StatusUpdate(
        channel="whatsapp",
        provider_message_id="wamid.OUT",
        status="failed",
        at=datetime.fromtimestamp(SENT, UTC),
        error_code="131026",
        pricing_category="utility",
        billable=False,
    )


def test_an_unknown_status_is_none() -> None:
    assert whatsapp_event(wa(status={"id": "wamid.OUT", "status": "deleted", "timestamp": str(SENT)})) is None


def update(**change: Any) -> bytes:
    body: dict[str, Any] = {
        "update_id": 10,
        "message": {
            "message_id": 5,
            "date": SENT,
            "chat": {"id": 4242, "type": "private"},
            "from": {"id": 4242, "first_name": "Ravi"},
            "text": "book",
        },
    }
    body.update(change)
    return json.dumps(body).encode()


def test_a_telegram_message_in_a_private_chat_becomes_an_inbound_message_for_the_bot() -> None:
    message = telegram_event("123456", update())
    assert isinstance(message, InboundMessage)
    assert (message.channel, message.account_key, message.provider_message_id) == (
        "telegram",
        "123456",
        "4242:5",
    )
    assert (message.kind, message.text, message.sender.value, message.sender_name) == (
        "text",
        "book",
        "4242",
        "Ravi",
    )


def test_a_telegram_button_press_is_an_interactive_message_with_its_data() -> None:
    callback = {
        "id": "cb77",
        "from": {"id": 4242, "first_name": "Ravi"},
        "data": "slot:0930",
        "message": {"message_id": 6, "date": SENT, "chat": {"id": 4242, "type": "private"}},
    }
    message = telegram_event("123456", update(message=None, callback_query=callback))
    assert isinstance(message, InboundMessage)
    assert (message.kind, message.action, message.provider_message_id) == (
        "interactive",
        "slot:0930",
        "cb:cb77",
    )


@pytest.mark.parametrize("chat_type", ["group", "supergroup", "channel"])
def test_telegram_chats_other_than_private_are_none(chat_type: str) -> None:
    body = update()
    data = json.loads(body)
    data["message"]["chat"]["type"] = chat_type
    assert telegram_event("123456", json.dumps(data).encode()) is None


@pytest.mark.parametrize(
    ("current", "new", "moves"),
    [
        ("queued", "sent", True),
        ("sent", "delivered", True),
        ("delivered", "read", True),
        ("read", "delivered", False),
        ("delivered", "sent", False),
        ("sent", "sent", False),
        ("queued", "failed", True),
        ("sent", "failed", True),
        ("delivered", "failed", False),
        ("failed", "delivered", False),
        ("failed", "read", False),
    ],
)
def test_statuses_only_move_forward_and_failed_is_terminal(current: str, new: Any, moves: bool) -> None:
    assert moves_forward(current, new) is moves
