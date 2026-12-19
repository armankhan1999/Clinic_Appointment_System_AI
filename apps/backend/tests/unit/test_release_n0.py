"""Release N0 (data LLD 4.2, 4.5; P2-S02-T02, P2-S04-T01), checked without a database.

Every Phase 1 path opens a unit of work as tenant 1, a connection used without the tenant context is reported
as `tenant_context_missing` with its route, every ORM query carries `WHERE tenant_id = :tenant`, and the
Phase 1 and per-tenant constraint names mean the same refusal (rule M-10). Paths that would reach Postgres are
stopped at the connect attempt, where the tenant context in force is recorded. The Postgres side is in
tests/integration/test_release_n0.py.
"""

import json
import re
import sqlite3
import uuid
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass, replace
from datetime import date
from pathlib import Path
from typing import Any, cast
from uuid import UUID

import httpx
import pytest
from sqlalchemy import ForeignKey, create_engine, delete, event, func, select, text, update
from sqlalchemy.engine import Engine
from sqlalchemy.engine.interfaces import Dialect
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column
from telegram.ext import ContextTypes

from clinic.api.app import create_app
from clinic.api.deps import SESSION_COOKIE, ApiServices
from clinic.bot.telegram_app import BotApplication, schedule_jobs
from clinic.config import DbTarget
from clinic.db.session import make_engine, make_session_factory
from clinic.domain.messages import IncomingUser
from clinic.observability import configure_logging
from clinic.runtime import build_bot_runtime
from clinic.services.admin import TOPIC_TAKEN_CONSTRAINTS, USERNAME_TAKEN_CONSTRAINTS
from clinic.services.booking import DOUBLE_BOOKING_CONSTRAINTS, constraint_name
from clinic.services.notifications import NotificationService
from clinic.services.reminders import ReminderService
from clinic.services.staff_auth import StaffAuthService, StaffPrincipal, csrf_token_for
from clinic.shared.db import (
    POOLED_ROUTE,
    TENANT_FILTER_KEY,
    UnitOfWork,
    UnknownDbRouteError,
    install_context_guard,
    is_guarded,
    tenant_session,
)
from clinic.shared.db.tenant_context import SET_CONTEXT, context_parameters
from clinic.shared.errors import MissingTenantContext
from clinic.shared.observability import entry_point_var
from clinic.shared.tenancy import (
    TENANT_1_ID,
    Actor,
    TenantContext,
    current_tenant,
    tenant_one_context,
    tenant_one_scope,
)
from tests.e2e_support.common import _run as run_e2e_fixture

from ..phase1_roles import phase1_access
from .test_config import make_settings

BACKEND = Path(__file__).resolve().parents[2]
JOB = Actor(kind="system", audit_id="unit-test")
STRONG_PASSWORD = "correct horse battery staple 42"


class ConnectAttemptedError(Exception):
    """Raised by the do_connect listener so no network connection is ever opened."""


@dataclass(frozen=True)
class Seen:
    """The tenant context and entry point in force when a path first reached for a connection."""

    ctx: TenantContext | None
    entry: str | None


def record_connects(engine: AsyncEngine) -> list[Seen]:
    seen: list[Seen] = []

    def capture(_dialect: Dialect, _record: object, _cargs: list[Any], _cparams: dict[str, Any]) -> None:
        try:
            ctx: TenantContext | None = current_tenant()
        except MissingTenantContext:
            ctx = None
        seen.append(Seen(ctx, entry_point_var.get()))
        raise ConnectAttemptedError

    event.listen(engine.sync_engine, "do_connect", capture)
    return seen


@pytest.fixture
async def engine() -> AsyncIterator[AsyncEngine]:
    settings = make_settings(db_ssl="disable")
    engine = make_engine(DbTarget.test(settings), settings, null_pool=True)
    yield engine
    await engine.dispose()


