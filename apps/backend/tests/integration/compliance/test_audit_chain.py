"""The audit hash chain's sealer (E02-S09-T02; E02-S09-AC1, AC2; data LLD 5.7): rows older than the sealing
margin are chained in id order with no gap, each hash covering the previous one; 50 concurrent writers stay
fast because they only insert, and two sealers at once never fork the chain. Only the maintenance role adds
to the chain."""

import asyncio
import statistics
from collections.abc import AsyncIterator
from datetime import datetime, timedelta

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from clinic.compliance.app.audit_chain import AUDIT_COLUMNS, GENESIS, SEAL_MARGIN, row_hash, seal
from clinic.compliance.infra.models import AuditChain
from clinic.config import DbTarget, Settings
from clinic.db.models import AuditLog
from clinic.shared.db import DbRouter, UnitOfWork
from clinic.shared.tenancy import TENANT_1_ID, current_tenant

from ..test_outbox_relay import context

INSERT = text(
    "INSERT INTO audit_log (actor_type, actor_id, action, args_json, result, ip) "
    "VALUES ('staff', :actor, 'tests.audit_chain', CAST(:args AS jsonb), 'ok', '203.0.113.7') "
    "RETURNING id, extract(epoch FROM clock_timestamp() - statement_timestamp()) * 1000"
)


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
            async with UnitOfWork(session_factory, current_tenant()) as uow:
                await uow.session.execute(statement, {"id": audit_id})
        refused.append(getattr(caught.value.orig, "sqlstate", None))
    # INSERT is revoked from the application role; the append-only trigger refuses the other two.
    assert refused[0] == "42501"
    assert await chain_is_sound(session_factory) == [audit_id]
