"""P2-S04-AC3 for appointment references, on Postgres as the app role (P2-S04-T10; data LLD 1.2, 3.4, 4.3).

Tenant 1 keeps Phase 1's sequence; every other tenant has its own gap-free series in `tenant_counters`. A
second tenant can exist only from revision 0009 on (gate G3, data LLD 4.2), when the Phase 1 tables take
tenant_id from the transaction's context instead of tenant 1's constant (4.5). Until 0009 ships, this module
gives the tables it writes that default itself and puts the old one back. All data is synthetic.
"""

import asyncio
import uuid
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import BigInteger, func, literal, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import (
    AsyncConnection,
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from structlog.testing import capture_logs

from clinic.config import DbTarget, Settings
from clinic.db.models import Appointment, Doctor, EmergencyAlert, Patient, StaffUser, TenantCounter
from clinic.db.session import connect_args, make_session_factory
from clinic.domain.results import ResultCode
from clinic.services.admin import AdminService
from clinic.services.booking import (
    DOUBLE_BOOKING_CONSTRAINTS,
    BookingOutcome,
    BookingService,
    constraint_name,
)
from clinic.services.clinic_settings import ClinicSettingsService, ClinicSettingsView
from clinic.services.patients import PatientService
from clinic.services.staff_auth import StaffAuthService, StaffPrincipal
from clinic.shared.db import tenant_session
from clinic.shared.db.counters import MissingCounterError, allocate_appointment_ref, format_reference
from clinic.shared.tenancy import TENANT_1_ID, Actor, TenantContext, tenant_scope
from seed import run_seed
from tests.e2e_support.common import add_appointments

from .factories import add_schedule, fictional_phone, make_appointment, make_doctor
from .test_tenant_foundation import schema_tx
from .test_tenant_keys import TENANT_B_ID, add_tenant_b_organisation

Factory = async_sessionmaker[AsyncSession]

TENANT_C_ID = uuid.UUID("0190a5f2-0000-7000-8000-00000000000c")
IST = ZoneInfo("Asia/Kolkata")
NOW = datetime(2030, 1, 7, 8, 0, tzinfo=IST)  # Monday 08:00
SLOT = timedelta(minutes=15)
# Revision 0009's default for the Phase 1 tables this module writes as another tenant.
CONTEXT_TABLES = (
    "doctors", "doctor_schedules", "doctor_leaves", "patients", "appointments", "notifications",
    "staff_users", "audit_log", "emergency_alerts",
)  # fmt: skip
CONCURRENT_BOOKINGS = 20
POOL_SIZE = 10  # what one API process opens: pool_size 5 plus max_overflow 5 (clinic/db/session.py)
QUEUE_WAIT_S = 120.0  # bookings wait longer for a connection here than in the app: the database is remote


def at(day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(2030, 1, day, hour, minute, tzinfo=IST)


def context(tenant_id: uuid.UUID) -> TenantContext:
    actor = Actor(kind="system", audit_id="tests.appointment_refs")
    return TenantContext(tenant_id=tenant_id, actor=actor, source="job", request_id="req-appointment-refs")


class FixedSettings(ClinicSettingsService):
    """Both tenants book under these rules: `clinic_settings` holds a single row until revision 0011."""

    async def get(self) -> ClinicSettingsView:
        return ClinicSettingsView(
            clinic_name="Demo Family Clinic",
            phone="+12025550100",
            address="12 Example Road",
            staff_hours_text="Monday to Saturday, 9:00 AM to 6:00 PM",
            tz=IST,
            emergency_number="112",
            emergency_phrases=(),
            cutoff_minutes=120,
            booking_window_days=30,
            max_upcoming_per_patient=3,
            max_per_doctor_per_day=1,
            morning_end=time(12),
            afternoon_end=time(17),
        )


@dataclass(frozen=True)
class Clinic:
    """One tenant's doctor (Monday to Friday, 9 to 5, 15-minute slots), patients, admin and services."""

    tenant_id: uuid.UUID
    factory: Factory
    doctor: Doctor
    patients: Sequence[uuid.UUID]
    admin: StaffPrincipal

    async def book(self, patient: int, start: datetime) -> BookingOutcome:
        with tenant_scope(context(self.tenant_id)):
            return await self._service().book(
                patient_id=self.patients[patient], doctor_id=self.doctor.id, slot_start=start, source="bot"
            )

    async def reschedule(self, patient: int, appointment_id: uuid.UUID, start: datetime) -> ResultCode:
        with tenant_scope(context(self.tenant_id)):
            outcome = await self._service().reschedule(
                patient_id=self.patients[patient], appointment_id=appointment_id, new_slot_start=start
            )
        return outcome.code

    async def leave(self, day: date) -> list[str]:
        """Record the doctor's leave, confirmed; returns the references of the bookings it cancelled."""
        auth = StaffAuthService(self.factory, secret=bytes(32))
        service = AdminService(self.factory, FixedSettings(self.factory), auth, clock=lambda: NOW)
        with tenant_scope(context(self.tenant_id)):
            _, cancelled = await service.create_leave(
                self.admin, self.doctor.id, day, "Conference", confirm_affected=True
            )
        return [row.reference for row in cancelled]

    async def delete_patient(self, patient: int) -> int:
        with tenant_scope(context(self.tenant_id)):
            return await PatientService(self.factory).delete_patient(self.patients[patient], now=NOW)

    def _service(self) -> BookingService:
        return BookingService(self.factory, FixedSettings(self.factory), clock=lambda: NOW)

    def appointment(self, patient: int, start: datetime, ref: str) -> Appointment:
        return Appointment(
            ref=ref, patient_id=self.patients[patient], doctor_id=self.doctor.id, start_time=start,
            end_time=start + SLOT, source="bot",
        )  # fmt: skip

    async def refs(self) -> list[str]:
        """Every appointment reference this tenant's own context can see."""
        with tenant_scope(context(self.tenant_id)):
            async with tenant_session(self.factory) as session:
                return list((await session.scalars(select(Appointment.ref).order_by(Appointment.ref))).all())

    async def statuses(self) -> dict[str, str]:
        with tenant_scope(context(self.tenant_id)):
            async with tenant_session(self.factory) as session:
                return {row.ref: row.status for row in (await session.scalars(select(Appointment))).all()}

    async def next_value(self) -> int | None:
        with tenant_scope(context(self.tenant_id)):
            async with tenant_session(self.factory) as session:
                return await session.scalar(select(TenantCounter.next_value))

    @asynccontextmanager
    async def head_of_queue(self) -> AsyncIterator[tuple[AsyncSession, str]]:
        """A transaction of this tenant that holds its counter row, as the first booking in the queue does."""
        with tenant_scope(context(self.tenant_id)):
            async with tenant_session(self.factory) as session:
                yield session, await allocate_appointment_ref(session)


async def open_clinic(factory: Factory, tenant_id: uuid.UUID, patients: int = 1) -> Clinic:
    with tenant_scope(context(tenant_id)):
        async with tenant_session(factory) as session:
            doctor = await make_doctor(session, name="Dr. Meera Iyer")
            for weekday in range(5):
                await add_schedule(session, doctor, weekday, time(9), time(17))
            rows = [
                Patient(
                    phone=fictional_phone(), full_name="Asha Rao", telegram_user_id=4001 + n,
                    consent_at=NOW, consent_source="telegram", registered_via="bot",
                )
                for n in range(patients)
            ]  # fmt: skip
            staff = StaffUser(
                username="leave.admin", display_name="Leave Admin", password_hash="x", role="admin"
            )
            session.add_all([*rows, staff])
            await session.flush()
            admin = StaffPrincipal(staff.id, staff.username, staff.display_name, "admin", uuid.uuid4())
            return Clinic(tenant_id, factory, doctor, [row.id for row in rows], admin)


def series(first: int, last: int) -> list[str]:
    return [f"APT-{number:06d}" for number in range(first, last + 1)]


async def wait_until_queued(session: AsyncSession, *waiting: asyncio.Task[Any]) -> None:
    """Until every task waits for a lock of `session`'s transaction, directly or behind another task."""
    # pg_locks is read live; pg_stat_activity stays as first read in a transaction and misses later sessions.
    queued = text(
        "with recursive waits as materialized (select distinct pid from pg_locks where not granted), "
        "queue as (select pg_backend_pid() as pid union select w.pid "
        "from waits w join queue q on q.pid = any(pg_blocking_pids(w.pid))) "
        "select count(*) - 1 from queue"
    )
    async with asyncio.timeout(20):
        while (await session.scalar(queued) or 0) < len(waiting):
            assert not any(task.done() for task in waiting), "a task finished without waiting"
            await asyncio.sleep(0.1)


async def insert_in_savepoint(session: AsyncSession, row: Appointment) -> None:
    async with session.begin_nested():
        session.add(row)
        await session.flush()


# --- schema state this module needs ---


async def set_default(conn: AsyncConnection, table: str, column: str, expression: str | None) -> str:
    """Set (or drop) a column default and return the one it replaces, as the catalog prints it."""
    # Names are constants of this module; `table` is qualified with the checked test schema.
    previous = (
        await conn.execute(
            text(
                "select pg_get_expr(d.adbin, d.adrelid) from pg_attrdef d join pg_attribute a "
                "on a.attrelid = d.adrelid and a.attnum = d.adnum "
                "where d.adrelid = to_regclass(:table) and a.attname = :column"
            ),
            {"table": table, "column": column},
        )
    ).scalar_one()
    action = "drop default" if expression is None else f"set default {expression}"
    await conn.execute(text(f"alter table {table} alter column {column} {action}"))
    return str(previous)


@asynccontextmanager
async def column_defaults(
    engine: AsyncEngine, schema: str, tables: Sequence[str], column: str, expression: str | None
) -> AsyncIterator[None]:
    names = [f'"{schema}".{table}' for table in tables]
    async with engine.begin() as conn:
        previous = {name: await set_default(conn, name, column, expression) for name in names}
    try:
        yield
    finally:
        async with engine.begin() as conn:
            for name, old in previous.items():
                await conn.execute(text(f"alter table {name} alter column {column} set default {old}"))


@pytest.fixture(scope="module")
async def tenant_id_from_context(settings: Settings, migrator_engine: AsyncEngine) -> AsyncIterator[None]:
    """Revision 0009's default, so a row belongs to the tenant of the transaction that writes it."""
    schema = settings.db_test_schema
    async with column_defaults(
        migrator_engine, schema, CONTEXT_TABLES, "tenant_id", f'"{schema}".current_tenant_id()'
    ):
        yield


@pytest.fixture
async def tenant_b(
    settings: Settings, session_factory: Factory, tenant_id_from_context: None, migrator_engine: AsyncEngine
) -> None:
    """Tenant B as onboarding will create it: its organisation and an appointment counter at 1."""
    async with schema_tx(migrator_engine, settings.db_test_schema, TENANT_B_ID) as conn:
        await add_tenant_b_organisation(conn)
        await conn.execute(
            text("insert into tenant_counters (counter, prefix) values ('appointment', 'APT')")
        )


# --- P2-S04-AC3: one series per tenant ---


async def test_ac3_a_second_tenant_starts_at_one_while_tenant_1_continues_its_phase1_series(
    session_factory: Factory, tenant_b: None
) -> None:
    """During the R0.1 deploy the previous release still inserts through the column default; both releases
    draw tenant 1's numbers from one sequence, so none is issued twice."""
    one = await open_clinic(session_factory, TENANT_1_ID, patients=2)
    other = await open_clinic(session_factory, TENANT_B_ID)

    async def previous_release(start: datetime) -> str:
        async with session_factory() as session:
            patient = await session.get_one(Patient, one.patients[0])
            row = await make_appointment(session, doctor=one.doctor, patient=patient, start=start)
            await session.commit()
            return row.ref

    tenant_1 = [await previous_release(at(8, 9))]
    tenant_1.append(str((await one.book(1, at(8, 10))).reference))
    first_of_b = await other.book(0, at(8, 9))
    tenant_1.append(await previous_release(at(9, 9)))
    tenant_1.append(str((await one.book(1, at(9, 10))).reference))

    assert (first_of_b.code, first_of_b.reference) == (ResultCode.OK, "APT-000001")
    assert tenant_1 == series(1, 4)
    assert await one.refs() == series(1, 4)
    assert await other.refs() == ["APT-000001"]
    assert await other.next_value() == 2


async def test_ac3_twenty_concurrent_bookings_in_each_tenant_get_distinct_numbers_without_a_gap(
    settings: Settings, session_factory: Factory, tenant_b: None
) -> None:
    target = DbTarget.test(settings)
    engine = create_async_engine(
        target.url(settings),
        pool_size=POOL_SIZE,
        max_overflow=0,
        pool_timeout=QUEUE_WAIT_S,
        hide_parameters=True,
        connect_args=connect_args(target, settings),
        execution_options={"schema_translate_map": {None: target.schema}},
    )
    try:
        factory = make_session_factory(engine)
        one, other = [
            await open_clinic(factory, tenant, CONCURRENT_BOOKINGS) for tenant in (TENANT_1_ID, TENANT_B_ID)
        ]
        # Twenty patients and twenty slots per tenant, 9:00 to 13:45; the tenants' bookings interleave.
        outcomes = await asyncio.gather(
            *(
                clinic.book(n, at(8, 9 + n // 4, 15 * (n % 4)))
                for n in range(CONCURRENT_BOOKINGS)
                for clinic in (one, other)
            )
        )
        assert [outcome.code for outcome in outcomes] == [ResultCode.OK] * (2 * CONCURRENT_BOOKINGS)
        expected = series(1, CONCURRENT_BOOKINGS)
        for clinic, booked in ((one, outcomes[::2]), (other, outcomes[1::2])):
            assert sorted(str(outcome.reference) for outcome in booked) == expected
            assert await clinic.refs() == expected
        assert await other.next_value() == CONCURRENT_BOOKINGS + 1
    finally:
        await engine.dispose()


# --- the counter row lock: no gap after a refusal, no deadlock ---


async def test_a_booking_refused_at_the_slot_key_gives_its_number_back(
    session_factory: Factory, tenant_b: None
) -> None:
    """A booking that passed its checks and then lost the slot while it waited for the counter is SLOT_TAKEN;
    its number returns with the rollback and the next booking takes it. The same for a reschedule."""
    clinic = await open_clinic(session_factory, TENANT_B_ID, patients=3)

    async with clinic.head_of_queue() as (session, ref):
        loser = asyncio.create_task(clinic.book(1, at(8, 9)))
        await wait_until_queued(session, loser)
        # A row that references the queued patient (an alert, a notification) does not wait for that booking.
        session.add(EmergencyAlert(patient_id=clinic.patients[1]))
        session.add(clinic.appointment(0, at(8, 9), ref))
    assert (await loser).code is ResultCode.SLOT_TAKEN
    booked = await clinic.book(1, at(8, 10))
    assert (booked.code, booked.reference) == (ResultCode.OK, "APT-000002")
    assert booked.appointment_id is not None

    async with clinic.head_of_queue() as (session, ref):
        move = asyncio.create_task(clinic.reschedule(1, booked.appointment_id, at(9, 9)))
        await wait_until_queued(session, move)
        session.add(clinic.appointment(2, at(9, 9), ref))
    assert await move is ResultCode.SLOT_TAKEN
    assert await clinic.reschedule(1, booked.appointment_id, at(9, 10)) is ResultCode.OK
    assert await clinic.refs() == series(1, 4)
    assert await clinic.next_value() == 5


async def test_the_head_of_the_queue_never_waits_for_a_reschedule_behind_it(
    session_factory: Factory, tenant_b: None
) -> None:
    """The counter comes before the first write. A reschedule that cancelled its old slot and then waited for
    the counter would hold up a booking of that slot at the slot keys: a deadlock."""
    clinic = await open_clinic(session_factory, TENANT_B_ID, patients=2)
    old = await clinic.book(0, at(8, 9))
    assert old.appointment_id is not None

    async with clinic.head_of_queue() as (session, ref):
        move = asyncio.create_task(clinic.reschedule(0, old.appointment_id, at(8, 11)))
        await wait_until_queued(session, move)
        session.add(EmergencyAlert(patient_id=clinic.patients[0]))
        await session.flush()
        with pytest.raises(IntegrityError) as refused:
            await insert_in_savepoint(session, clinic.appointment(1, at(8, 9), ref))  # the slot given up
        session.add(clinic.appointment(1, at(8, 10), ref))
    assert constraint_name(refused.value) in DOUBLE_BOOKING_CONSTRAINTS
    assert await move is ResultCode.OK
    assert await clinic.refs() == series(1, 3)


# --- the lock order between services: a doctor's leave, bookings, reschedules and deletions ---


async def test_a_leave_and_a_reschedule_of_the_same_doctor_do_not_deadlock(
    session_factory: Factory, tenant_b: None
) -> None:
    """Both lock the doctor before the appointment. A reschedule that held its appointment and met the doctor
    only at the new row's foreign key would wait for a leave that waits for that appointment."""
    clinic = await open_clinic(session_factory, TENANT_B_ID)
    old = await clinic.book(0, at(8, 9))
    assert old.appointment_id is not None

    async with clinic.head_of_queue() as (session, _):
        move = asyncio.create_task(clinic.reschedule(0, old.appointment_id, at(9, 9)))
        await wait_until_queued(session, move)
        leave = asyncio.create_task(clinic.leave(date(2030, 1, 8)))
        await wait_until_queued(session, move, leave)
    assert (await move, await leave) == (ResultCode.OK, [])


async def test_a_leave_waits_for_the_bookings_under_way_and_counts_them_as_affected(
    session_factory: Factory, tenant_b: None
) -> None:
    """At the doctor row: for a booking that is inserted but not committed, and for one that passed its checks
    and waits for its number."""
    clinic = await open_clinic(session_factory, TENANT_B_ID, patients=2)

    async with clinic.head_of_queue() as (session, ref):
        session.add(clinic.appointment(0, at(8, 9), ref))
        await session.flush()
        leave = asyncio.create_task(clinic.leave(date(2030, 1, 8)))
        await wait_until_queued(session, leave)
    assert await leave == [ref]

    async with clinic.head_of_queue() as (session, _):
        booking = asyncio.create_task(clinic.book(1, at(9, 9)))
        await wait_until_queued(session, booking)
        leave = asyncio.create_task(clinic.leave(date(2030, 1, 9)))
        await wait_until_queued(session, booking, leave)
    booked = await booking
    assert booked.code is ResultCode.OK
    assert await leave == [booked.reference]
    assert await clinic.statuses() == {ref: "cancelled", booked.reference: "cancelled"}


async def test_a_booking_or_reschedule_that_waited_for_a_leave_is_refused(
    session_factory: Factory, tenant_b: None
) -> None:
    """They wait at the doctor row before they check the slot, so the check reads the committed leave."""
    clinic = await open_clinic(session_factory, TENANT_B_ID, patients=3)
    affected = await clinic.book(0, at(8, 9))
    elsewhere = await clinic.book(1, at(9, 9))
    assert elsewhere.appointment_id is not None

    with tenant_scope(context(TENANT_B_ID)):
        async with tenant_session(session_factory) as session:
            await session.get_one(Appointment, affected.appointment_id, with_for_update=True)
            leave = asyncio.create_task(clinic.leave(date(2030, 1, 8)))
            await wait_until_queued(session, leave)  # it holds the doctor and waits for the booking
            booking = asyncio.create_task(clinic.book(2, at(8, 10)))
            move = asyncio.create_task(clinic.reschedule(1, elsewhere.appointment_id, at(8, 11)))
            await wait_until_queued(session, leave, booking, move)
    assert await leave == [affected.reference]
    assert (await booking).code is ResultCode.SLOT_UNAVAILABLE
    assert await move is ResultCode.SLOT_UNAVAILABLE
    assert await clinic.statuses() == {affected.reference: "cancelled", elsewhere.reference: "booked"}


async def test_a_leave_and_the_deletion_of_an_affected_patient_do_not_deadlock(
    session_factory: Factory, tenant_b: None
) -> None:
    """The deletion locks the patient and then waits for the booking the leave holds, so its patient lock must
    let the foreign key of the leave's notice pass."""
    clinic = await open_clinic(session_factory, TENANT_B_ID, patients=2)
    with tenant_scope(context(TENANT_B_ID)):
        async with tenant_session(session_factory) as session:
            session.add(clinic.appointment(0, at(8, 9), "APT-000009"))
            session.add(clinic.appointment(1, at(8, 10), "APT-000010"))
        async with tenant_session(session_factory) as session:
            await session.scalar(select(Appointment).where(Appointment.ref == "APT-000010").with_for_update())
            leave = asyncio.create_task(clinic.leave(date(2030, 1, 8)))
            await wait_until_queued(session, leave)  # it holds the 9:00 booking and waits for the 10:00 one
            deletion = asyncio.create_task(clinic.delete_patient(0))
            await wait_until_queued(session, leave, deletion)
    references = ["APT-000009", "APT-000010"]
    assert (await leave, await deletion) == (references, 0)
    assert await clinic.statuses() == dict.fromkeys(references, "cancelled")


# --- a missing counter fails the booking ---


async def test_a_tenant_without_a_counter_row_cannot_book_and_gets_none(
    settings: Settings,
    session_factory: Factory,
    tenant_id_from_context: None,
    migrator_engine: AsyncEngine,
) -> None:
    """Onboarding creates the row (E05-S01-T02); booking never does, and never takes another tenant's."""
    schema = settings.db_test_schema
    async with schema_tx(migrator_engine, schema, TENANT_B_ID) as conn:
        await add_tenant_b_organisation(conn)
    async with schema_tx(migrator_engine, schema, TENANT_C_ID) as conn:
        await conn.execute(
            text(
                "insert into organisations (tenant_id, legal_name, display_name, kind) "
                "values (:t, 'Lakeside Clinic', 'Lakeside Clinic', 'clinic')"
            ),
            {"t": TENANT_C_ID},
        )
        await conn.execute(
            text("insert into tenant_counters (counter, prefix) values ('appointment', 'APT')")
        )
    clinic = await open_clinic(session_factory, TENANT_B_ID)
    with capture_logs() as logs, pytest.raises(MissingCounterError):
        await clinic.book(0, at(8, 9))
    assert logs == [
        {
            "event": "tenant_counter_missing",
            "log_level": "error",
            "tenant_id": str(TENANT_B_ID),
            "counter": "appointment",
        }
    ]
    assert await clinic.refs() == []
    assert await clinic.next_value() is None
    with tenant_scope(context(TENANT_C_ID)):
        async with tenant_session(session_factory) as session:
            assert await session.scalar(select(TenantCounter.next_value)) == 1


# --- tenant 1 looks exactly as in Phase 1, and nothing relies on the column default ---


async def test_references_are_formatted_as_the_phase1_function_formats_them(
    settings: Settings, session_factory: Factory
) -> None:
    phase1 = getattr(func, settings.db_test_schema).format_appointment_ref
    numbers = (1, 42, 999_999, 1_000_000, 123_456_789)
    async with session_factory() as session:
        row = (await session.execute(select(*(phase1(literal(n, BigInteger)) for n in numbers)))).one()
    assert tuple(row) == tuple(format_reference("APT", n) for n in numbers)


async def test_every_insert_path_brings_its_own_reference(
    settings: Settings, session_factory: Factory, migrator_engine: AsyncEngine
) -> None:
    """With the default gone, as contract revision 0029 leaves the column, every insert path still works."""
    async with column_defaults(migrator_engine, settings.db_test_schema, ("appointments",), "ref", None):
        await run_seed(session_factory, clinic_timezone="Asia/Kolkata", today=date(2030, 1, 7))
        clinic = await open_clinic(session_factory, TENANT_1_ID)
        seeded = await clinic.refs()
        assert seeded == series(1, len(seeded))
        booked = await clinic.book(0, at(8, 9))
        assert booked.appointment_id is not None
        assert await clinic.reschedule(0, booked.appointment_id, at(9, 9)) is ResultCode.OK
        with tenant_scope(context(TENANT_1_ID)):
            async with tenant_session(session_factory) as session:
                patient = await session.get_one(Patient, clinic.patients[0])
                [e2e] = await add_appointments(
                    session, doctor=clinic.doctor, patient=patient, starts=[at(10, 9)], length=SLOT
                )
        assert e2e.ref == f"APT-{len(seeded) + 3:06d}"
        assert await clinic.refs() == series(1, len(seeded) + 3)
