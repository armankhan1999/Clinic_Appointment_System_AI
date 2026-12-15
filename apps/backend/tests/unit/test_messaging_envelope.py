"""The queue message envelope (P2-S03-T03, P4-S02-T03; backend LLD 6.3, 8.1, 8.3; CTL-17).

Every message built from an outbox row carries a `tenant_id` attribute copied from `outbox_events.tenant_id`,
and the same tenant in its body. A consumer trusts a tenant only from a canonical, non-nil UUID attribute.
Every message also carries its event type and `schema_version`; one whose envelope is stored names only the
object that holds it.
"""

import json
from datetime import UTC, datetime
from uuid import UUID

import pytest

from clinic.db.models import OutboxEvent
from clinic.shared.messaging.envelope import (
    EVENT_TYPE_ATTRIBUTE,
    SCHEMA_VERSION_ATTRIBUTE,
    TENANT_ID_ATTRIBUTE,
    Envelope,
    EnvelopeHeader,
    MalformedEnvelopeError,
    MessageTenantError,
    message_schema,
    message_tenant,
    outbox_message,
    parse_document,
    parse_envelope,
    parse_header,
    parse_stored_envelope,
    payload_key,
    pointer_message,
    stored_envelope_key,
)

TENANT_A = UUID("00000000-0000-7000-8000-00000000000a")
TENANT_B = UUID("00000000-0000-7000-8000-00000000000b")
EVENT = UUID("0193f6c2-7b1e-7c4a-9d0e-2f5a1c3b8e47")
APPOINTMENT = UUID("0193f6c2-7b1d-7aa0-8c11-5e2f3a4b6c7d")
OCCURRED = datetime(2027, 1, 14, 4, 31, 7, 120000, tzinfo=UTC)
TRACEPARENT = "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01"
PAYLOAD = {"appointment_id": str(APPOINTMENT), "source": "bot", "start": "2027-01-15T05:00:00+00:00"}


def outbox_row(tenant_id: UUID | None = TENANT_A, **changes: object) -> OutboxEvent:
    row = OutboxEvent(
        id=EVENT,
        tenant_id=tenant_id,
        event_type="appointment.booked",
        event_version=1,
        aggregate_type="appointment",
        aggregate_id=APPOINTMENT,
        payload=dict(PAYLOAD),
        idempotency_key=str(EVENT),
        fifo_group=f"{TENANT_A}:{APPOINTMENT}",
        trace_context=TRACEPARENT,
        occurred_at=OCCURRED,
    )
    for name, value in changes.items():
        setattr(row, name, value)
    return row


def body(**changes: object) -> str:
    document: dict[str, object] = {
        "event_id": str(EVENT),
        "type": "appointment.booked",
        "version": 1,
        "tenant_id": str(TENANT_A),
        "occurred_at": OCCURRED.isoformat(),
        "aggregate": {"type": "appointment", "id": str(APPOINTMENT)},
        "traceparent": TRACEPARENT,
        "payload": PAYLOAD,
    }
    document.update(changes)
    return json.dumps(document)


# --- producing: the tenant attribute is copied from the outbox row ---


def test_a_message_from_an_outbox_row_carries_the_rows_tenant_as_an_attribute() -> None:
    message = outbox_message(outbox_row())
    assert dict(message.attributes) == {
        TENANT_ID_ATTRIBUTE: str(TENANT_A),
        EVENT_TYPE_ATTRIBUTE: "appointment.booked",
        SCHEMA_VERSION_ATTRIBUTE: "1",
    }
    assert json.loads(message.body) == json.loads(body())
    assert message.group_id == f"{TENANT_A}:{APPOINTMENT}"
    assert message.deduplication_id == str(EVENT)


def test_a_row_without_fifo_group_or_trace_gives_a_standard_message() -> None:
    built = outbox_message(outbox_row(fifo_group=None, trace_context=None))
    assert built.group_id is None
    assert json.loads(built.body)["traceparent"] is None


