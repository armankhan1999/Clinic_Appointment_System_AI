"""P6-S03-T05 (NFR-PRIV-7): an Aadhaar number never reaches storage, logs, traces or checkpoints."""

import json
from datetime import UTC, datetime

import pytest

from clinic.channels.app.inbound import _body
from clinic.channels.domain.messages import Address, InboundMessage
from clinic.shared.aadhaar import MARK, is_aadhaar, scrub_aadhaar

VALID = "234123412346"  # Verhoeff check digit holds; not a real person's number


def test_the_test_number_is_well_formed() -> None:
    assert is_aadhaar(VALID)
    assert not is_aadhaar(VALID[:-1] + "7")  # wrong check digit
    assert not is_aadhaar("1" + VALID[1:])  # cannot start with 0 or 1


@pytest.mark.parametrize(
    "written",
    [VALID, f"{VALID[:4]} {VALID[4:8]} {VALID[8:]}", f"{VALID[:4]}-{VALID[4:8]}-{VALID[8:]}"],
)
def test_an_aadhaar_number_is_replaced_however_it_is_grouped(written: str) -> None:
    assert scrub_aadhaar(f"My aadhaar is {written}, please update") == f"My aadhaar is {MARK}, please update"


def test_devanagari_digits_are_caught_too() -> None:
    devanagari = VALID.translate(str.maketrans("0123456789", "०१२३४५६७८९"))
    assert scrub_aadhaar(f"आधार {devanagari}") == f"आधार {MARK}"


@pytest.mark.parametrize(
    "text",
    [
        "Call me on 9876543210",  # a mobile number
        f"Ref {VALID[:-1]}7",  # twelve digits, wrong check digit
        f"Order 9{VALID}",  # part of a longer number
        f"{VALID[:4]} {VALID[4:8]}-{VALID[8:]}",  # mixed separators are not one number
    ],
)
def test_other_numbers_are_left_alone(text: str) -> None:
    assert scrub_aadhaar(text) == text


def test_an_inbound_message_is_sealed_without_its_aadhaar_number() -> None:
    message = InboundMessage(
        channel="telegram",
        account_key="bot-1",
        sender=Address("telegram", "1001"),
        provider_message_id="m-1",
        sent_at=datetime.now(UTC),
        kind="text",
        text=f"aadhaar {VALID}",
    )
    stored = json.loads(_body(message))
    assert VALID not in json.dumps(stored)
    assert stored["text"] == f"aadhaar {MARK}"