@pytest.fixture
def sessions(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return make_session_factory(engine)


# --- tenant 1 (data LLD 4.3) ---


def test_tenant_one_has_the_fixed_version_7_id() -> None:
    assert UUID("00000000-0000-7000-8000-000000000001") == TENANT_1_ID
    assert (TENANT_1_ID.version, TENANT_1_ID.variant) == (7, uuid.RFC_4122)


def test_tenant_one_context_carries_the_edge_actor_and_source() -> None:
    ctx = tenant_one_context(source="job", actor=JOB, request_id="req-n0-0001")
    assert (ctx.tenant_id, ctx.source, ctx.actor, ctx.request_id) == (TENANT_1_ID, "job", JOB, "req-n0-0001")
    assert ctx.db_route == POOLED_ROUTE


def test_tenant_one_scope_names_the_entry_point_and_ends_with_the_block() -> None:
    with tenant_one_scope("job.unit-test", source="job", actor=JOB) as ctx:
        assert current_tenant() is ctx
        assert ctx.tenant_id == TENANT_1_ID
        assert entry_point_var.get() == "job.unit-test"
        assert 0 < len(ctx.request_id) <= 128
    with pytest.raises(MissingTenantContext):
        current_tenant()
    assert entry_point_var.get() is None


# --- the unit of work over a Phase 1 session factory ---


async def test_tenant_session_without_a_tenant_fails_before_opening_a_connection(
    engine: AsyncEngine, sessions: async_sessionmaker[AsyncSession]
) -> None:
    seen = record_connects(engine)
    with pytest.raises(MissingTenantContext):
        async with tenant_session(sessions):
            pytest.fail("the block must not run")
    assert seen == []


async def test_a_session_factory_serves_the_pooled_route_only(
    engine: AsyncEngine, sessions: async_sessionmaker[AsyncSession]
) -> None:
    seen = record_connects(engine)
    dedicated = replace(tenant_one_context(source="job", actor=JOB, request_id="r1"), db_route="dedicated:x")
    with pytest.raises(UnknownDbRouteError):
        async with UnitOfWork(sessions, dedicated):
            pytest.fail("the block must not run")
    assert seen == []


async def test_tenant_session_opens_its_transaction_on_the_factorys_engine_as_the_current_tenant(
    engine: AsyncEngine, sessions: async_sessionmaker[AsyncSession]
) -> None:
    seen = record_connects(engine)
    with (
        tenant_one_scope("job.unit-test", source="job", actor=JOB) as ctx,
        pytest.raises(ConnectAttemptedError),
    ):
        async with tenant_session(sessions):
            pytest.fail("the block must not run")
    assert seen == [Seen(ctx, "job.unit-test")]


# --- the explicit tenant filter (data LLD 2.8; backend LLD 6.4) ---


class FilterBase(DeclarativeBase):
    pass


class Ward(FilterBase):
    __tablename__ = "wards"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[uuid.UUID | None]
    name: Mapped[str]


class Bed(FilterBase):
    __tablename__ = "beds"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[uuid.UUID | None]
    ward_id: Mapped[int] = mapped_column(ForeignKey("wards.id"))
    label: Mapped[str]


class Holiday(FilterBase):
    """A table without tenant_id: nothing to filter."""

    __tablename__ = "holidays"
    id: Mapped[int] = mapped_column(primary_key=True)
    day: Mapped[date]


@pytest.fixture
def statements() -> Iterator[tuple[Engine, list[str]]]:
    engine = create_engine("sqlite://")
    FilterBase.metadata.create_all(engine)
    seen: list[str] = []

    def capture(_c: object, _cur: object, statement: str, *_rest: object) -> None:
        seen.append(" ".join(statement.split()))

    event.listen(engine, "before_cursor_execute", capture)
    yield engine, seen
    engine.dispose()


def tenant_filtered(statement: str, table: str) -> bool:
    return f"{table}.tenant_id = ?" in statement


def test_every_orm_query_in_a_unit_of_work_filters_each_tenant_owned_table(
    statements: tuple[Engine, list[str]],
) -> None:
    engine, seen = statements
    with Session(engine) as session:
        session.info[TENANT_FILTER_KEY] = TENANT_1_ID
        session.get(Ward, 1)
        session.execute(select(Bed.label, Ward.name).join(Ward, Ward.id == Bed.ward_id))
        session.scalar(select(func.count()).select_from(Bed).where(Bed.label == "B1"))
        session.execute(update(Ward).where(Ward.name == "East").values(name="West"))
        session.execute(delete(Bed).where(Bed.id.in_(select(Bed.id).where(Bed.label == "B9").limit(1))))
    get, join, count, upd, dele = seen
    assert tenant_filtered(get, "wards")
    assert tenant_filtered(join, "beds")
    assert tenant_filtered(join, "wards")
    assert tenant_filtered(count, "beds")
    assert upd.startswith("UPDATE wards")
    assert tenant_filtered(upd, "wards")
    assert dele.startswith("DELETE FROM beds")
    assert dele.count("beds.tenant_id = ?") == 2


def test_the_filter_binds_the_unit_of_works_tenant(statements: tuple[Engine, list[str]]) -> None:
    engine, _ = statements
    params: list[Any] = []
    event.listen(engine, "before_cursor_execute", lambda *a: params.append(a[3]))
    with Session(engine) as session:
        session.info[TENANT_FILTER_KEY] = TENANT_1_ID
        session.execute(select(Ward).where(Ward.name == "East"))
    assert TENANT_1_ID.hex in params[-1]


def test_tables_without_tenant_id_and_sessions_outside_a_unit_of_work_are_not_filtered(
    statements: tuple[Engine, list[str]],
) -> None:
    engine, seen = statements
    with Session(engine) as session:
        session.info[TENANT_FILTER_KEY] = TENANT_1_ID
        session.execute(select(Holiday))
    with Session(engine) as session:
        session.execute(select(Ward))
    assert all("tenant_id = ?" not in statement for statement in seen)


# --- the connection guard: tenant_context_missing (gate G2) ---


@pytest.fixture
def guarded() -> Iterator[tuple[Engine, list[str]]]:
    engine = create_engine("sqlite://")

    @event.listens_for(engine, "connect")
    def add_set_config(dbapi_connection: sqlite3.Connection, _record: object) -> None:
        dbapi_connection.create_function("set_config", 3, lambda _name, value, _local: value)

    misses: list[str] = []
    install_context_guard(engine, on_miss=misses.append)
    yield engine, misses
    engine.dispose()


def set_context_parameters() -> dict[str, str]:
    return context_parameters(tenant_one_context(source="job", actor=JOB, request_id="req-n0-0002"))


def log_events(captured: str) -> list[dict[str, Any]]:
    return [json.loads(line) for line in captured.splitlines() if line.strip().startswith("{")]


def test_statements_after_the_context_statement_are_not_reported(guarded: tuple[Engine, list[str]]) -> None:
    engine, misses = guarded
    with engine.connect() as conn:
        conn.execute(SET_CONTEXT, set_context_parameters())
        conn.execute(text("select 1"))
        conn.commit()
    assert misses == []


def test_a_connection_used_without_the_context_is_reported_once_per_transaction_with_its_route(
    guarded: tuple[Engine, list[str]], capsys: pytest.CaptureFixture[str]
) -> None:
    engine, misses = guarded
    configure_logging("INFO")
    with tenant_one_scope("job.unit-test", source="job", actor=JOB), engine.connect() as conn:
        conn.execute(text("select 1"))
        conn.execute(text("select 2"))
        conn.commit()
    assert misses == ["job.unit-test"]
    [missing] = [e for e in log_events(capsys.readouterr().out) if e["event"] == "tenant_context_missing"]
    assert (missing["level"], missing["route"], missing["source"]) == ("error", "job.unit-test", "connection")
    assert "select" not in json.dumps(missing).lower()


def test_each_transaction_needs_its_own_context_statement(guarded: tuple[Engine, list[str]]) -> None:
    engine, misses = guarded
    with engine.connect() as conn:
        conn.execute(SET_CONTEXT, set_context_parameters())
        conn.commit()
        conn.execute(text("select 1"))  # a new transaction after the commit
        conn.rollback()
        conn.execute(SET_CONTEXT, set_context_parameters())
        conn.rollback()
        conn.execute(text("select 2"))
        conn.commit()
    assert misses == ["unknown", "unknown"]


def test_a_connection_lost_in_a_transaction_keeps_its_own_error(guarded: tuple[Engine, list[str]]) -> None:
    """Callers answer an outage by its type (503, pause the worker), so the rollback must not replace it."""
    engine, misses = guarded
    lost = OperationalError("select 1", None, Exception("connection closed"), connection_invalidated=True)

    def lose_the_connection() -> None:
        with engine.begin() as conn:
            conn.execute(SET_CONTEXT, set_context_parameters())
            conn.invalidate()
            raise lost

    with pytest.raises(OperationalError) as caught:
        lose_the_connection()
    assert caught.value is lost

    with engine.begin() as conn:  # the new connection does not inherit the mark
        conn.execute(text("select 1"))
    assert misses == ["unknown"]


def test_an_engine_is_guarded_once() -> None:
    engine = create_engine("sqlite://")
    assert not is_guarded(engine)
    install_context_guard(engine)
    assert is_guarded(engine)
    with pytest.raises(RuntimeError, match="already"):
        install_context_guard(engine)


# --- the edges: HTTP request, bot update, scheduled job, script, E2E fixture ---


def asgi_client(app: Any, **kwargs: Any) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver", **kwargs)


# FastAPI 0.162 reports an included router's route template without the include prefix (/api/v1); the
# tenant_context_missing lines of shared/problems.py name routes the same way.
@pytest.mark.parametrize(
    ("method", "path", "route"),
    [
        ("POST", "/api/v1/auth/login", "/auth/login"),  # routes_auth, before any session exists
        ("GET", "/api/v1/doctors", "/doctors"),  # routes_staff
        ("GET", "/api/v1/faq", "/faq"),  # routes_admin
    ],
)
async def test_each_phase1_router_reaches_the_database_as_tenant_one_on_a_guarded_engine(
    method: str, path: str, route: str
) -> None:
    app = create_app(make_settings(db_ssl="disable"))
    engine = app.state.services.session_factory.kw["bind"]
    assert is_guarded(engine)
    seen = record_connects(engine)
    body = {"username": "reception1", "password": STRONG_PASSWORD} if method == "POST" else None
    async with asgi_client(app, cookies={SESSION_COOKIE: "session-token-for-unit-test"}) as client:
        response = await client.request(method, path, json=body)
    assert response.status_code == 500  # the connect attempt was stopped
    assert seen
    for one in seen:
        assert one.ctx is not None
        assert (one.ctx.tenant_id, one.ctx.source, one.entry) == (TENANT_1_ID, "staff", route)


async def test_readiness_probes_the_database_as_tenant_one() -> None:
    seen: list[Seen] = []

    async def probe() -> bool:
        seen.append(Seen(current_tenant(), entry_point_var.get()))
        return True

    async with asgi_client(create_app(make_settings(), readiness=probe)) as client:
        response = await client.get("/readyz")
    assert response.status_code == 200
    [only] = seen
    assert only.ctx is not None
    assert only.entry == "/readyz"
    assert (only.ctx.tenant_id, only.ctx.source, only.ctx.actor.label) == (
        TENANT_1_ID,
        "staff",
        "system:staff-api",
    )
    assert only.ctx.request_id == response.headers["X-Request-ID"]


class FakeAuth:
    """Stands in for the staff session store; records the tenant context each call runs under."""

    def __init__(self, principal: StaffPrincipal) -> None:
        self.principal = principal
        self.seen: list[tuple[str, TenantContext]] = []

    async def authenticate(self, _token: str, *, touch: bool) -> StaffPrincipal:
        self.seen.append(("authenticate", current_tenant()))
        return self.principal

    async def logout(self, _session_id: UUID) -> None:
        self.seen.append(("logout", current_tenant()))


async def test_a_signed_in_request_runs_as_tenant_one_with_the_staff_user_as_actor() -> None:
    user_id = UUID("0193f6c2-7d1e-7000-8000-0000000000aa")
    principal = StaffPrincipal(
        user_id, "reception1", "Reception", "receptionist", uuid.uuid4(), access=phase1_access("receptionist")
    )
    auth = FakeAuth(principal)
    app = create_app(make_settings())
    services: ApiServices = app.state.services
    app.state.services = replace(services, auth=cast(StaffAuthService, auth))
    token = "session-token-for-unit-test"
    async with asgi_client(app, cookies={SESSION_COOKIE: token}) as client:
        response = await client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": csrf_token_for(token)})
    assert response.status_code == 204
    (_, before), (_, after) = auth.seen
    assert (before.tenant_id, before.actor.label) == (TENANT_1_ID, "system:staff-api")
    assert (after.tenant_id, after.actor.label, after.source) == (TENANT_1_ID, f"staff:{user_id}", "staff")
    assert after.request_id == before.request_id == response.headers["X-Request-ID"]


async def test_a_bot_update_runs_as_tenant_one_on_a_guarded_engine() -> None:
    runtime = build_bot_runtime(make_settings(db_ssl="disable"))
    try:
        assert is_guarded(runtime.engine)
        seen = record_connects(runtime.engine)
        replies = await runtime.conversation.handle_text(IncomingUser(424242), "hello")
    finally:
        await runtime.close()
    assert replies
    assert "Sorry, something went wrong" in replies[0].text
    assert seen
    for one in seen:
        assert one.ctx is not None
        assert one.entry == "bot.conversation"
        assert (one.ctx.tenant_id, one.ctx.source, one.ctx.actor.label) == (
            TENANT_1_ID,
            "channel",
            "system:telegram-bot",
        )


class FakeJobQueue:
    def __init__(self) -> None:
        self.jobs: dict[str, Any] = {}

    def run_repeating(self, callback: Any, *, interval: float, first: float, name: str) -> None:
        self.jobs[name] = callback


@dataclass
class FakeApplication:
    job_queue: FakeJobQueue


class FakeJob:
    def __init__(self) -> None:
        self.seen: list[Seen] = []

    async def run_once(self) -> None:
        self.seen.append(Seen(current_tenant(), entry_point_var.get()))

    async def drain(self) -> int:
        await self.run_once()
        return 0


async def test_scheduled_jobs_run_as_tenant_one() -> None:
    queue = FakeJobQueue()
    reminders, outbox = FakeJob(), FakeJob()
    schedule_jobs(
        cast(BotApplication, FakeApplication(queue)),
        cast(ReminderService, reminders),
        cast(NotificationService, outbox),
    )
    job_context = cast(ContextTypes.DEFAULT_TYPE, None)
    await queue.jobs["reminders"](job_context)
    await queue.jobs["outbox"](job_context)
    for job, name in ((reminders, "reminders"), (outbox, "outbox")):
        [one] = job.seen
        assert one.ctx is not None
        assert one.entry == f"job.{name}"
        assert (one.ctx.tenant_id, one.ctx.source, one.ctx.actor.label) == (
            TENANT_1_ID,
            "job",
            f"system:{name}",
        )
    with pytest.raises(MissingTenantContext):
        current_tenant()


async def test_the_seed_script_writes_as_tenant_one(
    engine: AsyncEngine, sessions: async_sessionmaker[AsyncSession]
) -> None:
    from seed import run_seed, seed_organisation

    seen = record_connects(engine)
    with pytest.raises(ConnectAttemptedError):
        await seed_organisation(sessions)
    with pytest.raises(ConnectAttemptedError):
        await run_seed(sessions, clinic_timezone="Asia/Kolkata", today=date(2026, 12, 15))
    assert len(seen) == 2
    for one in seen:
        assert one.ctx is not None
        assert one.entry == "script.seed"
        assert (one.ctx.tenant_id, one.ctx.actor.label) == (TENANT_1_ID, "system:seed")


async def test_the_create_admin_script_writes_as_tenant_one(
    engine: AsyncEngine, sessions: async_sessionmaker[AsyncSession]
) -> None:
    from create_admin import create_admin

    seen = record_connects(engine)
    with pytest.raises(ConnectAttemptedError):
        await create_admin(sessions, b"x" * 32, "firstadmin", "First Admin", STRONG_PASSWORD)
    [one] = seen
    assert one.ctx is not None
    assert one.entry == "script.create-admin"
    assert (one.ctx.tenant_id, one.ctx.actor.label) == (TENANT_1_ID, "system:create-admin")


async def test_e2e_fixtures_run_as_tenant_one_on_a_guarded_engine() -> None:
    seen: list[tuple[Seen, bool]] = []

    async def fixture(factory: async_sessionmaker[AsyncSession]) -> dict[str, Any]:
        bind = factory.kw["bind"]
        seen.append((Seen(current_tenant(), entry_point_var.get()), is_guarded(bind)))
        return {}

    assert await run_e2e_fixture(fixture, make_settings(db_ssl="disable")) == {}
    [(one, guarded_engine)] = seen
    assert guarded_engine
    assert one.ctx is not None
    assert one.entry == "e2e.fixture"
    assert (one.ctx.tenant_id, one.ctx.actor.label) == (TENANT_1_ID, "system:e2e-fixture")


# --- no path bypasses the unit of work ---

DIRECT_DATABASE_USE = re.compile(
    r"\w*session_factory\(\)|\bsessions\(\)|AsyncSession\(|\.connect\(\)|\.begin\(\)"
)
# Not tenant paths: the platform-schema lint runs as the migrator against the platform schema, and the move
# fingerprint and the rollback proof read every tenant's rows and the catalog as the table owner (data LLD
# 4.8, steps M3 and M6; 4.3). The channel lookup runs before the tenant is known: it calls the definer
# function platform.resolve_channel_route and inserts into unrouted_webhooks, nothing else (P2-S03-T02).
NOT_TENANT_PATHS = {
    "scripts/lint_platform_schema.py",
    "scripts/db_move.py",
    "scripts/rollback_proof.py",
    "src/clinic/channels/infra/routing.py",
}


def test_no_phase1_path_opens_a_session_or_connection_outside_the_unit_of_work() -> None:
    files = [
        *(BACKEND / "src" / "clinic").rglob("*.py"),
        *(BACKEND / "scripts").glob("*.py"),
        *(BACKEND / "tests" / "e2e_support").glob("*.py"),
    ]
    offenders = [
        f"{path.relative_to(BACKEND).as_posix()}:{number}: {line.strip()}"
        for path in files
        if "shared/db" not in path.as_posix() and path.relative_to(BACKEND).as_posix() not in NOT_TENANT_PATHS
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1)
        if DIRECT_DATABASE_USE.search(line)
    ]
    assert offenders == []


