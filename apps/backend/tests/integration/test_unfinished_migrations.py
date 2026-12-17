"""Rule M-2 on PostgreSQL (P2-S04-T03, P2-S05-T03; data LLD 4.1, 4.3): a step-by-step revision that stops part
way marks its history's version table, every other run is refused with nothing changed, and finishing the same
run clears the mark. The rules themselves are in tests/unit/test_unfinished_migration.py.

A run is stopped as in production: another session holds a lock past lock_timeout, or the process is killed.
"""

import asyncio
import subprocess
import sys
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager

import pytest
from rollback_proof import schema_objects
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from clinic.config import Settings
from clinic.db.unfinished import PREFIX, parse_mark
from clinic.shared.tenancy import TENANT_1_ID

from .conftest import BACKEND_DIR, run_alembic
from .test_platform_schema import on_schema
from .test_tenant_foundation import reset_engines, schema_tx
from .test_tenant_keys import until_blocked_by

pytestmark = pytest.mark.usefixtures("clean_db")


async def version_and_mark(engine: AsyncEngine, schema: str) -> tuple[str | None, str | None]:
    async with engine.connect() as conn:
        row = (
            await conn.execute(
                text(
                    "select obj_description(to_regclass(:versions), 'pg_class') as note, "  # noqa: S608
                    f'(select version_num from "{schema}".alembic_version) as version'
                ),
                {"versions": f'"{schema}".alembic_version'},
            )
        ).one()
    return row.version, row.note


@pytest.fixture
async def schema(
    settings: Settings, migrator_engine: AsyncEngine, test_engine: AsyncEngine
) -> AsyncIterator[str]:
    """The test schema at 0006, whatever revision is the newest. Afterwards a run the test left unfinished is
    finished, then head again."""
    name = settings.db_test_schema
    run_alembic(settings, "downgrade", "0006")
    yield name
    _, note = await version_and_mark(migrator_engine, name)
    if mark := parse_mark(note):
        run_alembic(settings, "stamp", mark.start)
        run_alembic(settings, mark.direction, mark.end)
    run_alembic(settings, "upgrade", "head")
    await reset_engines(migrator_engine, test_engine)


@asynccontextmanager
async def holding(engine: AsyncEngine, schema: str, lock: str) -> AsyncIterator[None]:
    """Another session with an open transaction, such as a long report or a slow write."""
    async with schema_tx(engine, schema) as session:
        await session.execute(text(lock))
        yield


async def stopped(settings: Settings, *args: str) -> None:
    with pytest.raises(subprocess.CalledProcessError) as failed:
        await asyncio.to_thread(run_alembic, settings, *args)
    assert "lock timeout" in failed.value.stderr


def refusal(settings: Settings, *args: str) -> str:
    with pytest.raises(subprocess.CalledProcessError) as refused:
        run_alembic(settings, *args)
    stderr: str = refused.value.stderr
    return stderr


async def test_a_database_that_never_had_a_mark_runs_as_before(
    settings: Settings, migrator_engine: AsyncEngine, schema: str
) -> None:
    """Databases that reached head before marks existed, such as dev, hold none: nothing is unfinished. A
    cleared mark leaves the same catalog state, no description at all."""
    stored = text(
        "select count(*) from pg_description where objoid = to_regclass(:versions) "
        "and classoid = 'pg_class'::regclass and objsubid = 0"
    )
    async with migrator_engine.connect() as conn:
        assert await conn.scalar(stored, {"versions": f'"{schema}".alembic_version'}) == 0
    for command in (("upgrade", "head"), ("downgrade", "0005"), ("upgrade", "0006")):
        assert '"unfinished": null' in run_alembic(settings, *command).stdout
    assert await version_and_mark(migrator_engine, schema) == ("0006", None)
    async with migrator_engine.connect() as conn:
        assert await conn.scalar(stored, {"versions": f'"{schema}".alembic_version'}) == 0


async def test_a_stopped_0005_downgrade_blocks_every_upgrade_until_it_is_finished(
    settings: Settings, migrator_engine: AsyncEngine, schema: str
) -> None:
    whole = await schema_objects(settings, schema)
    run_alembic(settings, "downgrade", "0005")
    # A slow report on audit_log: 0005 changes that table only after it has dropped the per-tenant keys.
    async with holding(migrator_engine, schema, "lock table audit_log in access share mode"):
        await stopped(settings, "downgrade", "0004")
    half_removed = await schema_objects(settings, schema)
    assert not any("ux_patients_tenant_phone" in line for line in half_removed)
    marked = ("0005", f"{PREFIX}downgrade 0005 to 0004")
    assert await version_and_mark(migrator_engine, schema) == marked

    for target in ("head", "0006", "0005"):
        error = refusal(settings, "upgrade", target)
        assert "refused: the downgrade 0005 to 0004 stopped part way" in error
        assert "Finish it with `downgrade 0004`" in error
    assert "0005" in run_alembic(settings, "current").stdout
    assert '"unfinished": "downgrade 0005 to 0004"' in run_alembic(settings, "current").stdout
    # A stamp still works, but it repairs nothing, so it lifts nothing.
    run_alembic(settings, "stamp", "0006")
    assert "Finish it with `stamp 0005`, then `downgrade 0004`" in refusal(settings, "upgrade", "head")
    run_alembic(settings, "stamp", "0005")
    assert await schema_objects(settings, schema) == half_removed
    assert await version_and_mark(migrator_engine, schema) == marked

    run_alembic(settings, "downgrade", "0004")
    assert await version_and_mark(migrator_engine, schema) == ("0004", None)
    run_alembic(settings, "upgrade", "0006")
    assert await schema_objects(settings, schema) == whole


