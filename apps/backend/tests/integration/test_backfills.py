"""Resumable per-row backfills (P2-S05-AC3; data LLD 4.1 rule M-9, 4.3): keyset batches by primary key, one
commit per batch, a guard that makes a re-run skip finished rows, and readers that never wait.

The backfills run against scratch tables in the test schema, owned by clinic_migrator like every table a
revision touches, and dropped afterwards.
"""

import asyncio
import time
from collections.abc import AsyncIterator, Callable

import pytest
from sqlalchemy import Connection, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from batching import BATCH_SIZE, Backfill, BackfillResult, run_backfill
from clinic.config import Settings

ROWS = 12_345
POISONED_ID = 7_777  # its source is 0, so the batch that holds it fails half way through the run
BATCH = 1_000


@pytest.fixture
async def probe(settings: Settings, migrator_engine: AsyncEngine) -> AsyncIterator[str]:
    """backfill_probe (id, source, target, writes) with ROWS rows, and backfill_child with no unique key, so a
    row written twice shows as a duplicate instead of an error."""
    schema = settings.db_test_schema
    statements = (
        f'drop table if exists "{schema}".backfill_child',
        f'drop table if exists "{schema}".backfill_probe',
        f'create table "{schema}".backfill_probe (id bigint primary key, source integer not null, '
        "target integer, writes integer not null default 0)",
        f'create table "{schema}".backfill_child (parent_id bigint not null, value integer not null)',
    )
    async with migrator_engine.begin() as conn:
        for statement in statements:
            await conn.execute(text(statement))
        await conn.execute(
            text(
                f'insert into "{schema}".backfill_probe (id, source) '  # noqa: S608  # the checked test schema
                "select n, case when n = :poisoned then 0 else n % 7 + 1 end from generate_series(1, :rows) n"
            ),
            {"poisoned": POISONED_ID, "rows": ROWS},
        )
    try:
        yield schema
    finally:
        async with migrator_engine.begin() as conn:
            for statement in statements[:2]:
                await conn.execute(text(statement))


async def repair_poisoned_row(engine: AsyncEngine, schema: str) -> None:
    async with engine.begin() as conn:
        await conn.execute(text("select set_config('search_path', :s, true)"), {"s": schema})
        await conn.execute(text("update backfill_probe set source = 1 where id = :id"), {"id": POISONED_ID})


UPDATE_TARGET = Backfill(
    name="probe_target",
    table="backfill_probe",
    key="id",
    statement=(
        "UPDATE backfill_probe SET target = 100 / source, writes = writes + 1 "
        "WHERE id = ANY(:keys) AND target IS NULL"
    ),
)
INSERT_CHILDREN = Backfill(
    name="probe_children",
    table="backfill_probe",
    key="id",
    statement=(
        "INSERT INTO backfill_child (parent_id, value) SELECT p.id, 100 / p.source FROM backfill_probe p "
        "WHERE p.id = ANY(:keys) AND NOT EXISTS (SELECT 1 FROM backfill_child c WHERE c.parent_id = p.id)"
    ),
)


async def backfill(
    engine: AsyncEngine, schema: str, job: Backfill, batch_size: int = BATCH
) -> BackfillResult:
    """As a revision runs it: AUTOCOMMIT (inside autocommit_block) with search_path on the tenant schema."""

    def run(sync: Connection) -> BackfillResult:
        return run_backfill(sync, job, batch_size=batch_size)

    async with engine.connect() as conn:
        auto = await conn.execution_options(isolation_level="AUTOCOMMIT")
        await auto.execute(text("select set_config('search_path', :s, false)"), {"s": schema})
        try:
            return await auto.run_sync(run)
        finally:  # the pooled connection goes back as it came
            await auto.execute(text("reset search_path"))


async def scalar(engine: AsyncEngine, schema: str, query: str) -> int:
    async with engine.connect() as conn:
        await conn.execute(text("select set_config('search_path', :s, true)"), {"s": schema})
        value = await conn.scalar(text(query))
        await conn.rollback()
    return int(value)


