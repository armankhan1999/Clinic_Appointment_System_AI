"""The webhook inbox keeps no Aadhaar number (NFR-PRIV-7): it is replaced in a message's text fields before
the body is stored, and phone fields, whose 91-prefixed 12 digits can pass the checksum, are never touched."""

import json

from clinic.channels.infra.webhooks import split_whatsapp, telegram_event
from clinic.shared.aadhaar import MARK, is_aadhaar

AADHAAR = "2341 2341 2346"  # Verhoeff check digit holds; not a real person's number
PHONE = "919876543216"  # an Indian mobile number in WhatsApp's form that also passes the checksum


def test_the_phone_number_used_here_would_be_mistaken_for_an_aadhaar_number() -> None:
    assert is_aadhaar(PHONE)


def test_whatsapp_text_caption_and_reply_fields_are_scrubbed_and_phones_kept() -> None:
    messages = [
        {"from": PHONE, "id": "wamid.1", "type": "text", "text": {"body": f"My Aadhaar is {AADHAAR}"}},
        {"from": PHONE, "id": "wamid.2", "type": "image", "image": {"id": "m1", "caption": AADHAAR}},
        {
            "from": PHONE,
            "id": "wamid.3",
            "type": "interactive",
            "interactive": {"type": "button_reply", "button_reply": {"id": "b1", "title": AADHAAR}},
        },
    ]
    delivery = {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "id": "123",
                "changes": [
                    {
                        "field": "messages",
                        "value": {
                            "metadata": {"display_phone_number": PHONE, "phone_number_id": "555"},
                            "contacts": [{"wa_id": PHONE, "profile": {"name": "Asha"}}],
                            "messages": messages,
                        },
                    }
                ],
            }
        ],
    }
    events = split_whatsapp(json.dumps(delivery).encode()).events
    stored = [json.loads(routed.event.body) for routed in events]

    assert stored[0]["message"]["text"]["body"] == f"My Aadhaar is {MARK}"
    assert stored[1]["message"]["image"]["caption"] == MARK
    assert stored[2]["message"]["interactive"]["button_reply"]["title"] == MARK
    for body in stored:
        assert body["message"]["from"] == PHONE
        assert body["contacts"] == [{"wa_id": PHONE, "profile": {"name": "Asha"}}]
        assert body["metadata"]["display_phone_number"] == PHONE
    assert all("2346" not in routed.event.body.decode() for routed in events)


def test_a_telegram_update_is_scrubbed_in_text_only_and_kept_byte_for_byte_without_one() -> None:
    update = {
        "update_id": 7,
        "message": {
            "message_id": 1,
            "from": {"id": 42, "first_name": "Asha"},
            "contact": {"phone_number": PHONE, "first_name": "Asha"},
            "text": f"Aadhaar {AADHAAR.replace(' ', '-')} please",
        },
    }
    event = telegram_event("99", json.dumps(update).encode())
    assert event is not None
    stored = json.loads(event.body)
    assert stored["message"]["text"] == f"Aadhaar {MARK} please"
    assert stored["message"]["contact"]["phone_number"] == PHONE

    plain = b'{"update_id": 8, "message": {"message_id": 2, "text": "hello"}}'
    kept = telegram_event("99", plain)
    assert kept is not None
    assert kept.body == plain
