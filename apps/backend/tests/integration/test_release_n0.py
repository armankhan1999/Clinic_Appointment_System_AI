"""Release N0 against Postgres (data LLD 4.5; P2-S02-T02, P2-S04-T01).

P2-S02-AC3: every Phase 1 path runs with tenant 1's context and no connection runs without it (the suite's
`session_factory` fixture also fails any test that logs `tenant_context_missing`). P2-S04-AC3/AC4 (rule M-10):
a duplicate answers 409, never 500, under the Phase 1 constraint names and under the per-tenant names that
revisions 0005 and 0018 give them; the per-tenant names are produced here by renaming the keys in the test
schema for the length of one test.
"""

import asyncio
import contextvars
import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime, time
from typing import Any, Literal, cast
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import event, insert, text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, AsyncSession, async_sessionmaker
from sqlalchemy.orm import Session, UOWTransaction
from structlog.testing import capture_logs
from telegram.ext import ContextTypes

from clinic.bot.telegram_app import BotApplication, schedule_jobs
from clinic.config import DbTarget, Settings
from clinic.db.models import Appointment
from clinic.db.session import make_engine
from clinic.domain.messages import Reply
from clinic.services.clinic_settings import ClinicSettingsService
from clinic.services.doctors import DoctorService
from clinic.services.notifications import NotificationService
from clinic.services.reminders import ReminderService
from clinic.shared.db import install_context_guard, tenant_session
from clinic.shared.observability import bind_entry_point
from clinic.shared.tenancy import TENANT_1_ID
from seed import run_seed

from .api_harness import add_staff, api_client, login
from .conftest import FixtureSession
from .factories import add_schedule, make_clinic_settings, make_doctor, make_patient

Factory = async_sessionmaker[AsyncSession]
IST = ZoneInfo("Asia/Kolkata")
NOW = datetime(2030, 1, 7, 11, 0, tzinfo=IST)  # Monday 11:00
pytestmark = pytest.mark.usefixtures("seeded_platform")
CONTEXT_QUERY = text("select current_setting('app.tenant_id', true), current_setting('app.actor', true)")