@pytest.mark.parametrize(
    ("job", "written_once"),
    [
        (UPDATE_TARGET, "select count(*) from backfill_probe where target is not null and writes = 1"),
        (INSERT_CHILDREN, "select count(distinct parent_id) from backfill_child"),
    ],
    ids=["is_null_guard", "not_exists_guard"],
)
async def test_ac3_an_interrupted_backfill_resumes_with_no_duplicate_or_skipped_row(
    migrator_engine: AsyncEngine, probe: str, job: Backfill, written_once: str
) -> None:
    schema = probe
    with pytest.raises(DBAPIError, match="division by zero"):
        await backfill(migrator_engine, schema, job)
    # Every batch before the failing one was committed; the failing batch wrote nothing.
    done_before = (POISONED_ID - 1) // BATCH * BATCH
    assert await scalar(migrator_engine, schema, written_once) == done_before

    await repair_poisoned_row(migrator_engine, schema)
    rerun = await backfill(migrator_engine, schema, job)

    assert (rerun.rows_seen, rerun.rows_written) == (ROWS, ROWS - done_before)
    assert rerun.batches == -(-ROWS // BATCH)
    assert await scalar(migrator_engine, schema, written_once) == ROWS
    if job is UPDATE_TARGET:
        # No row was written twice and none was skipped.
        assert (
            await scalar(migrator_engine, schema, "select count(*) from backfill_probe where writes <> 1")
            == 0
        )
    else:
        assert await scalar(migrator_engine, schema, "select count(*) from backfill_child") == ROWS
    # A third run finds nothing left to do.
    assert (await backfill(migrator_engine, schema, job)).rows_written == 0


async def test_ac3_reads_continue_while_the_backfill_runs(
    settings: Settings, migrator_engine: AsyncEngine, probe: str
) -> None:
    """Readers take no lock a batch holds: every read under lock_timeout = '500ms' succeeds, and they see the
    backfill progress batch by batch."""
    schema = probe
    await repair_poisoned_row(migrator_engine, schema)
    reads: list[tuple[float, int]] = []
    running = asyncio.create_task(backfill(migrator_engine, schema, UPDATE_TARGET, batch_size=500))

    async with migrator_engine.connect() as reader:
        await reader.execute(text("select set_config('search_path', :s, false)"), {"s": schema})
        await reader.execute(text("set lock_timeout = '500ms'"))
        await reader.commit()  # session settings survive the per-read rollbacks only once committed
        while not running.done():
            started = time.monotonic()
            pending = await reader.scalar(text("select count(*) from backfill_probe where target is null"))
            await reader.rollback()
            reads.append((time.monotonic() - started, int(pending or 0)))
        await reader.execute(text("reset lock_timeout"))
        await reader.execute(text("reset search_path"))
        await reader.commit()
    result = await running

    assert result.rows_written == ROWS
    assert len(reads) >= 5, reads
    assert max(seconds for seconds, _ in reads) < 2.0, reads
    seen = [pending for _, pending in reads]
    assert seen == sorted(seen, reverse=True), "readers saw each committed batch"
    assert len(set(seen)) > 2, "reads ran while batches committed"


async def test_a_backfill_refuses_a_transaction_and_unsafe_names(
    migrator_engine: AsyncEngine, probe: str
) -> None:
    """One commit per batch needs AUTOCOMMIT; identifiers go through the same check as the revisions'."""
    unsafe = Backfill(name="x", table="backfill_probe; drop table x", key="id", statement="select 1")
    calls: list[Callable[[Connection], object]] = [
        lambda sync: run_backfill(sync, UPDATE_TARGET),
        lambda sync: run_backfill(sync, UPDATE_TARGET, batch_size=0),
        lambda sync: run_backfill(sync, unsafe),
    ]
    async with migrator_engine.connect() as conn:
        with pytest.raises(RuntimeError, match="AUTOCOMMIT"):
            await conn.run_sync(calls[0])
        await conn.rollback()
        auto = await conn.execution_options(isolation_level="AUTOCOMMIT")
        with pytest.raises(ValueError, match="batch_size"):
            await auto.run_sync(calls[1])
        with pytest.raises(ValueError, match="unsafe identifier"):
            await auto.run_sync(calls[2])
    assert BATCH_SIZE == 5_000  # data LLD rule M-9
