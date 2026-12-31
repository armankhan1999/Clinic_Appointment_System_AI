"""Integration fixtures (D-17): schemas `clinic_test` and `platform_test`, role `clinic_test_app`; cleanup as
`clinic_migrator`.

Release N0 (data LLD 4.5, P2-S02-AC3): every test runs as tenant 1, as the edges of the processes do;
sessions a test opens itself set tenant 1's context like a unit of work; and a test that uses
`session_factory` fails if any connection of the test engine ran without the tenant context
(`tenant_context_missing`).
"""

import subprocess
import sys
import uuid
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Literal

import pytest
from sqlalchemy import event, text
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker
from sqlalchemy.orm import Session, SessionTransaction

from clinic.config import DbTarget, Settings, get_settings
from clinic.db.registry import metadata
from clinic.db.session import make_engine
from clinic.shared.db import TENANT_FILTER_KEY, install_context_guard
from clinic.shared.db.tenant_context import SET_CONTEXT, context_parameters
from clinic.shared.tenancy import (
    TENANT_1_ID,
    TENANT_1_MAIN_BRANCH_ID,
    Actor,
    tenant_one_context,
    tenant_one_scope,
)

from ..revisions import platform_revision
from .factories import add_main_branch

BACKEND_DIR = Path(__file__).resolve().parents[2]
TEST_ACTOR = Actor(kind="system", audit_id="integration-test")
# Routes of connections of the test engine that ran without the tenant context; see `session_factory`.
CONTEXT_MISSES: list[str] = []


class FixtureSession(Session):
    """A session a test opens itself to arrange or inspect rows: it runs as tenant 1, like a unit of work."""


@event.listens_for(FixtureSession, "after_begin")
def _set_tenant_one_context(
    session: Session, _transaction: SessionTransaction, connection: Connection
) -> None:
    if TENANT_FILTER_KEY in session.info:  # a unit of work sets its own context as its first statement
        return
    ctx = tenant_one_context(source="job", actor=TEST_ACTOR, request_id="integration-fixture")
    connection.execute(SET_CONTEXT, context_parameters(ctx))


def run_alembic(
    settings: Settings, *args: str, history: Literal["tenant", "platform"] = "tenant"
) -> subprocess.CompletedProcess[str]:
    """Run one migration history (data LLD 4.9) against its test schema."""
    schema = settings.db_test_schema if history == "tenant" else settings.db_test_platform_schema
    completed = subprocess.run(  # noqa: S603  # fixed argv, no shell
        [sys.executable, "-m", "alembic", "--name", history, "-x", f"schema={schema}", *args],
        cwd=BACKEND_DIR,
        check=False,
        capture_output=True,
        text=True,
    )
    try:
        completed.check_returncode()
    except subprocess.CalledProcessError as exc:
        exc.add_note(completed.stderr[-1500:])  # pytest prints it: a refusal names the command that ends it
        raise
    return completed


@pytest.fixture(scope="session")
def settings() -> Settings:
    settings = get_settings()
    if settings.env == "production":
        pytest.exit("Refusing to run integration tests with ENV=production: they truncate the test schema.")
    return settings


@pytest.fixture(scope="session")
def migrated(settings: Settings) -> None:
    run_alembic(settings, "upgrade", "head")


@pytest.fixture(scope="session")
async def test_engine(settings: Settings, migrated: None) -> AsyncIterator[AsyncEngine]:
    engine = make_engine(DbTarget.test(settings), settings)
    install_context_guard(engine, on_miss=CONTEXT_MISSES.append)
    yield engine
    await engine.dispose()


@pytest.fixture
def context_misses() -> list[str]:
    """The routes the test engine's guard reported since this test's `session_factory` was set up."""
    return CONTEXT_MISSES


@pytest.fixture(autouse=True)
def as_tenant_one() -> Iterator[None]:
    """Tests call services directly, as an edge would after entering tenant 1's scope (release N0)."""
    with tenant_one_scope("integration-test", source="job", actor=TEST_ACTOR):
        yield


@pytest.fixture(scope="session")
async def migrator_engine(settings: Settings, migrated: None) -> AsyncIterator[AsyncEngine]:
    engine = make_engine(DbTarget.migrator(settings, settings.db_test_schema), settings)
    yield engine
    await engine.dispose()


