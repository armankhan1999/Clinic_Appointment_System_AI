"""Revision 0028: LangGraph's checkpoint tables in the agent_state schema, bound by template T4 (E10-S01-T01;
data LLD 2.5, 3.8). Tested as clinic_migrator, which FORCE binds like any runtime role in the policy.
"""

import subprocess
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from clinic.config import SchemaSet, Settings
from clinic.shared.tenancy import TENANT_1_ID

from .conftest import run_alembic

TENANT_B = uuid.UUID("00000000-0000-7000-8000-0000000000b2")
EMPTY_STATE = ("DELETE FROM checkpoints", "DELETE FROM checkpoint_blobs", "DELETE FROM checkpoint_writes")


def thread(tenant_id: uuid.UUID) -> str:
    return f"{tenant_id}:{uuid.uuid7()}"


@asynccontextmanager
async def state_tx(
    engine: AsyncEngine, settings: Settings, tenant_id: uuid.UUID | None
) -> AsyncIterator[AsyncConnection]:
    path = f"{settings.db_test_agent_state_schema}, {settings.db_test_schema}"
    async with engine.connect() as conn, conn.begin():
        await conn.execute(text("select set_config('search_path', :path, true)"), {"path": path})
        if tenant_id is not None:
            await conn.execute(text("select set_config('app.tenant_id', :t, true)"), {"t": str(tenant_id)})
        yield conn


async def add_checkpoint(conn: AsyncConnection, thread_id: str) -> None:
    await conn.execute(
        text("INSERT INTO checkpoints (thread_id, checkpoint_id, checkpoint) VALUES (:t, '1', '{}')"),
        {"t": thread_id},
    )


async def refused(engine: AsyncEngine, settings: Settings, tenant: uuid.UUID | None, thread_id: str) -> str:
    try:
        async with state_tx(engine, settings, tenant) as conn:
            await add_checkpoint(conn, thread_id)
    except DBAPIError as exc:
        return f"refused {getattr(exc.orig, 'sqlstate', None)}"
    return "allowed"


@pytest.fixture
async def empty_state(settings: Settings, migrator_engine: AsyncEngine) -> AsyncIterator[None]:
    yield
    for tenant in (TENANT_1_ID, TENANT_B):
        async with state_tx(migrator_engine, settings, tenant) as conn:
            for statement in EMPTY_STATE:
                await conn.execute(text(statement))


async def test_a_thread_belongs_to_the_tenant_in_its_prefix(
    settings: Settings, migrator_engine: AsyncEngine, empty_state: None
) -> None:
    mine = thread(TENANT_1_ID)
    async with state_tx(migrator_engine, settings, TENANT_1_ID) as conn:
        await add_checkpoint(conn, mine)
    async with state_tx(migrator_engine, settings, TENANT_B) as conn:
        await add_checkpoint(conn, thread(TENANT_B))
        seen_by_b = (await conn.execute(text("SELECT thread_id FROM checkpoints"))).scalars().all()
        deleted = (
            await conn.execute(text("DELETE FROM checkpoints WHERE thread_id = :t"), {"t": mine})
        ).rowcount

    assert all(each.startswith(str(TENANT_B)) for each in seen_by_b)
    assert deleted == 0
    assert await refused(migrator_engine, settings, TENANT_B, thread(TENANT_1_ID)) == "refused 42501"
    assert await refused(migrator_engine, settings, None, thread(TENANT_1_ID)) == "refused 42501"
    assert await refused(migrator_engine, settings, TENANT_1_ID, f"{TENANT_1_ID}:x") == "refused 23514"


async def test_the_library_sees_its_ten_migrations_and_each_role_has_only_its_grants(
    settings: Settings, migrator_engine: AsyncEngine
) -> None:
    roles = SchemaSet.named(settings, "test")
    state = settings.db_test_agent_state_schema
    async with state_tx(migrator_engine, settings, None) as conn:
        versions = (
            (await conn.execute(text("SELECT v FROM checkpoint_migrations ORDER BY v"))).scalars().all()
        )
        rights = {
            (role, table, right): (
                await conn.execute(
                    text("SELECT has_table_privilege(:role, :table, :right)"),
                    {"role": role, "table": f"{state}.{table}", "right": right},
                )
            ).scalar_one()
            for role in (roles.agent_state_role, roles.maintenance_role, roles.app_role)
            for table in ("checkpoints", "checkpoint_migrations")
            for right in ("SELECT", "INSERT", "DELETE")
        }

    assert versions == list(range(10))
    granted = {key for key, allowed in rights.items() if allowed}
    assert granted == {
        (roles.agent_state_role, "checkpoints", "SELECT"),
        (roles.agent_state_role, "checkpoints", "INSERT"),
        (roles.agent_state_role, "checkpoints", "DELETE"),
        (roles.agent_state_role, "checkpoint_migrations", "SELECT"),
        (roles.maintenance_role, "checkpoints", "SELECT"),
        (roles.maintenance_role, "checkpoints", "DELETE"),
    }


async def test_the_downgrade_refuses_while_a_checkpoint_exists_and_round_trips_when_empty(
    settings: Settings, migrator_engine: AsyncEngine, empty_state: None
) -> None:
    async with state_tx(migrator_engine, settings, TENANT_1_ID) as conn:
        await add_checkpoint(conn, thread(TENANT_1_ID))
    try:
        with pytest.raises(subprocess.CalledProcessError, match="0028 downgrade refused"):
            run_alembic(settings, "downgrade", "0023")
        async with state_tx(migrator_engine, settings, TENANT_1_ID) as conn:
            await conn.execute(text("DELETE FROM checkpoints"))

        run_alembic(settings, "downgrade", "0023")
        async with state_tx(migrator_engine, settings, None) as conn:
            gone = (await conn.execute(text("SELECT to_regclass('checkpoints') IS NULL"))).scalar_one()
    finally:
        run_alembic(settings, "upgrade", "head")
        await migrator_engine.dispose()

    assert gone
