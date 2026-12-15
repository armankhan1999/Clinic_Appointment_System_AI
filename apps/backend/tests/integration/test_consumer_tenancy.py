"""P2-S03-AC4 and AC5 (P2-S03-T03) against Postgres with forced row-level security, as the app role.

AC4: an SQS-style message without a `tenant_id` attribute never reaches its handler and goes to the
dead-letter queue with reason `missing_tenant`, with an alert. AC5: a worker that handles tenant B's job right
after tenant A's sees only B's rows, because each job runs in its own transaction with its own tenant.

The queue is the local adapter behind the queue port. `outbox_events` (revision 0004, policy template T1,
forced) is the tenant table the handlers read: a Core select names no mapped class, so only row-level security
scopes what they see (data LLD 2.8).
"""

import json
from collections.abc import AsyncIterator, Iterator
from datetime import UTC, datetime, time
from pathlib import Path
from typing import Any
from uuid import UUID, uuid7
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import Connection, event, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from clinic.config import DbTarget, Settings
from clinic.db.models import Appointment, OutboxEvent
from clinic.db.session import connect_args
from clinic.domain.results import ResultCode
from clinic.services.booking import BookingService
from clinic.services.clinic_settings import ClinicSettingsService
from clinic.shared.db import POOLED_ROUTE, DbRouter, UnitOfWork
from clinic.shared.events import APPOINTMENT_BOOKED
from clinic.shared.local_object_store import LocalObjectStore
from clinic.shared.messaging.consumer import QueueConsumer, retry_ceiling_s
from clinic.shared.messaging.envelope import TENANT_ID_ATTRIBUTE, Envelope, outbox_message
from clinic.shared.messaging.local_queue import LocalQueue
from clinic.shared.messaging.queue import DEAD_LETTER_REASON_ATTRIBUTE, OutgoingMessage
from clinic.shared.observability import configure_logging
from clinic.shared.outbox import DomainEvent
from clinic.shared.tenancy import TENANT_1_ID, Actor, TenantContext, current_tenant

from .factories import add_schedule, make_clinic_settings, make_doctor, make_patient

Factory = async_sessionmaker[AsyncSession]
QUEUE = "events"
TENANT_A = UUID("00000000-0000-7000-8000-0000000000a1")
TENANT_B = UUID("00000000-0000-7000-8000-0000000000b2")
QUEUE_WAIT_S = 120.0  # the one-connection pool's wait; the remote database makes each job several round trips
IST = ZoneInfo("Asia/Kolkata")
VISIBLE = select(OutboxEvent.__table__.c.tenant_id)  # Core: row-level security alone decides the rows


def context(tenant_id: UUID) -> TenantContext:
    return TenantContext(
        tenant_id=tenant_id,
        actor=Actor(kind="system", audit_id="tests.consumer"),
        source="job",
        request_id=f"req-seed-{tenant_id.hex[-4:]}",
    )


@pytest.fixture
async def router(settings: Settings, clean_db: None) -> AsyncIterator[DbRouter]:
    """The app role over a pool of exactly one connection, so both jobs share one server session."""
    target = DbTarget.test(settings)
    engine = create_async_engine(
        target.url(settings),
        pool_size=1,
        max_overflow=0,
        pool_timeout=QUEUE_WAIT_S,
        pool_pre_ping=True,
        hide_parameters=True,
        connect_args=connect_args(target, settings, statement_cache_size=settings.db_statement_cache_size),
        execution_options={"schema_translate_map": {None: target.schema}},
    )
    router = DbRouter(engine)
    yield router
    await router.dispose()


@pytest.fixture
def statements(router: DbRouter) -> Iterator[list[str]]:
    """Every statement the router's engine runs during the test."""
    seen: list[str] = []

    def record(_conn: Connection, _cursor: object, statement: str, *_: object) -> None:
        seen.append(statement)

    sync_engine = router.engine_for(POOLED_ROUTE).sync_engine
    event.listen(sync_engine, "before_cursor_execute", record)
    yield seen
    event.remove(sync_engine, "before_cursor_execute", record)


