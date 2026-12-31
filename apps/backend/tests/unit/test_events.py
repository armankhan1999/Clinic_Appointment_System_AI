"""The domain event registry (P4-S01-T02; backend LLD 6.2, 6.6, 8.2).

Every event type is registered with its schema version, and a payload may hold only the fields of its schema:
ids, short lower-case codes and aware times, never names, phone numbers or free text.
"""

import re
from datetime import UTC, datetime
from uuid import UUID
from zoneinfo import ZoneInfo

import pytest

from clinic.shared.events import (
    APPOINTMENT_BOOKED,
    EVENTS,
    EventPayloadError,
    EventSchema,
    UnregisteredEventError,
    event_schema,
    registry,
)

APPOINTMENT = UUID("0193f6c2-7b1d-7aa0-8c11-5e2f3a4b6c7d")
PATIENT = UUID("0193f6c2-7b1d-7aa0-8c11-5e2f3a4b6c7e")
DOCTOR = UUID("0193f6c2-7b1d-7aa0-8c11-5e2f3a4b6c7f")
START = datetime(2030, 1, 7, 9, 30, tzinfo=ZoneInfo("Asia/Kolkata"))


def booked_payload(**changes: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "appointment_id": APPOINTMENT,
        "patient_id": PATIENT,
        "doctor_id": DOCTOR,
        "start": START,
        "source": "bot",
    }
    payload.update(changes)
    return payload


def test_appointment_booked_version_1_is_registered_with_its_payload_schema() -> None:
    schema = event_schema("appointment.booked", 1)
    assert schema is APPOINTMENT_BOOKED
    assert schema.aggregate_type == "appointment"
    assert dict(schema.fields) == {
        "appointment_id": "id",
        "patient_id": "id",
        "doctor_id": "id",
        "start": "time",
        "source": "code",
    }
    # events-ordered groups appointment events by tenant and appointment (backend LLD 8.3, P4-S02-AC2).
    assert schema.fifo_key == "appointment_id"


@pytest.mark.parametrize(
    ("event_type", "version"),
    [("appointment.created", 1), ("appointment.booked", 2), ("appointment.booked", 0), ("", 1)],
)
def test_an_unregistered_type_or_version_is_refused(event_type: str, version: int) -> None:
    with pytest.raises(UnregisteredEventError):
        event_schema(event_type, version)


def test_a_payload_serialises_to_ids_codes_and_utc_times() -> None:
    assert APPOINTMENT_BOOKED.serialise(booked_payload()) == {
        "appointment_id": str(APPOINTMENT),
        "patient_id": str(PATIENT),
        "doctor_id": str(DOCTOR),
        "start": "2030-01-07T04:00:00+00:00",
        "source": "bot",
    }
    assert START.astimezone(UTC).isoformat() == "2030-01-07T04:00:00+00:00"


@pytest.mark.parametrize("field", ["full_name", "phone", "notes", "tenant_id", "reason"])
def test_a_field_outside_the_schema_is_refused(field: str) -> None:
    with pytest.raises(EventPayloadError) as caught:
        APPOINTMENT_BOOKED.serialise(booked_payload(**{field: "Asha Rao"}))
    assert field in str(caught.value)
    assert "Asha Rao" not in str(caught.value)


def test_a_missing_field_is_refused() -> None:
    payload = booked_payload()
    del payload["doctor_id"]
    with pytest.raises(EventPayloadError, match="doctor_id"):
        APPOINTMENT_BOOKED.serialise(payload)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("source", "Asha Rao"),
        ("source", "+12025550150"),
        ("source", "chest pain since this morning"),
        ("source", "BOT"),
        ("source", ""),
        ("source", "a" * 65),
        ("source", 7),
        ("appointment_id", str(APPOINTMENT)),  # an id is a UUID, not text that looks like one
        ("doctor_id", None),
        ("start", datetime(2030, 1, 7, 9, 30)),  # noqa: DTZ001  # the naive time under test
        ("start", "2030-01-07T04:00:00+00:00"),
    ],
)
def test_values_that_are_not_ids_codes_or_aware_times_are_refused(field: str, value: object) -> None:
    with pytest.raises(EventPayloadError) as caught:
        APPOINTMENT_BOOKED.serialise(booked_payload(**{field: value}))
    assert field in str(caught.value)
    if isinstance(value, str) and value:
        assert value not in str(caught.value)  # errors name the field, never the value