# --- constraint names: Phase 1 and per-tenant names mean the same refusal (rule M-10) ---


class _DriverError(Exception):
    def __init__(self, name: str) -> None:
        super().__init__("duplicate key")
        self.constraint_name = name


def integrity_error(name: str) -> IntegrityError:
    adapted = Exception("duplicate key")
    adapted.__cause__ = _DriverError(name)
    return IntegrityError("insert", None, adapted)


@pytest.mark.parametrize(
    "name",
    [
        "ux_appt_doctor_start_booked",  # Phase 1; rebuilt tenant-leading under the same name by 0005
        "ex_appt_no_overlap",  # Phase 1
        "ux_appointments_slot_active",  # per-tenant replacement, revision 0018
        "ex_appointments_no_overlap",  # per-tenant replacement, revision 0018
        "appointments_slot_guard",  # the slot is held for a waitlisted patient, revision 0017
    ],
)
def test_both_generations_of_the_double_booking_keys_mean_slot_taken(name: str) -> None:
    assert constraint_name(integrity_error(name)) in DOUBLE_BOOKING_CONSTRAINTS


@pytest.mark.parametrize("name", ["ux_staff_users_username_lower", "ux_staff_users_tenant_username"])
def test_both_generations_of_the_username_key_mean_already_used(name: str) -> None:
    assert constraint_name(integrity_error(name)) in USERNAME_TAKEN_CONSTRAINTS


@pytest.mark.parametrize("name", ["uq_clinic_info_topic", "uq_clinic_info_topic_t"])
def test_the_faq_topic_key_means_taken_through_0005_and_while_0021_swaps_it(name: str) -> None:
    assert constraint_name(integrity_error(name)) in TOPIC_TAKEN_CONSTRAINTS


@pytest.mark.parametrize(
    "name", ["uq_patients_phone", "uq_appointments_ref", "ck_patients_deleted_anonymised"]
)
def test_other_constraints_are_not_mistaken_for_a_taken_slot_or_name(name: str) -> None:
    found = constraint_name(integrity_error(name))
    assert found not in DOUBLE_BOOKING_CONSTRAINTS | USERNAME_TAKEN_CONSTRAINTS | TOPIC_TAKEN_CONSTRAINTS
