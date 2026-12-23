"""The audit hash chain's sealer (E02-S09-T02; E02-S09-AC1, AC2; data LLD 5.7): rows older than the sealing
margin are chained in id order with no gap, each hash covering the previous one; 50 concurrent writers stay
fast because they only insert, and two sealers at once never fork the chain. Only the maintenance role adds
to the chain, only the database stamps a row's ts and id, every unit of work has a time limit, and a row the
per-minute sealer cannot reach is chained by the daily sweep with an alert."""

import asyncio
import statistics
from collections.abc import AsyncIterator, Mapping
from datetime import datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import TextClause, func, insert, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker
from structlog.testing import capture_logs

from clinic.compliance.app.audit_chain import (
    AUDIT_COLUMNS,
    GENESIS,
    LATE_COMMIT,
    SEAL_MARGIN,
    row_hash,
    seal,
    sweep,
)
from clinic.compliance.infra.models import AuditChain
from clinic.config import DbTarget, Settings, get_settings
from clinic.db.models import AuditLog
from clinic.shared.db import DbRouter, UnitOfWork
from clinic.shared.db.tenant_context import TRANSACTION_TIMEOUT
from clinic.shared.tenancy import TENANT_1_ID, current_tenant

from ..test_outbox_relay import context

INSERT = text(
    "INSERT INTO audit_log (actor_type, actor_id, action, args_json, result, ip) "
    "VALUES ('staff', :actor, 'tests.audit_chain', CAST(:args AS jsonb), 'ok', '203.0.113.7') "
    "RETURNING id, extract(epoch FROM clock_timestamp() - statement_timestamp()) * 1000"
)


async def in_test_schema(uow: UnitOfWork) -> None:
    """text() is not schema-translated: this transaction resolves table names in the test schema."""
    schema = get_settings().db_test_schema
    await uow.session.execute(text("SELECT set_config('search_path', :schema, true)"), {"schema": schema})


async def execute_raw(
    sessions: async_sessionmaker[AsyncSession], statement: TextClause, params: Mapping[str, Any] | None = None
) -> None:
    """One unit of work that runs `statement` in the test schema."""
    async with UnitOfWork(sessions, current_tenant()) as uow:
        await in_test_schema(uow)
        await uow.session.execute(statement, params or {})


@pytest.fixture
async def maintenance(settings: Settings) -> AsyncIterator[DbRouter]:
    router = DbRouter.from_settings(settings, DbTarget.maintenance(settings, settings.db_test_schema))
    yield router
    await router.dispose()


async def write(sessions: async_sessionmaker[AsyncSession], n: int) -> tuple[list[int], list[float]]:
    """One writer: `n` audit rows, each in its own transaction; their ids and server-side insert times."""
    ids, millis = [], []
    for i in range(n):
        async with UnitOfWork(sessions, current_tenant()) as uow:
            await in_test_schema(uow)
            row = (await uow.session.execute(INSERT, {"actor": f"staff:{i}", "args": '{"n": 1.5}'})).one()
        ids.append(int(row[0]))
        millis.append(float(row[1]))
    return ids, millis


async def database_now(sessions: async_sessionmaker[AsyncSession]) -> datetime:
    async with UnitOfWork(sessions, current_tenant()) as uow:
        now: datetime = (await uow.session.execute(select(func.now()))).scalar_one()
    return now


async def chain_is_sound(sessions: async_sessionmaker[AsyncSession]) -> list[int]:
    """Recomputes every hash from the rows as stored; the audit_log ids in chain order."""
    async with UnitOfWork(sessions, current_tenant()) as uow:
        entries = (await uow.session.scalars(select(AuditChain).order_by(AuditChain.chain_seq))).all()
        rows = {
            row["id"]: row for row in (await uow.session.execute(select(*AUDIT_COLUMNS))).mappings().all()
        }
    prev = GENESIS
    for seq, entry in enumerate(entries, start=1):
        assert entry.chain_seq == seq, "chain_seq has a gap"
        assert entry.prev_hash == prev
        assert entry.row_hash == row_hash(prev, rows[entry.audit_log_id], seq)
        prev = entry.row_hash
    return [entry.audit_log_id for entry in entries]


async def test_ac1_rows_past_the_margin_are_chained_in_id_order_and_newer_ones_wait(
    session_factory: async_sessionmaker[AsyncSession], maintenance: DbRouter
) -> None:
    ids, _ = await write(session_factory, 5)
    now = await database_now(session_factory)

    async with UnitOfWork(maintenance, context(TENANT_1_ID)) as uow:
        assert await seal(uow, now) == 0  # written just now: inside the margin
    async with UnitOfWork(maintenance, context(TENANT_1_ID)) as uow:
        assert await seal(uow, now + SEAL_MARGIN + timedelta(seconds=1)) == 5
    later, _ = await write(session_factory, 2)
    async with UnitOfWork(maintenance, context(TENANT_1_ID)) as uow:
        assert await seal(uow, now + SEAL_MARGIN * 3) == 2
    async with UnitOfWork(maintenance, context(TENANT_1_ID)) as uow:
        assert await seal(uow, now + SEAL_MARGIN * 3) == 0  # nothing is sealed twice

    assert await chain_is_sound(session_factory) == sorted(ids) + sorted(later)