@pytest.fixture
async def clean_db(settings: Settings, migrator_engine: AsyncEngine) -> None:
    schema = settings.db_test_schema
    tables = ", ".join(f'"{schema}"."{table.name}"' for table in metadata.sorted_tables)
    async with migrator_engine.begin() as conn:
        await conn.execute(text(f"TRUNCATE TABLE {tables} RESTART IDENTITY CASCADE"))
        await conn.execute(text(f'ALTER SEQUENCE "{schema}".appointment_ref_seq RESTART WITH 1'))
        # Tenant 1 and its main branch exist, as revisions 0004 and 0011 made them: the root tables reference
        # organisations (0006), and every appointment names a branch (0017).
        await conn.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": str(TENANT_1_ID)})
        await conn.execute(
            text(
                f'INSERT INTO "{schema}".organisations (tenant_id, legal_name, display_name, kind) '  # noqa: S608
                "VALUES (:t, 'Demo Family Clinic', 'Demo Family Clinic', 'clinic')"
            ),
            {"t": TENANT_1_ID},
        )
        await add_main_branch(conn, schema, TENANT_1_MAIN_BRANCH_ID)


@pytest.fixture
def session_factory(test_engine: AsyncEngine, clean_db: None) -> Iterator[async_sessionmaker[AsyncSession]]:
    """Shared by Phase 1 services and test scaffolding; a connection without context fails the test."""
    CONTEXT_MISSES.clear()
    yield async_sessionmaker(test_engine, expire_on_commit=False, sync_session_class=FixtureSession)
    if CONTEXT_MISSES:
        pytest.fail(f"tenant_context_missing during the test, routes: {sorted(set(CONTEXT_MISSES))}")


@pytest.fixture(scope="session")
def platform_migrated(settings: Settings) -> None:
    run_alembic(settings, "upgrade", "head", history="platform")


@pytest.fixture(scope="session")
async def platform_engine(settings: Settings, platform_migrated: None) -> AsyncIterator[AsyncEngine]:
    """clinic_migrator on `platform_test`: owns the platform tables, so it seeds and inspects them."""
    engine = make_engine(DbTarget.migrator(settings, settings.db_test_platform_schema), settings)
    yield engine
    await engine.dispose()


async def seed_platform(engine: AsyncEngine, settings: Settings) -> None:
    """The rows that p003, p006, p009 and p013 seed. Other tests empty every platform table, and the API needs
    these."""
    p003, p006 = platform_revision("p003_entitlements"), platform_revision("p006_local_identity")
    p009 = platform_revision("p009_plans_and_specialties")
    p013 = platform_revision("p013_tpa_patient_search")
    features = [
        {"id": uuid.uuid7(), "code": code, "kind": kind, "unit": unit, "name": name, "description": about}
        for code, kind, unit, name, about in p003.SEED_FEATURES
    ]
    async with engine.begin() as conn:
        schema = settings.db_test_platform_schema
        await conn.execute(text("SELECT set_config('search_path', :schema, true)"), {"schema": schema})
        await conn.execute(
            text(
                "INSERT INTO features (id, code, kind, unit, name, description) "
                "VALUES (:id, :code, :kind, :unit, :name, :description) ON CONFLICT (code) DO NOTHING"
            ),
            features,
        )
        await conn.execute(
            text(
                f"{p006.SEED_TEMPLATE.text} "
                "ON CONFLICT (code) DO UPDATE SET permissions = excluded.permissions, version = 1"
            ),
            p006.role_templates(),
        )
        await conn.execute(text(p013.ADD))  # later template changes, as the migrations leave them
        await conn.execute(
            text("INSERT INTO specialties (code, name) VALUES (:code, :name) ON CONFLICT (code) DO NOTHING"),
            [{"code": code, "name": name} for code, name in p009.SPECIALTIES],
        )


@pytest.fixture(scope="module")
async def seeded_platform(settings: Settings, platform_engine: AsyncEngine) -> None:
    """For the files that call the API: their own tests do not empty the platform schema."""
    await seed_platform(platform_engine, settings)


@pytest.fixture
async def clean_platform(settings: Settings, platform_engine: AsyncEngine) -> None:
    schema = settings.db_test_platform_schema
    async with platform_engine.begin() as conn:
        tables = (
            await conn.execute(
                text(
                    "select quote_ident(table_name) from information_schema.tables "
                    "where table_schema = :schema and table_type = 'BASE TABLE' "
                    "and table_name <> 'alembic_version'"
                ),
                {"schema": schema},
            )
        ).scalars()
        names = ", ".join(f'"{schema}".{table}' for table in tables)
        if names:
            await conn.execute(text(f"TRUNCATE TABLE {names} RESTART IDENTITY CASCADE"))
