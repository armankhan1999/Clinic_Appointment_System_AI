"""DomainEvent and OutboxWriter (P4-S01-T02; backend LLD 6.6).

The row's tenant comes from the unit of work's context, never from the caller; the payload holds the event
schema's ids, codes and times only; the event id is the idempotency key; appointment events carry their FIFO
group; the current span becomes the traceparent. These tests inspect the staged row without a database;
P4-S01-AC1 against Postgres is in tests/integration/test_outbox.py.
"""

import dataclasses
from datetime import datetime
from types import MappingProxyType
from uuid import UUID
from zoneinfo import ZoneInfo

import pytest
from opentelemetry import trace
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from clinic.db.models import OutboxEvent
from clinic.shared.db.unit_of_work import UnitOfWork
from clinic.shared.events import APPOINTMENT_BOOKED, EventPayloadError, UnregisteredEventError
from clinic.shared.outbox import DomainEvent, OutboxWriter
from clinic.shared.tenancy import Actor, TenantContext

TENANT_A = UUID("00000000-0000-7000-8000-00000000000a")
TENANT_B = UUID("00000000-0000-7000-8000-00000000000b")
APPOINTMENT = UUID("0193f6c2-7b1d-7aa0-8c11-5e2f3a4b6c7d")
PATIENT = UUID("0193f6c2-7b1d-7aa0-8c11-5e2f3a4b6c7e")
DOCTOR = UUID("0193f6c2-7b1d-7aa0-8c11-5e2f3a4b6c7f")
START = datetime(2030, 1, 7, 9, 30, tzinfo=ZoneInfo("Asia/Kolkata"))
SPAN = trace.NonRecordingSpan(
    trace.SpanContext(
        trace_id=0x4BF92F3577B34DA6A3CE929D0E0E4736,
        span_id=0x00F067AA0BA902B7,
        is_remote=False,
        trace_flags=trace.TraceFlags(trace.TraceFlags.SAMPLED),
    )
)
TRACEPARENT = "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01"


def context(tenant_id: UUID = TENANT_A) -> TenantContext:
    return TenantContext(
        tenant_id=tenant_id,
        actor=Actor(kind="system", audit_id="tests.outbox"),
        source="job",
        request_id="req-outbox-0001",
    )


def booked_payload() -> dict[str, object]:
    return {
        "appointment_id": APPOINTMENT,
        "patient_id": PATIENT,
        "doctor_id": DOCTOR,
        "start": START,
        "source": "staff",
    }


def booked_event() -> DomainEvent:
    return DomainEvent.of(APPOINTMENT_BOOKED, APPOINTMENT, booked_payload())


def staged(session: AsyncSession) -> list[OutboxEvent]:
    rows = [row for row in session.new if isinstance(row, OutboxEvent)]
    assert len(rows) == len(session.new)
    return rows


def test_add_stages_one_outbox_row_carrying_the_contexts_tenant() -> None:
    session = AsyncSession()
    event_id = OutboxWriter(session, context(TENANT_A)).add(booked_event())

    [row] = staged(session)
    assert row.id == event_id
    assert event_id.version == 7
    assert row.tenant_id == TENANT_A
    assert (row.event_type, row.event_version) == ("appointment.booked", 1)
    assert (row.aggregate_type, row.aggregate_id) == ("appointment", APPOINTMENT)
    assert row.payload == {
        "appointment_id": str(APPOINTMENT),
        "patient_id": str(PATIENT),
        "doctor_id": str(DOCTOR),
        "start": "2030-01-07T04:00:00+00:00",
        "source": "staff",
    }
    assert row.idempotency_key == str(event_id)
    assert row.fifo_group == f"{TENANT_A}:{APPOINTMENT}"
    assert row.trace_context is None  # no span is active


def test_each_writer_stamps_its_own_units_tenant() -> None:
    session_a, session_b = AsyncSession(), AsyncSession()
    OutboxWriter(session_a, context(TENANT_A)).add(booked_event())
    OutboxWriter(session_b, context(TENANT_B)).add(booked_event())
    [row_a], [row_b] = staged(session_a), staged(session_b)
    assert (row_a.tenant_id, row_b.tenant_id) == (TENANT_A, TENANT_B)
    assert (row_a.fifo_group, row_b.fifo_group) == (f"{TENANT_A}:{APPOINTMENT}", f"{TENANT_B}:{APPOINTMENT}")


def test_a_caller_cannot_name_the_tenant() -> None:
    assert "tenant_id" not in {field.name for field in dataclasses.fields(DomainEvent)}
    with pytest.raises(EventPayloadError, match="tenant_id"):
        DomainEvent.of(APPOINTMENT_BOOKED, APPOINTMENT, {**booked_payload(), "tenant_id": TENANT_B})


def test_the_current_span_becomes_the_rows_traceparent() -> None:
    session = AsyncSession()
    with trace.use_span(SPAN):
        OutboxWriter(session, context()).add(booked_event())
    [row] = staged(session)
    assert row.trace_context == TRACEPARENT


def test_events_get_distinct_ids_in_creation_order() -> None:
    session = AsyncSession()
    writer = OutboxWriter(session, context())
    first, second = writer.add(booked_event()), writer.add(booked_event())
    assert first < second  # UUIDv7 is monotonic within a process; the relay reads in id order (LLD 8.3)
    assert {row.idempotency_key for row in staged(session)} == {str(first), str(second)}


def test_an_unregistered_event_type_is_refused() -> None:
    with pytest.raises(UnregisteredEventError):
        DomainEvent("appointment.created", 1, "appointment", APPOINTMENT, booked_payload())
    with pytest.raises(UnregisteredEventError):
        DomainEvent("appointment.booked", 2, "appointment", APPOINTMENT, booked_payload())


def test_an_aggregate_that_disagrees_with_the_schema_is_refused() -> None:
    with pytest.raises(EventPayloadError, match="aggregate"):
        DomainEvent("appointment.booked", 1, "patient", APPOINTMENT, booked_payload())


def test_a_payload_field_outside_the_events_schema_is_refused() -> None:
    with pytest.raises(EventPayloadError, match="full_name"):
        DomainEvent.of(APPOINTMENT_BOOKED, APPOINTMENT, {**booked_payload(), "full_name": "Asha Rao"})


def test_the_event_keeps_its_own_copy_of_the_payload() -> None:
    payload = booked_payload()
    event = DomainEvent.of(APPOINTMENT_BOOKED, APPOINTMENT, payload)
    payload["full_name"] = "Asha Rao"  # a later change by the producer does not reach the outbox
    session = AsyncSession()
    OutboxWriter(session, context()).add(event)
    [row] = staged(session)
    assert "full_name" not in row.payload
    assert isinstance(event.payload, MappingProxyType)


def test_the_unit_of_works_writer_exists_only_while_it_is_open() -> None:
    uow = UnitOfWork(async_sessionmaker(), context())
    with pytest.raises(RuntimeError, match="not open"):
        _ = uow.outbox