async def test_ac2_fifty_concurrent_writers_stay_fast_and_two_sealers_never_fork_the_chain(
    session_factory: async_sessionmaker[AsyncSession], maintenance: DbRouter
) -> None:
    written = await asyncio.gather(*(write(session_factory, 2) for _ in range(50)))
    ids = sorted(i for each, _ in written for i in each)
    millis = sorted(ms for _, each in written for ms in each)
    # The insert's own time in the database, so the network to the test database does not count.
    assert statistics.quantiles(millis, n=20)[-1] < 5
    now = await database_now(session_factory) + SEAL_MARGIN + timedelta(seconds=1)

    async with UnitOfWork(maintenance, context(TENANT_1_ID)) as first:
        sealed = await seal(first, now)
        async with UnitOfWork(maintenance, context(TENANT_1_ID)) as second:
            assert await seal(second, now) == 0  # the first holds the tenant's sealer lock

    assert sealed == 100
    assert await chain_is_sound(session_factory) == ids


async def test_the_application_role_cannot_add_to_or_change_the_chain(
    session_factory: async_sessionmaker[AsyncSession], maintenance: DbRouter
) -> None:
    await write(session_factory, 1)
    now = await database_now(session_factory) + SEAL_MARGIN + timedelta(seconds=1)
    async with UnitOfWork(maintenance, context(TENANT_1_ID)) as uow:
        assert await seal(uow, now) == 1
    async with UnitOfWork(session_factory, current_tenant()) as uow:
        audit_id = (await uow.session.execute(select(AuditLog.id))).scalar_one()

    refused = []
    for statement in (
        text(
            "INSERT INTO audit_chain (chain_seq, audit_log_id, prev_hash, row_hash) "
            "VALUES (2, :id, decode(repeat('00', 32), 'hex'), decode(repeat('00', 32), 'hex'))"
        ),
        text("UPDATE audit_chain SET row_hash = decode(repeat('11', 32), 'hex')"),
        text("DELETE FROM audit_chain"),
    ):
        with pytest.raises(DBAPIError) as caught:
            await execute_raw(session_factory, statement, {"id": audit_id})
        refused.append(getattr(caught.value.orig, "sqlstate", None))
    # INSERT is revoked from the application role; the append-only trigger refuses the other two.
    assert refused[0] == "42501"
    assert await chain_is_sound(session_factory) == [audit_id]


async def test_only_the_database_stamps_an_audit_rows_time_and_id(
    session_factory: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    async with UnitOfWork(session_factory, current_tenant()) as uow:
        writable = set(
            await uow.session.scalars(
                text(
                    "SELECT attname::text FROM pg_attribute WHERE attrelid = CAST(:table AS regclass) "
                    "AND attnum > 0 AND NOT attisdropped AND has_column_privilege(attrelid, attnum, 'INSERT')"
                ),
                {"table": f"{settings.db_test_schema}.audit_log"},
            )
        )
        limit = await uow.session.scalar(
            text("SELECT extract(epoch FROM CAST(current_setting('transaction_timeout') AS interval))")
        )
    # A revision that adds an audit_log column must grant INSERT on it (revision 0047).
    assert writable == {column.name for column in AuditLog.__table__.columns} - {"id", "ts"}
    assert limit == TRANSACTION_TIMEOUT.total_seconds()

    refused = []
    for statement in (
        "INSERT INTO audit_log (ts, actor_type, actor_id, action, result) "
        "VALUES (now() - interval '1 day', 'staff', 'staff:1', 'tests.audit_chain', 'ok')",
        "INSERT INTO audit_log (id, actor_type, actor_id, action, result) OVERRIDING SYSTEM VALUE "
        "VALUES (1, 'staff', 'staff:1', 'tests.audit_chain', 'ok')",
    ):
        with pytest.raises(DBAPIError) as caught:
            await execute_raw(session_factory, text(statement))
        refused.append(getattr(caught.value.orig, "sqlstate", None))
    assert refused == ["42501", "42501"]


async def test_a_row_the_sealer_cannot_reach_is_chained_by_the_sweep_with_an_alert(
    session_factory: async_sessionmaker[AsyncSession], maintenance: DbRouter, migrator_engine: AsyncEngine
) -> None:
    ids, _ = await write(session_factory, 2)
    written = await database_now(session_factory)
    now = written + SEAL_MARGIN + timedelta(seconds=1)
    async with UnitOfWork(maintenance, context(TENANT_1_ID)) as uow:
        assert await seal(uow, now) == 2
    # As a transaction that outlived its limit would leave it: committed now, stamped long before the chain.
    async with AsyncSession(migrator_engine) as session, session.begin():
        await session.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": str(TENANT_1_ID)})
        late = await session.scalar(
            insert(AuditLog)
            .values(
                ts=written - LATE_COMMIT - SEAL_MARGIN,
                actor_type="staff",
                actor_id="staff:late",
                action="tests.audit_chain",
                result="ok",
            )
            .returning(AuditLog.id)
        )

    async with UnitOfWork(maintenance, context(TENANT_1_ID)) as uow:
        assert await seal(uow, now) == 0  # behind the per-minute window
    with capture_logs() as logs:
        async with UnitOfWork(maintenance, context(TENANT_1_ID)) as uow:
            assert await sweep(uow, now) == 1
        async with UnitOfWork(maintenance, context(TENANT_1_ID)) as uow:
            assert await sweep(uow, now) == 0

    assert [entry["event"] for entry in logs if entry["log_level"] == "error"] == [
        "audit_rows_missed_by_sealer"
    ]
    assert await chain_is_sound(session_factory) == [*sorted(ids), late]
