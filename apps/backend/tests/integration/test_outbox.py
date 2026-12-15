"""P4-S01-AC1 (P4-S01-T02): a booking commits its `appointment.booked` outbox row in the same transaction,
and a booking that rolls back leaves none.

Against Postgres with forced row-level security on `outbox_events` (revision 0004), as the app role. Every
test runs as tenant 1, as the Phase 1 edges do in release N0 (conftest `as_tenant_one`).
"""

import asyncio
import json
import uuid
from datetime import UTC, datetime, time
from zoneinfo import ZoneInfo

import pytest
from opentelemetry import trace
from sqlalchemy import ColumnClause, String, event, func, literal_column, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import Session, UOWTransaction

from clinic.db.models import Appointment, OutboxEvent, Patient
from clinic.domain.results import ResultCode
from clinic.services.booking import BookingService
from clinic.services.clinic_settings import ClinicSettingsService
from clinic.shared.db import UnitOfWork
from clinic.shared.events import APPOINTMENT_BOOKED
from clinic.shared.outbox import DomainEvent
from clinic.shared.tenancy import TENANT_1_ID, Actor, TenantContext

from .factories import add_schedule, make_clinic_settings, make_doctor, make_patient

Factory = async_sessionmaker[AsyncSession]
TENANT_B = uuid.UUID("00000000-0000-7000-8000-0000000000b2")
IST = ZoneInfo("Asia/Kolkata")
NOW = datetime(2030, 1, 7, 8, 0, tzinfo=IST)  # Monday 08:00
# A producer span (W3C trace context); only opentelemetry-api is installed, so the span records nothing.
SPAN = trace.NonRecordingSpan(
    trace.SpanContext(
        trace_id=0x4BF92F3577B34DA6A3CE929D0E0E4736,
        span_id=0x00F067AA0BA902B7,
        is_remote=False,
        trace_flags=trace.TraceFlags(trace.TraceFlags.SAMPLED),
    )
)
TRACEPARENT = "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01"
XMIN: ColumnClause[str] = literal_column("xmin::text", String)  # the inserting transaction's id


class InjectedCommitError(Exception):
    """Raised by a test listener after the booking's rows were written, so the transaction rolls back."""