async def test_a_0006_downgrade_stopped_before_its_first_step_blocks_an_upgrade_at_its_target(
    settings: Settings, migrator_engine: AsyncEngine, schema: str
) -> None:
    """The version already is the target, so Alembic itself has nothing to run and would exit 0."""
    whole = await schema_objects(settings, schema)
    # An open write on staff_sessions, the first table 0006 changes.
    async with holding(migrator_engine, schema, "lock table staff_sessions in row exclusive mode"):
        await stopped(settings, "downgrade", "0005")
    assert await schema_objects(settings, schema) == whole
    assert await version_and_mark(migrator_engine, schema) == ("0006", f"{PREFIX}downgrade 0006 to 0005")

    for target in ("0006", "head"):
        assert "Finish it with `downgrade 0005`" in refusal(settings, "upgrade", target)
    job = deploy_job()
    assert job.returncode == 1
    assert "Finish it with `downgrade 0005`" in job.stdout

    run_alembic(settings, "downgrade", "0005")
    assert await version_and_mark(migrator_engine, schema) == ("0005", None)
    run_alembic(settings, "upgrade", "0006")
    assert await version_and_mark(migrator_engine, schema) == ("0006", None)
    assert await schema_objects(settings, schema) == whole


async def test_a_0006_downgrade_stopped_at_its_last_table_blocks_an_upgrade_at_its_target(
    settings: Settings, migrator_engine: AsyncEngine, schema: str
) -> None:
    async with holding(migrator_engine, schema, "lock table login_failures in access share mode"):
        await stopped(settings, "downgrade", "0005")
    half_removed = await schema_objects(settings, schema)
    assert "Finish it with `downgrade 0005`" in refusal(settings, "upgrade", "0006")
    assert await schema_objects(settings, schema) == half_removed


def deploy_job() -> subprocess.CompletedProcess[str]:
    """The deploy job runs Alembic from code, where there is no command line to read."""
    return subprocess.run(  # fixed argv, no shell
        [sys.executable, "-m", "clinic.entrypoints.migrate", "--schema-set", "test"],
        cwd=BACKEND_DIR, check=False, capture_output=True, text=True,
    )  # fmt: skip


def start_downgrade_to_0004(schema: str) -> subprocess.Popen[bytes]:
    return subprocess.Popen(  # noqa: S603  # fixed argv, no shell
        [sys.executable, "-m", "alembic", "--name", "tenant", "-x", f"schema={schema}", "downgrade", "0004"],
        cwd=BACKEND_DIR, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )  # fmt: skip


async def until(condition: Callable[[], bool], limit_s: float = 60) -> None:
    deadline = asyncio.get_running_loop().time() + limit_s
    while not condition():
        assert asyncio.get_running_loop().time() < deadline, f"not within {limit_s} s"
        await asyncio.sleep(0.5)


async def until_no_index_build_runs(engine: AsyncEngine, schema: str, limit_s: float = 120) -> None:
    """The server finishes or drops a killed client's statement in its own time."""
    deadline = asyncio.get_running_loop().time() + limit_s
    while asyncio.get_running_loop().time() < deadline:
        async with engine.connect() as conn:
            running = await conn.scalar(
                text(
                    "select count(*) from pg_stat_progress_create_index p join pg_class c on c.oid = p.relid "
                    "join pg_namespace n on n.oid = c.relnamespace where n.nspname = :schema"
                ),
                {"schema": schema},
            )
        if not running:
            return
        await asyncio.sleep(1)
    pytest.fail(f"an index build still ran after {limit_s} s")


async def test_the_mark_outlives_a_killed_process(
    settings: Settings, migrator_engine: AsyncEngine, schema: str
) -> None:
    run_alembic(settings, "downgrade", "0005")
    async with schema_tx(migrator_engine, schema) as writer:
        # An open write on patients: the rebuild of its global key waits for it, for up to 10 minutes.
        await writer.execute(text("lock table patients in row exclusive mode"))
        writer_pid = await writer.scalar(text("select pg_backend_pid()"))
        process = start_downgrade_to_0004(schema)
        try:
            await until_blocked_by(migrator_engine, writer_pid)
            assert process.poll() is None
        finally:
            process.kill()
            await until(lambda: process.poll() is not None)
    await until_no_index_build_runs(migrator_engine, schema)

    assert await version_and_mark(migrator_engine, schema) == ("0005", f"{PREFIX}downgrade 0005 to 0004")
    assert "Finish it with `downgrade 0004`" in refusal(settings, "upgrade", "head")
    run_alembic(settings, "downgrade", "0004")
    assert await version_and_mark(migrator_engine, schema) == ("0004", None)


