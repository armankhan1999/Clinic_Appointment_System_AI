"""The queue message envelope (P2-S03-T03; backend LLD 6.3, 8.1, 8.3; CTL-17).

Every message built from an outbox row carries a `tenant_id` attribute copied from `outbox_events.tenant_id`,
and the same tenant in its body. A consumer trusts a tenant only from a canonical, non-nil UUID attribute.
"""

import json
from datetime import UTC, datetime
from uuid import UUID

import pytest

from clinic.db.models import OutboxEvent
from clinic.shared.messaging.envelope import (
    EVENT_TYPE_ATTRIBUTE,
    TENANT_ID_ATTRIBUTE,
    Envelope,
    MalformedEnvelopeError,
    MessageTenantError,
    message_tenant,
    outbox_message,
    parse_envelope,
)

TENANT_A = UUID("00000000-0000-7000-8000-00000000000a")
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
    ],
)
def test_a_body_that_is_not_an_envelope_is_malformed(text: str) -> None:
    with pytest.raises(MalformedEnvelopeError) as caught:
        parse_envelope(text)
    assert "Asha Rao" not in str(caught.value)