def test_a_row_without_a_tenant_never_becomes_a_message() -> None:
    with pytest.raises(ValueError, match="tenant"):
        outbox_message(outbox_row(tenant_id=None))


def test_a_row_without_its_commit_time_never_becomes_a_message() -> None:
    with pytest.raises(ValueError, match="occurred_at"):
        outbox_message(outbox_row(occurred_at=None))


# --- consuming: the tenant comes from the attribute only, and only in canonical form ---


def test_the_tenant_attribute_is_read_as_a_uuid() -> None:
    assert message_tenant({TENANT_ID_ATTRIBUTE: str(TENANT_A), "event_type": "x"}) == TENANT_A


def test_a_message_without_the_tenant_attribute_has_no_tenant() -> None:
    with pytest.raises(MessageTenantError) as caught:
        message_tenant({EVENT_TYPE_ATTRIBUTE: "appointment.booked"})
    assert caught.value.problem == "absent"


@pytest.mark.parametrize(
    "value",
    [
        "",
        "tenant-a",
        "+12025550150",
        str(TENANT_A).upper(),
        "{" + str(TENANT_A) + "}",
        "urn:uuid:" + str(TENANT_A),
        TENANT_A.hex,
        "00000000-0000-0000-0000-000000000000",
        f" {TENANT_A}",
    ],
)
def test_a_tenant_attribute_that_is_not_a_canonical_tenant_id_is_refused(value: str) -> None:
    with pytest.raises(MessageTenantError) as caught:
        message_tenant({TENANT_ID_ATTRIBUTE: value})
    assert caught.value.problem == "invalid"
    if value:
        assert value not in str(caught.value)  # the value is never echoed


def test_a_body_round_trips_into_an_envelope() -> None:
    assert parse_envelope(body()) == Envelope(
        event_id=EVENT,
        type="appointment.booked",
        version=1,
        tenant_id=TENANT_A,
        occurred_at=OCCURRED,
        aggregate_type="appointment",
        aggregate_id=APPOINTMENT,
        traceparent=TRACEPARENT,
        payload=PAYLOAD,
    )
    assert parse_envelope(outbox_message(outbox_row()).body) == parse_envelope(body())


@pytest.mark.parametrize(
    "text",
    [
        "not json",
        "[]",
        body(event_id="12"),
        body(type=7),
        body(version=0),
        body(version=True),
        body(tenant_id=None),
        body(tenant_id="tenant-a"),
        body(occurred_at="2027-01-14T04:31:07"),
        body(aggregate={"type": "appointment"}),
        body(traceparent=5),
        body(payload=["Asha Rao"]),
        body(payload={"appointment_id": 5}),
        json.dumps({"event_id": str(EVENT)}),
        "[" * 100_000,  # the JSON parser gives up on the nesting
    ],
    ids=lambda text: text[:40],
)
def test_a_body_that_is_not_an_envelope_is_malformed(text: str) -> None:
    with pytest.raises(MalformedEnvelopeError) as caught:
        parse_envelope(text)
    assert "Asha Rao" not in str(caught.value)


# --- the schema version travels as an attribute, so a consumer knows it before it reads a payload ---


def test_the_event_type_and_schema_version_are_read_from_the_attributes() -> None:
    message = outbox_message(outbox_row(event_version=2))
    assert message_schema(message.attributes) == ("appointment.booked", 2)


@pytest.mark.parametrize("version", [None, "", "0", "-1", "01", "1.0", " 1", "v1", "\u0967", "9" * 20])
def test_a_message_without_a_plain_version_number_names_no_schema(version: str | None) -> None:
    attributes = {EVENT_TYPE_ATTRIBUTE: "appointment.booked"}
    if version is not None:
        attributes[SCHEMA_VERSION_ATTRIBUTE] = version
    assert message_schema(attributes) is None


def test_a_message_without_an_event_type_names_no_schema() -> None:
    assert message_schema({SCHEMA_VERSION_ATTRIBUTE: "1"}) is None