async def test_a_stopped_0005_upgrade_blocks_a_downgrade_and_is_finished_or_undone(
    settings: Settings, migrator_engine: AsyncEngine, schema: str
) -> None:
    """The mirror case: the upgrade has already dropped the global keys, which 0004's downgrade does not
    rebuild, so going on down would leave Phase 1 without its unique phone numbers and references."""
    whole = await schema_objects(settings, schema)
    run_alembic(settings, "downgrade", "0004")
    at_0004 = await schema_objects(settings, schema)
    # A slow report on outbox_events: 0005 creates its policy there, after it has dropped the global keys.
    reader = "lock table outbox_events in access share mode"
    async with holding(migrator_engine, schema, reader):
        await stopped(settings, "upgrade", "head")
    assert not any("uq_patients_phone" in line for line in await schema_objects(settings, schema))
    assert await version_and_mark(migrator_engine, schema) == ("0004", f"{PREFIX}upgrade 0004 to 0005")

    error = refusal(settings, "downgrade", "0003")
    assert "Finish it with `upgrade 0005`, or undo it with `stamp 0005`, then `downgrade 0004`" in error
    run_alembic(settings, "stamp", "0005")
    run_alembic(settings, "downgrade", "0004")
    assert await version_and_mark(migrator_engine, schema) == ("0004", None)
    assert await schema_objects(settings, schema) == at_0004

    async with holding(migrator_engine, schema, reader):
        await stopped(settings, "upgrade", "head")
    run_alembic(settings, "upgrade", "0006")  # the same run simply goes on
    assert await version_and_mark(migrator_engine, schema) == ("0006", None)
    assert await schema_objects(settings, schema) == whole


async def test_0005_undoes_an_upgrade_that_stopped_before_its_keys_were_attached(
    settings: Settings, migrator_engine: AsyncEngine, schema: str
) -> None:
    run_alembic(settings, "downgrade", "0004")
    at_0004 = await schema_objects(settings, schema)
    # Attaching staff_users' (tenant_id, id) index needs the table alone; every index is built by then.
    async with holding(migrator_engine, schema, "lock table staff_users in access share mode"):
        await stopped(settings, "upgrade", "0005")
    assert await schema_objects(settings, schema) != at_0004
    run_alembic(settings, "stamp", "0005")
    run_alembic(settings, "downgrade", "0004")
    assert await schema_objects(settings, schema) == at_0004


async def test_a_refused_downgrade_leaves_no_mark(
    settings: Settings, migrator_engine: AsyncEngine, schema: str
) -> None:
    """0005 refuses a second tenant before its first step, so the schema is whole and an upgrade may run."""
    other = "0190a5f2-0000-7000-8000-00000000000b"
    run_alembic(settings, "downgrade", "0005")
    async with schema_tx(migrator_engine, schema, other) as conn:
        await conn.execute(
            text(
                "insert into organisations (tenant_id, legal_name, display_name, kind) "
                "values (:t, 'Sunrise Hospitals', 'Sunrise Hospitals', 'chain')"
            ),
            {"t": other},
        )
        await conn.execute(
            text("insert into doctors (name, specialty, tenant_id) values ('Dr. Sunrise', 'Cardiology', :t)"),
            [{"t": TENANT_1_ID}, {"t": other}],
        )
    assert "0005 downgrade refused" in refusal(settings, "downgrade", "0004")
    assert await version_and_mark(migrator_engine, schema) == ("0005", None)


async def test_0006_refuses_a_0005_that_was_stamped_without_being_run(
    settings: Settings, schema: str
) -> None:
    """What the mark cannot know: 0006 reads the schema itself."""
    run_alembic(settings, "downgrade", "0004")
    run_alembic(settings, "stamp", "0005")
    error = refusal(settings, "upgrade", "head")
    assert "0006 upgrade refused: revision 0005 is incomplete" in error
    run_alembic(settings, "downgrade", "0004")


async def test_the_platform_history_reads_its_own_mark(
    settings: Settings, platform_engine: AsyncEngine, clean_platform: None, schema: str
) -> None:
    """No platform revision marks its runs today; env.py is shared, so one that does is already covered. Each
    history looks at its own version table only."""
    platform = settings.db_test_platform_schema
    async with on_schema(platform_engine, platform, autocommit=True) as conn:
        await conn.execute(text(f"comment on table alembic_version is '{PREFIX}downgrade p005 to p004'"))
    try:
        with pytest.raises(subprocess.CalledProcessError) as refused:
            run_alembic(settings, "upgrade", "head", history="platform")
        assert "Finish it with `downgrade p004`" in refused.value.stderr
        run_alembic(settings, "upgrade", "head")
    finally:
        async with on_schema(platform_engine, platform, autocommit=True) as conn:
            await conn.execute(text("comment on table alembic_version is null"))
