"""Revision 0037 and the `checkpoints.prune` job (E10-S08-T01, T05; E10-S08-AC3, AC4): a thread's rows are
deleted by thread id, an idle thread ages out in the maintenance role's daily run, a recent one stays, and a
tenant's run never sees another tenant's threads (template T4 still binds the definer)."""

import json
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from clinic.assistant.app.retention import CHECKPOINTS_KEPT, prune_checkpoints
from clinic.config import DbTarget, Settings
from clinic.shared.db import DbRouter, UnitOfWork
from clinic.shared.tenancy import TENANT_1_ID

from ..test_agent_state_checkpoints import TENANT_B, empty_state, state_tx, thread
from ..test_outbox_relay import context

__all__ = ["empty_state"]

NOW = datetime(2027, 1, 20, 2, 40, tzinfo=UTC)


async def add(conn: AsyncConnection, thread_id: str, at: datetime) -> None:
    """A checkpoint with a blob and a pending write, as the library stores them; 'ts' as it writes it."""
    checkpoint = json.dumps({"ts": at.isoformat(), "id": "1"})
    await conn.execute(
        text(
            "INSERT INTO checkpoints (thread_id, checkpoint_id, checkpoint) "
            "VALUES (:t, :id, CAST(:c AS jsonb))"
        ),
        {"t": thread_id, "id": at.isoformat(), "c": checkpoint},
    )
    await conn.execute(
        text(
            "INSERT INTO checkpoint_blobs (thread_id, channel, version, type) "
            "VALUES (:t, 'messages', :v, 'empty')"
        ),
        {"t": thread_id, "v": at.isoformat()},
    )
    await conn.execute(
        text(
            "INSERT INTO checkpoint_writes (thread_id, checkpoint_id, task_id, idx, channel, blob) "
            "VALUES (:t, :id, 'task', 0, 'pending', '\\x00')"
        ),
        {"t": thread_id, "id": at.isoformat()},
    )


COUNTS = text(
    "SELECT (SELECT count(*) FROM checkpoints WHERE thread_id = :t), "
    "(SELECT count(*) FROM checkpoint_blobs WHERE thread_id = :t), "
    "(SELECT count(*) FROM checkpoint_writes WHERE thread_id = :t)"
)


async def rows(engine: AsyncEngine, settings: Settings, tenant: uuid.UUID, thread_id: str) -> tuple[int, ...]:
    async with state_tx(engine, settings, tenant) as conn:
        return tuple((await conn.execute(COUNTS, {"t": thread_id})).one())


@pytest.fixture
async def maintenance(settings: Settings) -> AsyncIterator[DbRouter]:
    router = DbRouter.from_settings(settings, DbTarget.maintenance(settings, settings.db_test_schema))
    yield router
    await router.dispose()


async def test_the_daily_prune_deletes_idle_threads_of_its_tenant_only(
    settings: Settings, migrator_engine: AsyncEngine, maintenance: DbRouter, empty_state: None
) -> None:
    idle, recent, other_tenant = thread(TENANT_1_ID), thread(TENANT_1_ID), thread(TENANT_B)
    old = NOW - CHECKPOINTS_KEPT - timedelta(days=1)
    async with state_tx(migrator_engine, settings, TENANT_1_ID) as conn:
        await add(conn, idle, old - timedelta(days=3))
        await add(conn, idle, old)
        # Older steps, but a checkpoint today: the conversation is active, so the whole thread stays.
        await add(conn, recent, old)
        await add(conn, recent, NOW - timedelta(hours=1))
    async with state_tx(migrator_engine, settings, TENANT_B) as conn:
        await add(conn, other_tenant, old)

    async with UnitOfWork(maintenance, context(TENANT_1_ID)) as uow:
        pruned = await prune_checkpoints(uow, NOW)

    assert pruned == 1
    assert await rows(migrator_engine, settings, TENANT_1_ID, idle) == (0, 0, 0)
    assert await rows(migrator_engine, settings, TENANT_1_ID, recent) == (2, 2, 2)
    assert await rows(migrator_engine, settings, TENANT_B, other_tenant) == (1, 1, 1)


async def test_erasure_deletes_one_thread_with_its_pending_writes_and_only_for_its_tenant(
    settings: Settings, migrator_engine: AsyncEngine, maintenance: DbRouter, empty_state: None
) -> None:
    mine, theirs = thread(TENANT_1_ID), thread(TENANT_B)
    async with state_tx(migrator_engine, settings, TENANT_1_ID) as conn:
        await add(conn, mine, NOW)
    async with state_tx(migrator_engine, settings, TENANT_B) as conn:
        await add(conn, theirs, NOW)

    async with UnitOfWork(maintenance, context(TENANT_1_ID)) as uow:
        await uow.session.execute(text("SELECT delete_checkpoint_thread(:t)"), {"t": mine})
        # Another tenant's thread id is not visible to this tenant's call: nothing is deleted.
        await uow.session.execute(text("SELECT delete_checkpoint_thread(:t)"), {"t": theirs})

    assert await rows(migrator_engine, settings, TENANT_1_ID, mine) == (0, 0, 0)
    assert await rows(migrator_engine, settings, TENANT_B, theirs) == (1, 1, 1)


async def test_only_the_maintenance_role_may_call_the_delete_functions(
    settings: Settings, test_engine: AsyncEngine
) -> None:
    async with test_engine.connect() as conn:
        try:
            await conn.execute(text("SELECT prune_checkpoints('2000-01-01', 10)"))
        except DBAPIError as exc:
            refused = getattr(exc.orig, "sqlstate", None)
        else:
            refused = None
    assert refused == "42501"