def test_every_registered_event_follows_the_catalogue_rules() -> None:
    assert EVENTS, "the registry is empty"
    for (event_type, version), schema in EVENTS.items():
        assert (schema.type, schema.version) == (event_type, version)
        # <aggregate>.<past-tense verb>, or <system>.<object>.requested (backend LLD 8.2)
        assert re.fullmatch(r"[a-z][a-z_]*(\.[a-z][a-z_]*){1,2}", event_type), event_type
        assert version >= 1
        assert re.fullmatch(r"[a-z][a-z_]*", schema.aggregate_type)
        assert schema.fields, event_type
        for name, kind in schema.fields.items():
            assert kind in ("id", "code", "time"), (event_type, name)
            assert name.endswith("_id") == (kind == "id"), (event_type, name)
        if schema.fifo_key is not None:
            assert schema.fields[schema.fifo_key] == "id"


def test_a_schema_must_be_well_formed() -> None:
    with pytest.raises(ValueError, match="fifo_key"):
        EventSchema("thing.happened", 1, "thing", {"thing_id": "id"}, ("events",), fifo_key="other_id")
    with pytest.raises(ValueError, match="version"):
        EventSchema("thing.happened", 0, "thing", {"thing_id": "id"}, ("events",))


def test_every_event_is_routed_to_queues_of_the_queue_table() -> None:
    """Backend LLD 8.2, last column. Routing is part of the registration, so no event can be left without."""
    assert {key: schema.queues for key, schema in EVENTS.items()} == {
        ("appointment.booked", 1): ("events-ordered",),
        ("session.revoked", 1): ("events",),
        ("job_run.started", 1): ("jobs",),
        ("maintenance_run.started", 1): ("jobs",),
        ("timer.fired", 1): ("jobs",),
        ("notification.queued", 1): ("notifications",),
        ("webhook.received", 1): ("inbox-messaging", "inbox-payments", "inbox-integration"),
        ("message.received", 1): ("agent-turns", "events-ordered"),
        ("message.status_changed", 1): ("notifications", "events"),
        ("tenant.settings_changed", 1): ("events",),
        ("branch.went_live", 1): ("events",),
        ("branch.deactivated", 1): ("events",),
        ("roster.changed", 1): ("events",),
        ("doctor.changed", 1): ("events",),
        ("leave.added", 1): ("events",),
        ("ai.usage_recorded", 1): ("metering",),
        ("person.registered", 1): ("events",),
        ("person.updated", 1): ("events",),
        ("message.queued", 1): ("notifications",),
        ("handoff.requested", 1): ("events",),
        ("emergency.detected", 1): ("events",),
        ("agent.turn_completed", 1): ("events",),
        ("payment.captured", 1): ("events-ordered", "render"),
        ("rights_request.export_requested", 1): ("exports",),
        ("erasure.approved", 1): ("erasure",),
        ("erasure.step_completed", 1): ("erasure",),
    }
    for queues, problem in (((), "queue"), (("Events",), "queue"), (("events", "events"), "twice")):
        with pytest.raises(ValueError, match=problem):
            EventSchema("thing.happened", 1, "thing", {"thing_id": "id"}, queues)


def test_an_event_on_a_fifo_queue_needs_the_id_that_groups_its_messages() -> None:
    """SQS refuses a FIFO message without a group, so the relay could never send the event."""
    with pytest.raises(ValueError, match="fifo_key"):
        EventSchema("thing.happened", 1, "thing", {"thing_id": "id"}, ("events", "events-ordered"))


def test_a_type_and_version_can_be_registered_only_once() -> None:
    copy = EventSchema("appointment.booked", 1, "appointment", {"appointment_id": "id"}, ("events",))
    with pytest.raises(ValueError, match=r"appointment\.booked"):
        registry(APPOINTMENT_BOOKED, copy)