def test_the_header_is_read_whatever_shape_the_payload_has() -> None:
    document = parse_document(body(version=7, payload=["a", {"new": "shape"}], aggregate=None))
    assert parse_header(document) == EnvelopeHeader(
        event_id=EVENT, type="appointment.booked", version=7, tenant_id=TENANT_A
    )


# --- a stored envelope: the message carries only the key of its object (P4-S02-AC5) ---


def test_the_object_key_is_under_the_tenants_prefix_and_named_by_the_event() -> None:
    assert str(payload_key(TENANT_A, EVENT)) == f"{TENANT_A}/messages/{EVENT}"


def test_a_pointer_message_carries_the_header_and_the_key_and_nothing_of_the_payload() -> None:
    pointer = pointer_message(outbox_row())
    assert json.loads(pointer.body) == {
        "event_id": str(EVENT),
        "type": "appointment.booked",
        "version": 1,
        "tenant_id": str(TENANT_A),
        "payload_object_key": f"{TENANT_A}/messages/{EVENT}",
    }
    inline = outbox_message(outbox_row())
    assert dict(pointer.attributes) == dict(inline.attributes)
    assert (pointer.group_id, pointer.deduplication_id) == (inline.group_id, inline.deduplication_id)


def pointer_body(**changes: object) -> str:
    document = json.loads(pointer_message(outbox_row()).body)
    document.update(changes)
    return json.dumps(document)


def key_in(text: str) -> object:
    document = parse_document(text)
    return stored_envelope_key(document, parse_header(document))


def test_an_inline_message_names_no_object_and_a_pointer_names_its_own() -> None:
    assert key_in(body()) is None
    assert key_in(pointer_body()) == payload_key(TENANT_A, EVENT)


def test_a_pointer_into_another_tenants_prefix_is_a_tenant_mismatch() -> None:
    with pytest.raises(MessageTenantError) as caught:
        key_in(pointer_body(payload_object_key=f"{TENANT_B}/messages/{EVENT}"))
    assert caught.value.problem == "mismatch"


@pytest.mark.parametrize(
    "key",
    [
        None,
        7,
        "",
        f"{TENANT_A}/messages/{APPOINTMENT}",  # another event's object
        f"{TENANT_A}/documents/{EVENT}",
        f"{TENANT_A}/messages/../../{TENANT_B}/messages/{EVENT}",
        f"{TENANT_A}/messages",
    ],
)
def test_a_pointer_to_anything_but_its_own_object_is_malformed(key: object) -> None:
    with pytest.raises(MalformedEnvelopeError):
        key_in(pointer_body(payload_object_key=key))


def test_a_message_with_both_a_payload_and_a_pointer_is_malformed() -> None:
    with pytest.raises(MalformedEnvelopeError):
        key_in(pointer_body(payload=PAYLOAD))


HEADER = EnvelopeHeader(event_id=EVENT, type="appointment.booked", version=1, tenant_id=TENANT_A)


def test_a_stored_envelope_is_read_as_the_inline_one_would_be() -> None:
    assert parse_stored_envelope(outbox_message(outbox_row()).body.encode(), HEADER) == parse_envelope(body())


def test_a_stored_envelope_of_another_tenant_is_a_tenant_mismatch() -> None:
    with pytest.raises(MessageTenantError) as caught:
        parse_stored_envelope(body(tenant_id=str(TENANT_B)).encode(), HEADER)
    assert caught.value.problem == "mismatch"


@pytest.mark.parametrize(
    "data",
    [
        body(event_id=str(APPOINTMENT)).encode(),
        body(type="appointment.cancelled").encode(),
        body(version=2).encode(),
        pointer_body().encode(),  # a pointer to a pointer is never followed
        b"\xff\xfe not utf-8",
        b"",
    ],
)
def test_a_stored_envelope_that_is_not_the_messages_own_is_malformed(data: bytes) -> None:
    with pytest.raises(MalformedEnvelopeError):
        parse_stored_envelope(data, HEADER)
