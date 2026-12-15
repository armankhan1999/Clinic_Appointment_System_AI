"""Integration fixtures (D-17): schemas `clinic_test` and `platform_test`, role `clinic_test_app`; cleanup as
`clinic_migrator`."""

import subprocess
import sys
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Literal

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from clinic.config import DbTarget, Settings, get_settings
from clinic.db.models import Base
from clinic.db.session import make_engine, make_session_factory

BACKEND_DIR = Path(__file__).resolve().parents[2]


def run_alembic(
    settings: Settings, *args: str, history: Literal["tenant", "platform"] = "tenant"
) -> subprocess.CompletedProcess[str]:
    """Run one migration history (data LLD 4.9) against its test schema."""
    schema = settings.db_test_schema if history == "tenant" else settings.db_test_platform_schema
    return subprocess.run(  # noqa: S603  # fixed argv, no shell
        [sys.executable, "-m", "alembic", "--name", history, "-x", f"schema={schema}", *args],
        cwd=BACKEND_DIR,
        check=True,
        capture_output=True,
        text=True,
    )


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
    yield engine
    await engine.dispose()


@pytest.fixture(scope="session")
async def migrator_engine(settings: Settings, migrated: None) -> AsyncIterator[AsyncEngine]:
    engine = make_engine(DbTarget.migrator(settings, settings.db_test_schema), settings)
    yield engine
    await engine.dispose()


@pytest.fixture
async def clean_db(settings: Settings, migrator_engine: AsyncEngine) -> None:
    schema = settings.db_test_schema
    tables = ", ".join(f'"{schema}"."{table.name}"' for table in Base.metadata.sorted_tables)
    async with migrator_engine.begin() as conn:
        await conn.execute(text(f"TRUNCATE TABLE {tables} RESTART IDENTITY CASCADE"))
        await conn.execute(text(f'ALTER SEQUENCE "{schema}".appointment_ref_seq RESTART WITH 1'))


@pytest.fixture
def session_factory(test_engine: AsyncEngine, clean_db: None) -> async_sessionmaker[AsyncSession]:
    return make_session_factory(test_engine)


@pytest.fixture(scope="session")
def platform_migrated(settings: Settings) -> None:
    run_alembic(settings, "upgrade", "head", history="platform")


@pytest.fixture(scope="session")
async def platform_engine(settings: Settings, platform_migrated: None) -> AsyncIterator[AsyncEngine]:
    """clinic_migrator on `platform_test`: owns the platform tables, so it seeds and inspects them."""
    engine = make_engine(DbTarget.migrator(settings, settings.db_test_platform_schema), settings)
    yield engine
    await engine.dispose()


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