async def seed_outbox_row(sessions: DbRouter | Factory, tenant_id: UUID) -> OutboxEvent:
    """One committed outbox row of `tenant_id`, read back as the relay would: in that tenant's transaction."""
    appointment = uuid7()
    payload = {
        "appointment_id": appointment,
        "patient_id": uuid7(),
        "doctor_id": uuid7(),
        "start": datetime(2030, 1, 7, 9, 30, tzinfo=UTC),
        "source": "staff",
    }
    async with UnitOfWork(sessions, context(tenant_id)) as uow:
        event_id = uow.outbox.add(DomainEvent.of(APPOINTMENT_BOOKED, appointment, payload))
    async with UnitOfWork(sessions, context(tenant_id)) as uow:
        return await uow.session.get_one(OutboxEvent, event_id)


@pytest.fixture
def objects(tmp_path: Path) -> LocalObjectStore:
    return LocalObjectStore(tmp_path)


class Observation:
    """What one job saw inside its own transaction."""

    def __init__(self, envelope: Envelope, tenants: set[UUID], setting: str, pid: int) -> None:
        self.envelope, self.tenants, self.setting, self.pid = envelope, tenants, setting, pid


class ObservingHandler:
    def __init__(self) -> None:
        self.seen: list[Observation] = []

    async def __call__(self, envelope: Envelope, uow: UnitOfWork) -> None:
        tenants = {row.tenant_id for row in await uow.session.execute(VISIBLE)}
        setting = (await uow.session.execute(text("select current_setting('app.tenant_id')"))).scalar_one()
        pid = (await uow.session.execute(text("select pg_backend_pid()"))).scalar_one()
        assert current_tenant().tenant_id == envelope.tenant_id
        self.seen.append(Observation(envelope, tenants, setting, pid))


# --- P2-S03-AC5: a job for B right after a job for A sees only B's rows ---


async def test_a_job_for_tenant_b_right_after_one_for_tenant_a_sees_only_b(
    router: DbRouter, objects: LocalObjectStore
) -> None:
    row_a = await seed_outbox_row(router, TENANT_A)
    row_b = await seed_outbox_row(router, TENANT_B)
    queue = LocalQueue()
    await queue.send(QUEUE, outbox_message(row_a))
    await queue.send(QUEUE, outbox_message(row_b))
    handler = ObservingHandler()
    worker = QueueConsumer(
        name="tests.observer", queue=QUEUE, port=queue, sessions=router, objects=objects, handler=handler
    )

    assert await worker.poll_once(max_messages=10, wait_seconds=0) == ["handled", "handled"]

    job_a, job_b = handler.seen
    assert (job_a.envelope.event_id, job_b.envelope.event_id) == (row_a.id, row_b.id)
    assert (job_a.tenants, job_a.setting) == ({TENANT_A}, str(TENANT_A))
    assert (job_b.tenants, job_b.setting) == ({TENANT_B}, str(TENANT_B))
    assert job_a.pid == job_b.pid, "both jobs must run on one pooled server session"
    # Each job's setting ended with its transaction: the shared session now holds no tenant.
    async with router.engine_for(POOLED_ROUTE).connect() as conn:
        after = (await conn.execute(text("select current_setting('app.tenant_id', true)"))).scalar_one()
        await conn.rollback()
    assert after in ("", None)
    assert await queue.receive(QUEUE, max_messages=10, wait_seconds=0) == []  # both deleted after commit


# --- P2-S03-AC4: no tenant attribute, no handler, a dead letter and an alert ---


async def test_a_message_without_a_tenant_attribute_is_dead_lettered_before_any_query(
    router: DbRouter,
    statements: list[str],
    objects: LocalObjectStore,
    capsys: pytest.CaptureFixture[str],
) -> None:
    row_a = await seed_outbox_row(router, TENANT_A)
    built = outbox_message(row_a)
    attributes = {k: v for k, v in built.attributes.items() if k != TENANT_ID_ATTRIBUTE}
    queue = LocalQueue()
    sent = await queue.send(QUEUE, OutgoingMessage(body=built.body, attributes=attributes))
    handler = ObservingHandler()
    worker = QueueConsumer(
        name="tests.observer", queue=QUEUE, port=queue, sessions=router, objects=objects, handler=handler
    )
    configure_logging("INFO")
    statements.clear()

    assert await worker.poll_once(max_messages=10, wait_seconds=0) == ["dead_lettered"]

    assert handler.seen == []
    assert statements == []  # no transaction was opened for it
    [dead] = queue.dead_letters(QUEUE)
    assert (dead.message_id, dead.attributes[DEAD_LETTER_REASON_ATTRIBUTE]) == (sent, "missing_tenant")
    events = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.startswith("{")]
    [alert] = [e for e in events if e["event"] == "queue_message_missing_tenant"]
    assert (alert["level"], alert["reason"], alert["problem"]) == ("critical", "missing_tenant", "absent")
    assert str(row_a.aggregate_id) not in json.dumps(alert)  # nothing from the body