def at(day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(2030, 1, day, hour, minute, tzinfo=IST)


# --- P2-S02-AC3: tenant 1's context in Postgres, and no connection without it ---


async def test_a_service_transaction_runs_as_tenant_one_in_postgres(session_factory: Factory) -> None:
    async with tenant_session(session_factory) as session:
        row = (await session.execute(CONTEXT_QUERY)).one()
    assert tuple(row) == (str(TENANT_1_ID), "system:integration-test")


async def test_each_transaction_of_a_session_a_test_opens_runs_as_tenant_one(
    session_factory: Factory,
) -> None:
    async with session_factory() as session:
        first = (await session.execute(CONTEXT_QUERY)).one()
        await session.commit()
        second = (await session.execute(CONTEXT_QUERY)).one()
    assert first[0] == second[0] == str(TENANT_1_ID)


async def test_a_connection_used_without_the_context_is_reported_with_its_route(settings: Settings) -> None:
    engine = make_engine(DbTarget.test(settings), settings, null_pool=True)
    reported: list[str] = []
    install_context_guard(engine, on_miss=reported.append)
    try:
        with bind_entry_point("integration.no-context"):
            async with engine.connect() as conn:
                await conn.execute(text("select 1"))
                await conn.execute(text("select 2"))
    finally:
        await engine.dispose()
    assert reported == ["integration.no-context"]


class FakeSender:
    def __init__(self) -> None:
        self.sent: list[int] = []

    async def send(self, chat_id: int, reply: Reply) -> None:
        self.sent.append(chat_id)


class FakeJobQueue:
    def __init__(self) -> None:
        self.jobs: dict[str, Callable[[ContextTypes.DEFAULT_TYPE], Any]] = {}

    def run_repeating(self, callback: Any, *, interval: float, first: float, name: str) -> None:
        self.jobs[name] = callback


@dataclass
class FakeApplication:
    job_queue: FakeJobQueue


async def test_phase1_paths_run_as_tenant_one_without_tenant_context_missing(
    settings: Settings, session_factory: Factory, context_misses: list[str]
) -> None:
    # Script: the seed enters its own tenant 1 scope.
    await run_seed(session_factory, clinic_timezone="Asia/Kolkata", today=date(2030, 1, 7))
    await add_staff(session_factory, "admin", "admin")
    # HTTP: sign-in (no session yet), a staff read and an admin read.
    async with api_client(settings, session_factory, lambda: NOW) as client:
        await login(client, "admin")
        doctors = await client.get("/api/v1/doctors")
        faq = await client.get("/api/v1/faq")
    # Scheduled jobs, started from an empty context as the job queue does: no scope but their own.
    sender = FakeSender()
    clinic_settings = ClinicSettingsService(session_factory)
    queue = FakeJobQueue()
    schedule_jobs(
        cast(BotApplication, FakeApplication(queue)),
        ReminderService(session_factory, clinic_settings, sender, clock=lambda: NOW.astimezone(UTC)),
        NotificationService(session_factory, clinic_settings, sender, clock=lambda: NOW.astimezone(UTC)),
    )
    job_context = cast(ContextTypes.DEFAULT_TYPE, None)
    with capture_logs() as logs:
        for name in ("reminders", "outbox"):
            await asyncio.create_task(queue.jobs[name](job_context), context=contextvars.Context())
    assert doctors.status_code == 200
    assert faq.status_code == 200
    assert [e["event"] for e in logs if e["log_level"] == "error"] == []
    assert any(e["event"] == "reminder_run" for e in logs)
    assert context_misses == []


async def test_phase1_queries_filter_on_the_tenant(
    session_factory: Factory, test_engine: AsyncEngine
) -> None:
    """data LLD 2.8. Needs revision 0004's tenant_id on the Phase 1 models (dev, once 0004 is merged)."""
    async with session_factory() as session:
        await make_clinic_settings(session)
        await make_doctor(session, name="Dr. Meera Iyer")
        await session.commit()
    statements: list[str] = []

    def capture(_c: object, _cur: object, statement: str, *_rest: object) -> None:
        statements.append(" ".join(statement.split()))

    event.listen(test_engine.sync_engine, "before_cursor_execute", capture)
    try:
        doctors = await DoctorService(session_factory).list_active()
    finally:
        event.remove(test_engine.sync_engine, "before_cursor_execute", capture)
    assert [d.name for d in doctors] == ["Dr. Meera Iyer"]
    [query] = [s for s in statements if s.startswith("SELECT") and "FROM" in s and "doctors" in s]
    assert "doctors.tenant_id = " in query
    assert "doctor_schedules.tenant_id = " in query


# --- P2-S04-AC3/AC4: 409 under the Phase 1 and the per-tenant constraint names (rule M-10) ---

type Generation = Literal["phase1", "per_tenant"]
# (kind, table, Phase 1 name, per-tenant name): data LLD section 3 and 4.4.
SLOT_KEYS = [
    ("constraint", "appointments", "ex_appt_no_overlap", "ex_appointments_no_overlap"),
    ("index", "appointments", "ux_appt_doctor_start_booked", "ux_appointments_slot_active"),
]
USERNAME_KEYS = [("index", "staff_users", "ux_staff_users_username_lower", "ux_staff_users_tenant_username")]


def _rename(schema: str, kind: str, table: str, old: str, new: str) -> str:
    # Names come from the constant lists above, never from input.
    if kind == "index":
        return f'ALTER INDEX "{schema}"."{old}" RENAME TO "{new}"'
    return f'ALTER TABLE "{schema}"."{table}" RENAME CONSTRAINT "{old}" TO "{new}"'


async def _current_name(conn: AsyncConnection, schema: str, kind: str, names: tuple[str, str]) -> str:
    if kind == "index":
        query = (
            "select c.relname from pg_class c join pg_namespace n on n.oid = c.relnamespace "
            "where n.nspname = :s and c.relname = any(:names)"
        )
    else:
        query = (
            "select c.conname from pg_constraint c join pg_namespace n on n.oid = c.connamespace "
            "where n.nspname = :s and c.conname = any(:names)"
        )
    [name] = (await conn.execute(text(query), {"s": schema, "names": list(names)})).scalars().all()
    return str(name)


@asynccontextmanager
async def key_names(
    settings: Settings,
    migrator_engine: AsyncEngine,
    generation: Generation,
    keys: list[tuple[str, str, str, str]],
) -> AsyncIterator[None]:
    """Give the keys the generation's names for the block, whichever name the schema holds now (0005 gives
    the user-name key its per-tenant name, 0018 the slot keys), and put them back afterwards."""
    schema = settings.db_test_schema
    renamed: list[tuple[str, str, str, str]] = []
    async with migrator_engine.begin() as conn:
        for kind, table, phase1, per_tenant in keys:
            current = await _current_name(conn, schema, kind, (phase1, per_tenant))
            wanted = phase1 if generation == "phase1" else per_tenant
            if current != wanted:
                await conn.execute(text(_rename(schema, kind, table, current, wanted)))
                renamed.append((kind, table, current, wanted))
    try:
        yield
    finally:
        async with migrator_engine.begin() as conn:
            for kind, table, current, wanted in renamed:
                await conn.execute(text(_rename(schema, kind, table, wanted, current)))


@asynccontextmanager
async def slot_taken_at_flush(other_patient_id: uuid.UUID) -> AsyncIterator[None]:
    """Insert a booked appointment for the same doctor and start just before the service's own INSERT, in the
    same transaction, so the database key (not the service's earlier read) refuses the booking."""
    injected: list[bool] = []

    def inject(session: Session, _flush: UOWTransaction, _instances: object) -> None:
        new = [o for o in session.new if isinstance(o, Appointment)]
        if injected or not new:
            return
        injected.append(True)
        session.connection().execute(
            insert(Appointment).values(
                patient_id=other_patient_id,
                doctor_id=new[0].doctor_id,
                branch_id=new[0].branch_id,
                start_time=new[0].start_time,
                end_time=new[0].end_time,
                source="bot",
            )
        )

    event.listen(FixtureSession, "before_flush", inject)
    try:
        yield
    finally:
        event.remove(FixtureSession, "before_flush", inject)
    assert injected == [True]


@pytest.mark.parametrize("generation", ["phase1", "per_tenant"])
async def test_a_slot_taken_at_the_database_key_is_409_under_either_name(
    settings: Settings, session_factory: Factory, migrator_engine: AsyncEngine, generation: Generation
) -> None:
    async with session_factory() as session:
        await make_clinic_settings(session)
        doctor = await make_doctor(session, name="Dr. Meera Iyer")
        await add_schedule(session, doctor, 1, time(9), time(11))  # Tuesday
        other = await make_patient(session, name="Other Patient")
        await session.commit()
    await add_staff(session_factory, "riya", "receptionist")
    payload = {
        "doctor_id": str(doctor.id),
        "start": at(8, 10).isoformat(),
        "patient": {"full_name": "Ravi Kumar", "phone": "+1 202-555-0177", "verbal_consent": True},
    }
    async with (
        key_names(settings, migrator_engine, generation, SLOT_KEYS),
        api_client(settings, session_factory, lambda: NOW) as client,
    ):
        csrf = await login(client, "riya")
        async with slot_taken_at_flush(other.id):
            refused = await client.post("/api/v1/appointments", json=payload, headers=csrf)
    assert refused.status_code == 409, refused.text
    assert refused.json()["error"]["code"] == "SLOT_TAKEN"


@pytest.mark.parametrize("generation", ["phase1", "per_tenant"])
async def test_a_taken_username_is_409_under_either_name(
    settings: Settings, session_factory: Factory, migrator_engine: AsyncEngine, generation: Generation
) -> None:
    async with session_factory() as session:
        await make_clinic_settings(session)
        await session.commit()
    await add_staff(session_factory, "admin", "admin")
    await add_staff(session_factory, "riya", "receptionist")
    async with (
        key_names(settings, migrator_engine, generation, USERNAME_KEYS),
        api_client(settings, session_factory, lambda: NOW) as client,
    ):
        csrf = await login(client, "admin")
        duplicate = await client.post(
            "/api/v1/staff-users",
            json={
                "username": "Riya",
                "display_name": "Another Riya",
                "role": "receptionist",
                "password": "a long enough pass",
            },
            headers=csrf,
        )
    assert duplicate.status_code == 409, duplicate.text
    assert duplicate.json()["error"]["code"] == "CONFLICT"
