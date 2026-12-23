"""The webhook inbox keeps no Aadhaar number (NFR-PRIV-7): it is replaced in every string field before the
body is stored, and the phone and id fields, whose 91-prefixed 12 digits can pass the checksum, are kept."""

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
        {
            "from": PHONE,
            "id": "wamid.4",
            "type": "document",
            "document": {"id": "m2", "filename": f"aadhaar-{AADHAAR}.pdf", "mime_type": "application/pdf"},
        },
        {
            "from": PHONE,
            "id": "wamid.5",
            "type": "location",
            "location": {"latitude": 12.9, "longitude": 77.6, "name": AADHAAR, "address": f"Flat {AADHAAR}"},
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
                            "contacts": [{"wa_id": PHONE, "profile": {"name": f"Asha {AADHAAR}"}}],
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
    assert stored[3]["message"]["document"] == {
        "id": "m2",
        "filename": f"aadhaar-{MARK}.pdf",
        "mime_type": "application/pdf",
    }
    assert (stored[4]["message"]["location"]["name"], stored[4]["message"]["location"]["address"]) == (
        MARK,
        f"Flat {MARK}",
    )
    for body in stored:
        assert body["message"]["from"] == PHONE
        assert body["contacts"] == [{"wa_id": PHONE, "profile": {"name": f"Asha {MARK}"}}]
        assert body["metadata"]["display_phone_number"] == PHONE
    assert all("2346" not in routed.event.body.decode() for routed in events)


def test_a_telegram_update_is_scrubbed_in_text_only_and_kept_byte_for_byte_without_one() -> None:
    update = {
        "update_id": 7,
        "message": {
            "message_id": 1,
            "from": {"id": 42, "first_name": AADHAAR, "last_name": AADHAAR},
            "contact": {"phone_number": PHONE, "first_name": "Asha"},
            "text": f"Aadhaar {AADHAAR.replace(' ', '-')} please",
            "venue": {"title": AADHAAR, "address": f"Plot {AADHAAR}", "location": {"latitude": 1.0}},
            "document": {"file_id": "f1", "file_name": f"{AADHAAR}.jpg"},
        },
    }
    event = telegram_event("99", json.dumps(update).encode())
    assert event is not None
    stored = json.loads(event.body)
    assert stored["message"]["text"] == f"Aadhaar {MARK} please"
    assert stored["message"]["contact"]["phone_number"] == PHONE
    assert stored["message"]["from"] == {"id": 42, "first_name": MARK, "last_name": MARK}
    assert (stored["message"]["venue"]["title"], stored["message"]["venue"]["address"]) == (
        MARK,
        f"Plot {MARK}",
    )
    assert stored["message"]["document"] == {"file_id": "f1", "file_name": f"{MARK}.jpg"}

    plain = b'{"update_id": 8, "message": {"message_id": 2, "text": "hello"}}'
    kept = telegram_event("99", plain)
    assert kept is not None
    assert kept.body == plain


def test_a_whatsapp_status_keeps_its_recipient_phone() -> None:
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
                            "statuses": [{"id": "wamid.9", "status": "read", "recipient_id": PHONE}],
                        },
                    }
                ],
            }
        ],
    }
    [routed] = split_whatsapp(json.dumps(delivery).encode()).events
    assert json.loads(routed.event.body)["status"]["recipient_id"] == PHONE