def at(day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(2030, 1, day, hour, minute, tzinfo=IST)


async def _setup(
    session_factory: Factory, patients: int = 1
) -> tuple[list[uuid.UUID], uuid.UUID, BookingService]:
    async with session_factory() as session:
        await make_clinic_settings(session)
        doctor = await make_doctor(session, name="Dr. Meera Iyer")
        for weekday in (0, 1, 2, 3, 4):
            await add_schedule(session, doctor, weekday, time(9), time(11))
        ids = [(await make_patient(session)).id for _ in range(patients)]
        await session.commit()
    service = BookingService(session_factory, ClinicSettingsService(session_factory), clock=lambda: NOW)
    return ids, doctor.id, service


async def _outbox_rows(session_factory: Factory) -> list[OutboxEvent]:
    async with session_factory() as session:
        return list((await session.scalars(select(OutboxEvent).order_by(OutboxEvent.id))).all())


async def _count(session_factory: Factory, model: type[Appointment] | type[OutboxEvent]) -> int:
    async with session_factory() as session:
        return int(await session.scalar(select(func.count()).select_from(model)) or 0)


async def test_a_booking_commit_writes_its_appointment_booked_outbox_row(session_factory: Factory) -> None:
    [patient_id], doctor_id, service = await _setup(session_factory)
    with trace.use_span(SPAN):
        outcome = await service.book(
            patient_id=patient_id, doctor_id=doctor_id, slot_start=at(7, 9, 30), source="bot"
        )
    assert outcome.code == ResultCode.OK
    appointment_id = outcome.appointment_id
    assert appointment_id is not None

    [row] = await _outbox_rows(session_factory)
    assert row.tenant_id == TENANT_1_ID
    assert (row.event_type, row.event_version) == ("appointment.booked", 1)
    assert (row.aggregate_type, row.aggregate_id) == ("appointment", appointment_id)
    assert row.payload == {
        "appointment_id": str(appointment_id),
        "patient_id": str(patient_id),
        "doctor_id": str(doctor_id),
        "start": at(7, 9, 30).astimezone(UTC).isoformat(),
        "source": "bot",
    }
    assert row.idempotency_key == str(row.id)
    assert row.id.version == 7  # UUIDv7: the relay reads in id order (backend LLD 8.3)
    assert row.fifo_group == f"{TENANT_1_ID}:{appointment_id}"
    assert row.trace_context == TRACEPARENT
    assert (row.published_at, row.attempts, row.last_error) == (None, 0, None)

    async with session_factory() as session:
        patient = await session.get_one(Patient, patient_id)
        # Same commit: both rows carry the id of the transaction that inserted them.
        appointment_xmin = await session.scalar(
            select(XMIN).select_from(Appointment).where(Appointment.id == appointment_id)
        )
        outbox_xmin = await session.scalar(
            select(XMIN).select_from(OutboxEvent).where(OutboxEvent.id == row.id)
        )
    assert appointment_xmin is not None
    assert appointment_xmin == outbox_xmin
    serialised = json.dumps(row.payload)
    assert patient.full_name is not None
    assert patient.phone is not None
    assert patient.full_name not in serialised
    assert patient.phone.removeprefix("+") not in serialised


async def test_a_booking_that_rolls_back_leaves_no_outbox_row(session_factory: Factory) -> None:
    [patient_id], doctor_id, service = await _setup(session_factory)
    rows_inside_the_transaction: list[int] = []

    def fail_after_the_outbox_insert(session: Session, _flush: UOWTransaction) -> None:
        if any(isinstance(obj, OutboxEvent) for obj in session.new):
            count = session.connection().execute(select(func.count()).select_from(OutboxEvent)).scalar_one()
            rows_inside_the_transaction.append(count)
            raise InjectedCommitError

    event.listen(Session, "after_flush", fail_after_the_outbox_insert)
    try:
        with pytest.raises(InjectedCommitError):
            await service.book(
                patient_id=patient_id, doctor_id=doctor_id, slot_start=at(7, 9, 30), source="bot"
            )
    finally:
        event.remove(Session, "after_flush", fail_after_the_outbox_insert)

    assert rows_inside_the_transaction == [1]  # written by the booking's own transaction
    assert await _count(session_factory, OutboxEvent) == 0
    assert await _count(session_factory, Appointment) == 0


async def test_a_refused_booking_writes_no_outbox_row(session_factory: Factory) -> None:
    [patient_id], doctor_id, service = await _setup(session_factory)
    off_grid = await service.book(
        patient_id=patient_id, doctor_id=doctor_id, slot_start=at(7, 9, 7), source="bot"
    )
    assert off_grid.code == ResultCode.SLOT_UNAVAILABLE
    assert await _count(session_factory, OutboxEvent) == 0


async def test_parallel_bookings_for_one_slot_write_one_outbox_row_for_the_winner(
    session_factory: Factory,
) -> None:
    patients, doctor_id, service = await _setup(session_factory, patients=5)
    outcomes = await asyncio.gather(
        *(
            service.book(patient_id=p, doctor_id=doctor_id, slot_start=at(7, 9, 15), source="bot")
            for p in patients
        )
    )
    [winner] = [o for o in outcomes if o.code == ResultCode.OK]
    [row] = await _outbox_rows(session_factory)
    assert row.aggregate_id == winner.appointment_id


async def test_outbox_rows_are_visible_only_to_their_own_tenant(session_factory: Factory) -> None:
    [patient_id], doctor_id, service = await _setup(session_factory)
    await service.book(patient_id=patient_id, doctor_id=doctor_id, slot_start=at(7, 9, 30), source="bot")
    tenant_b = TenantContext(
        tenant_id=TENANT_B,
        actor=Actor(kind="system", audit_id="tests.outbox"),
        source="job",
        request_id="req-outbox-tenant-b",
    )
    other = uuid.uuid7()
    payload = {"appointment_id": other, "patient_id": uuid.uuid7(), "doctor_id": uuid.uuid7()}
    async with UnitOfWork(session_factory, tenant_b) as uow:
        b_event = uow.outbox.add(
            DomainEvent.of(APPOINTMENT_BOOKED, other, {**payload, "start": at(8, 9), "source": "staff"})
        )

    # A Core select names no mapped class, so only row-level security scopes it (data LLD 2.8).
    visible = select(OutboxEvent.__table__.c.id, OutboxEvent.__table__.c.tenant_id)
    async with session_factory() as session:  # tenant 1
        tenant_one_rows = (await session.execute(visible)).all()
    async with UnitOfWork(session_factory, tenant_b) as uow:
        tenant_b_rows = (await uow.session.execute(visible)).all()
    assert {row.tenant_id for row in tenant_one_rows} == {TENANT_1_ID}
    assert [(row.id, row.tenant_id) for row in tenant_b_rows] == [(b_event, TENANT_B)]