# --- the booking's event reaches a consumer under the booking's tenant ---


async def test_a_booked_appointments_event_is_handled_under_its_tenant(
    session_factory: Factory, objects: LocalObjectStore
) -> None:
    async with session_factory() as session:
        await make_clinic_settings(session)
        doctor = await make_doctor(session)
        await add_schedule(session, doctor, 0, time(9), time(11))
        patient = await make_patient(session)
        await session.commit()
    now = datetime(2030, 1, 7, 8, 0, tzinfo=IST)
    booking = BookingService(session_factory, ClinicSettingsService(session_factory), clock=lambda: now)
    outcome = await booking.book(
        patient_id=patient.id,
        doctor_id=doctor.id,
        slot_start=datetime(2030, 1, 7, 9, 30, tzinfo=IST),
        source="bot",
    )
    assert outcome.code == ResultCode.OK
    async with UnitOfWork(session_factory, context(TENANT_1_ID)) as uow:
        row = await uow.session.scalar(select(OutboxEvent))
    assert row is not None
    queue = LocalQueue()
    await queue.send(QUEUE, outbox_message(row))
    statuses: list[tuple[UUID, str]] = []

    async def reread(envelope: Envelope, uow: UnitOfWork) -> None:
        # Payloads carry ids only; the handler re-reads the state it needs in its own unit of work (LLD 8.1).
        appointment = await uow.session.get_one(Appointment, UUID(envelope.payload["appointment_id"]))
        statuses.append((uow.context.tenant_id, appointment.status))

    worker = QueueConsumer(
        name="tests.reread",
        queue=QUEUE,
        port=queue,
        sessions=session_factory,
        objects=objects,
        handler=reread,
    )
    assert await worker.poll_once(max_messages=10, wait_seconds=0) == ["handled"]
    assert statuses == [(TENANT_1_ID, "booked")]


async def test_a_failing_handler_rolls_back_its_writes_and_leaves_the_message(
    router: DbRouter, objects: LocalObjectStore
) -> None:
    row_a = await seed_outbox_row(router, TENANT_A)
    now = 1000.0
    queue = LocalQueue(clock=lambda: now)
    await queue.send(QUEUE, outbox_message(row_a))

    async def write_then_fail(envelope: Envelope, uow: UnitOfWork) -> None:
        payload: dict[str, Any] = {
            "appointment_id": envelope.aggregate_id,
            "patient_id": uuid7(),
            "doctor_id": uuid7(),
            "start": datetime(2030, 1, 8, 9, 0, tzinfo=UTC),
            "source": "staff",
        }
        uow.outbox.add(DomainEvent.of(APPOINTMENT_BOOKED, envelope.aggregate_id, payload))
        await uow.session.flush()
        raise RuntimeError("handler bug")

    worker = QueueConsumer(
        name="tests.failing",
        queue=QUEUE,
        port=queue,
        sessions=router,
        objects=objects,
        handler=write_then_fail,
    )
    assert await worker.poll_once(max_messages=10, wait_seconds=0) == ["failed"]

    async with UnitOfWork(router, context(TENANT_A)) as uow:
        count = await uow.session.scalar(select(func.count()).select_from(OutboxEvent))
    assert count == 1  # only the seeded row: the handler's write rolled back
    now += retry_ceiling_s(1, 900.0)  # the longest its first retry can wait
    [again] = await queue.receive(QUEUE, max_messages=10, wait_seconds=0)
    assert again.receive_count == 2
