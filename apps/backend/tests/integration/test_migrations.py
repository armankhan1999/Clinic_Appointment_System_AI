"""Every revision must downgrade cleanly and upgrade again (Global Constraint: reversible migrations), in
both migration histories (data LLD 4.9)."""

import json
import subprocess
import uuid
from typing import Literal

import pytest
from rollback_proof import schema_objects
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from clinic.config import Settings

from .conftest import run_alembic
from .factories import make_clinic_settings
from .test_platform_schema import (
    EXPECTED_PLATFORM_TABLES,
    P001_TABLES,
    P002_TABLES,
    P004_TABLES,
    P005_TABLES,
    P006_TABLES,
    P007_TABLES,
    P009_TABLES,
    TENANT_1_ID,
    add_cluster,
    add_tenant,
    on_schema,
)
from .test_schema import EXPECTED_TABLES


async def _tables(engine: AsyncEngine, schema: str) -> set[str]:
    async with engine.connect() as conn:
        rows = await conn.execute(
            text("select table_name from information_schema.tables where table_schema = :schema"),
            {"schema": schema},
        )
        return set(rows.scalars().all()) - {"alembic_version"}


async def _parent_tables(engine: AsyncEngine, schema: str) -> set[str]:
    """Tables and partitioned parents, as test_schema lists them: the monthly partitions of messages are
    made from the date of the upgrade (revision 0014) and views such as inbox_items are not tables."""
    async with engine.connect() as conn:
        rows = await conn.execute(
            text(
                "select c.relname from pg_class c join pg_namespace n on n.oid = c.relnamespace "
                "where n.nspname = :schema and c.relkind in ('r', 'p') and not c.relispartition"
            ),
            {"schema": schema},
        )
        return set(rows.scalars().all()) - {"alembic_version"}


async def _definer_search_paths(engine: AsyncEngine, schema: str) -> dict[str, list[str]]:
    async with engine.connect() as conn:
        rows = await conn.execute(
            text(
                "select p.proname, p.proconfig from pg_proc p join pg_namespace n on n.oid = p.pronamespace "
                "where n.nspname = :schema and p.prosecdef"
            ),
            {"schema": schema},
        )
        return {row.proname: row.proconfig for row in rows}


async def test_upgrade_downgrade_upgrade(
    settings: Settings, clean_db: None, migrator_engine: AsyncEngine, test_engine: AsyncEngine
) -> None:
    """Also P2-S04-AC6 for 0007 to 0009: their downgrades restore 0006's catalog object for object
    (definitions, grants, default privileges and policies), compared on a schema where they have never run."""
    # Empty first: revision 0004's downgrade refuses while rows it did not create exist (rule M-12).
    schema = settings.db_test_schema
    try:
        run_alembic(settings, "downgrade", "base")
        await migrator_engine.dispose()
        assert await _tables(migrator_engine, schema) == set()

        run_alembic(settings, "upgrade", "head")
        assert await _parent_tables(migrator_engine, schema) == EXPECTED_TABLES

        run_alembic(settings, "downgrade", "base")
        assert await _tables(migrator_engine, schema) == set()  # partitions and views went too
        # 0006 is built from nothing here, so no earlier run of the later ones can hide what they leave.
        run_alembic(settings, "upgrade", "0006")
        at_0006 = await schema_objects(settings, schema)
        run_alembic(settings, "upgrade", "head")
        assert await _parent_tables(migrator_engine, schema) == EXPECTED_TABLES
        assert await schema_objects(settings, schema) != at_0006
        run_alembic(settings, "downgrade", "0006")
        assert await schema_objects(settings, schema) == at_0006
    finally:
        run_alembic(settings, "upgrade", "head")
        # Pooled connections cache statements for the dropped tables; start fresh.
        await migrator_engine.dispose()
        await test_engine.dispose()


async def test_platform_upgrade_downgrade_upgrade(
    settings: Settings, clean_db: None, platform_engine: AsyncEngine, clean_platform: None
) -> None:
    schema = settings.db_test_platform_schema
    try:
        run_alembic(settings, "downgrade", "base", history="platform")
        await platform_engine.dispose()
        assert await _tables(platform_engine, schema) == set()

        run_alembic(settings, "upgrade", "head", history="platform")
        assert await _tables(platform_engine, schema) == EXPECTED_PLATFORM_TABLES

        run_alembic(settings, "downgrade", "base", history="platform")
        run_alembic(settings, "upgrade", "head", history="platform")
        assert await _tables(platform_engine, schema) == EXPECTED_PLATFORM_TABLES
    finally:
        run_alembic(settings, "upgrade", "head", history="platform")
        await platform_engine.dispose()


async def test_p001_registers_tenant_1_where_the_phase1_clinic_lives(
    settings: Settings,
    session_factory: async_sessionmaker[AsyncSession],
    platform_engine: AsyncEngine,
    clean_platform: None,
) -> None:
    """Data LLD 4.3 and 4.9: tenant 1 under its fixed ID, active, named after the Phase 1 clinic."""
    async with session_factory() as session:
        await make_clinic_settings(session)
        await session.commit()
    try:
        run_alembic(settings, "downgrade", "base", history="platform")
        run_alembic(settings, "upgrade", "head", history="platform")
        await platform_engine.dispose()
        async with on_schema(platform_engine, settings.db_test_platform_schema) as conn:
            tenants = (
                await conn.execute(
                    text(
                        "select t.id, t.slug, t.legal_name, t.display_name, t.status, t.tier, t.timezone, "
                        "t.data_region, c.name, c.provider, c.kind, c.region, c.status, "
                        "c.pg_major = current_setting('server_version_num')::integer / 10000 "
                        "from tenants t join db_clusters c on c.id = t.db_cluster_id"
                    )
                )
            ).all()
            controls = (await conn.execute(text("select tenant_id, ai_enabled from tenant_controls"))).all()
    finally:
        run_alembic(settings, "upgrade", "head", history="platform")
    assert [tuple(row) for row in tenants] == [
        (
            TENANT_1_ID, "demo-family-clinic", "Demo Family Clinic", "Demo Family Clinic", "active", "pooled",
            "Asia/Kolkata", "ap-south-1", "shared-1", "supabase", "shared", "ap-south-1", "active", True,
        )
    ]  # fmt: skip
    assert [tuple(row) for row in controls] == [(TENANT_1_ID, True)]


async def test_p001_downgrade_keeps_rows_it_did_not_create(
    settings: Settings, platform_engine: AsyncEngine, clean_platform: None
) -> None:
    """Rule M-12: the downgrade stops with counts only, and changes nothing, unless data loss is approved."""
    schema = settings.db_test_platform_schema
    async with on_schema(platform_engine, schema, autocommit=True) as conn:
        await add_tenant(conn, await add_cluster(conn), "sunrise-hospitals")
    try:
        # The later revisions hold no rows, so they step down first; p001's refusal is what is tested.
        run_alembic(settings, "downgrade", "p001", history="platform")
        await platform_engine.dispose()
        with pytest.raises(subprocess.CalledProcessError) as caught:
            run_alembic(settings, "downgrade", "base", history="platform")
        assert "p001 downgrade refused" in caught.value.stderr
        assert "'other_tenants': 1" in caught.value.stderr
        assert "sunrise" not in caught.value.stderr
        assert await _tables(platform_engine, schema) == P001_TABLES

        run_alembic(settings, "-x", "allow_data_loss=p001", "downgrade", "base", history="platform")
        await platform_engine.dispose()
        assert await _tables(platform_engine, schema) == set()
    finally:
        run_alembic(settings, "upgrade", "head", history="platform")
        await platform_engine.dispose()


async def test_p002_downgrade_refuses_while_identity_rows_exist(
    settings: Settings, platform_engine: AsyncEngine, clean_platform: None
) -> None:
    """Rule M-12 and data LLD 4.9 ("drop while empty"): operators and sessions are never dropped silently."""
    schema = settings.db_test_platform_schema
    async with on_schema(platform_engine, schema, autocommit=True) as conn:
        await conn.execute(
            text(
                "insert into operators (id, cognito_sub, email, display_name, role) "
                "values (:id, 'sub-operator-1', 'ops.one@slotsense.example', 'Ops One', 'support')"
            ),
            {"id": uuid.uuid7()},
        )
    try:
        with pytest.raises(subprocess.CalledProcessError) as caught:
            run_alembic(settings, "downgrade", "p001", history="platform")
        assert "p002 downgrade refused" in caught.value.stderr
        assert "'operators': 1" in caught.value.stderr
        assert "ops.one" not in caught.value.stderr
        assert await _tables(platform_engine, schema) == P001_TABLES | P002_TABLES

        run_alembic(settings, "-x", "allow_data_loss=p002", "downgrade", "p001", history="platform")
        await platform_engine.dispose()
        assert await _tables(platform_engine, schema) == P001_TABLES
        # VULN-0003: p002 moved p001's lookups to pg_catalog, pg_temp; its downgrade restores them exactly.
        assert await _definer_search_paths(platform_engine, schema) == {
            name: ['search_path=""']
            for name in (
                "resolve_channel_route",
                "resolve_tenant_domain",
                "tenant_runtime_config",
                "list_active_tenants",
            )
        }
    finally:
        run_alembic(settings, "upgrade", "head", history="platform")
        await platform_engine.dispose()


async def test_p003_downgrade_drops_only_the_features_it_seeded(
    settings: Settings, platform_engine: AsyncEngine, clean_platform: None
) -> None:
    """Rule M-12: plans and entitlements are contracts; the seeded features alone may go."""
    schema = settings.db_test_platform_schema
    async with on_schema(platform_engine, schema, autocommit=True) as conn:
        await conn.execute(
            text("insert into plans (id, code, name) values (:id, 'pilot', 'Pilot')"),
            {"id": uuid.uuid7()},
        )
    try:
        with pytest.raises(subprocess.CalledProcessError) as caught:
            run_alembic(settings, "downgrade", "p002", history="platform")
        assert "p003 downgrade refused" in caught.value.stderr
        assert "'plans': 1" in caught.value.stderr
        # p004 to p009 held no rows of other tenants, so they stepped down before p003 refused.
        assert await _tables(platform_engine, schema) == (
            EXPECTED_PLATFORM_TABLES - P004_TABLES - P005_TABLES - P006_TABLES - P007_TABLES - P009_TABLES
        )

        run_alembic(settings, "-x", "allow_data_loss=p003", "downgrade", "p002", history="platform")
        await platform_engine.dispose()
        assert await _tables(platform_engine, schema) == P001_TABLES | P002_TABLES
        run_alembic(settings, "upgrade", "head", history="platform")
        run_alembic(settings, "downgrade", "p002", history="platform")
        await platform_engine.dispose()
        assert await _tables(platform_engine, schema) == P001_TABLES | P002_TABLES
    finally:
        run_alembic(settings, "upgrade", "head", history="platform")
        await platform_engine.dispose()


async def test_p004_downgrade_keeps_unrouted_records_and_route_approvals(
    settings: Settings, platform_engine: AsyncEngine, clean_platform: None
) -> None:
    """Rule M-12: unrouted records and route approvals are not dropped silently; counts only."""
    schema = settings.db_test_platform_schema
    async with on_schema(platform_engine, schema, autocommit=True) as conn:
        await conn.execute(
            text(
                "insert into unrouted_webhooks (provider, external_key, event_type) "
                "values ('whatsapp', '5550001111', 'messages')"
            )
        )
    try:
        with pytest.raises(subprocess.CalledProcessError) as caught:
            run_alembic(settings, "downgrade", "p003", history="platform")
        assert "p004 downgrade refused" in caught.value.stderr
        assert "'unrouted_webhooks': 1" in caught.value.stderr
        assert "5550001111" not in caught.value.stderr
        # p005 to p009 held no rows of other tenants, so they stepped down before p004 refused.
        assert await _tables(platform_engine, schema) == (
            EXPECTED_PLATFORM_TABLES - P005_TABLES - P006_TABLES - P007_TABLES - P009_TABLES
        )

        run_alembic(settings, "-x", "allow_data_loss=p004", "downgrade", "p003", history="platform")
        await platform_engine.dispose()
        assert await _tables(platform_engine, schema) == (
            EXPECTED_PLATFORM_TABLES - P004_TABLES - P005_TABLES - P006_TABLES - P007_TABLES - P009_TABLES
        )
        async with platform_engine.connect() as conn:
            columns = await conn.execute(
                text(
                    "select column_name from information_schema.columns "
                    "where table_schema = :schema and table_name = 'channel_routes'"
                ),
                {"schema": schema},
            )
            assert {"changed_by_kind", "effective_at"}.isdisjoint(columns.scalars())
    finally:
        run_alembic(settings, "upgrade", "head", history="platform")
        await platform_engine.dispose()


async def test_p005_downgrade_keeps_the_prompt_registry(
    settings: Settings, platform_engine: AsyncEngine, clean_platform: None
) -> None:
    """Rule M-12: the registry records which prompt each tenant ran, so it goes only with a change record.
    The same revision goes down and up again."""
    schema = settings.db_test_platform_schema
    async with on_schema(platform_engine, schema, autocommit=True) as conn:
        await conn.execute(
            text(
                "insert into prompt_versions (prompt_key, version, content_sha256, source_ref) "
                "values ('router', 1, sha256('text'), 'assistant/prompts/router/v001.md@0f1e2d3')"
            )
        )
    try:
        with pytest.raises(subprocess.CalledProcessError) as caught:
            run_alembic(settings, "downgrade", "p004", history="platform")
        assert "p005 downgrade refused" in caught.value.stderr
        assert "'prompt_versions': 1" in caught.value.stderr
        # p006 to p009 held no rows of other tenants, so they stepped down before p005 refused.
        assert (
            await _tables(platform_engine, schema)
            == EXPECTED_PLATFORM_TABLES - P006_TABLES - P007_TABLES - P009_TABLES
        )

        run_alembic(settings, "-x", "allow_data_loss=p005", "downgrade", "p004", history="platform")
        await platform_engine.dispose()
        assert await _tables(platform_engine, schema) == (
            EXPECTED_PLATFORM_TABLES - P005_TABLES - P006_TABLES - P007_TABLES - P009_TABLES
        )
        async with platform_engine.connect() as conn:
            left = await conn.scalar(
                text(
                    "select count(*) from pg_proc p join pg_namespace n on n.oid = p.pronamespace "
                    "where n.nspname = :schema and p.proname like '%prompt%'"
                ),
                {"schema": schema},
            )
        assert left == 0
    finally:
        run_alembic(settings, "upgrade", "head", history="platform")
        await platform_engine.dispose()


async def _function_bodies(engine: AsyncEngine, schema: str) -> dict[str, str]:
    async with engine.connect() as conn:
        rows = await conn.execute(
            text(
                "select p.proname, pg_get_functiondef(p.oid) as body from pg_proc p "
                "join pg_namespace n on n.oid = p.pronamespace where n.nspname = :schema"
            ),
            {"schema": schema},
        )
        return {row.proname: row.body for row in rows}


async def test_p006_downgrade_keeps_identities_and_restores_the_session_functions(
    settings: Settings, clean_db: None, platform_engine: AsyncEngine, clean_platform: None
) -> None:
    """Rule M-12: an identity is somebody's account. On the way down p002's functions come back word for word,
    which is compared with a schema where p006 never ran."""
    schema = settings.db_test_platform_schema
    try:
        run_alembic(settings, "downgrade", "base", history="platform")
        run_alembic(settings, "upgrade", "p005", history="platform")
        await platform_engine.dispose()
        before = await _function_bodies(platform_engine, schema)
        run_alembic(settings, "upgrade", "p006", history="platform")
        async with on_schema(platform_engine, schema, autocommit=True) as conn:
            assert await conn.scalar(text("select count(*) from role_templates")) == 15
            await conn.execute(text("insert into staff_identities (email) values ('asha@sunrise.example')"))
        with pytest.raises(subprocess.CalledProcessError) as caught:
            run_alembic(settings, "downgrade", "p005", history="platform")
        assert "p006 downgrade refused" in caught.value.stderr
        assert "'staff_identities': 1" in caught.value.stderr
        assert "asha" not in caught.value.stderr
        assert await _tables(platform_engine, schema) == EXPECTED_PLATFORM_TABLES - P007_TABLES - P009_TABLES

        run_alembic(settings, "-x", "allow_data_loss=p006", "downgrade", "p005", history="platform")
        await platform_engine.dispose()
        assert (
            await _tables(platform_engine, schema)
            == EXPECTED_PLATFORM_TABLES - P006_TABLES - P007_TABLES - P009_TABLES
        )
        assert await _function_bodies(platform_engine, schema) == before
        async with on_schema(platform_engine, schema, autocommit=True) as conn:
            assert await conn.scalar(text("select count(*) from role_templates")) == 0
    finally:
        run_alembic(settings, "upgrade", "head", history="platform")
        await platform_engine.dispose()


async def test_p007_downgrade_keeps_the_runs_and_restores_the_tenant_list(
    settings: Settings, platform_engine: AsyncEngine, clean_platform: None
) -> None:
    """Rule M-12: the runs are the evidence that retention ran. The list of tenants and the grants come back
    as they were before p007."""
    schema = settings.db_test_platform_schema

    async def functions() -> tuple[dict[str, str], set[tuple[str, str]]]:
        async with platform_engine.connect() as conn:
            rows = await conn.execute(
                text(
                    "select routine_name, grantee from information_schema.routine_privileges "
                    "where specific_schema = :schema"
                ),
                {"schema": schema},
            )
            grants = {(row.routine_name, row.grantee) for row in rows}
        return await _function_bodies(platform_engine, schema), grants

    try:
        run_alembic(settings, "downgrade", "p006", history="platform")
        await platform_engine.dispose()
        before = await functions()
        run_alembic(settings, "upgrade", "p007", history="platform")
        async with on_schema(platform_engine, schema, autocommit=True) as conn:
            await conn.execute(
                text(
                    "insert into job_runs (job_name, window_start, lease_owner) "
                    "values ('outbox.purge', now(), 'sunrise-host:1')"
                )
            )
        with pytest.raises(subprocess.CalledProcessError) as caught:
            run_alembic(settings, "downgrade", "p006", history="platform")
        assert "p007 downgrade refused: 1 job runs" in caught.value.stderr
        assert "sunrise-host" not in caught.value.stderr

        run_alembic(settings, "-x", "allow_data_loss=p007", "downgrade", "p006", history="platform")
        await platform_engine.dispose()
        assert await _tables(platform_engine, schema) == EXPECTED_PLATFORM_TABLES - P007_TABLES - P009_TABLES
        assert await functions() == before
    finally:
        run_alembic(settings, "upgrade", "head", history="platform")
        await platform_engine.dispose()


def test_tenant_1_id_is_a_version_7_uuid() -> None:
    assert (TENANT_1_ID.version, TENANT_1_ID.variant) == (7, uuid.RFC_4122)


def test_a_migration_session_gives_up_after_15_minutes(settings: Settings) -> None:
    """Data LLD 2.3 (security review L-1): statement_timeout = '15min' bounds every statement of a migration
    session, whatever it waits on; lock_timeout, set by each revision, bounds each lock wait. env.py reports
    the setting the server applied, so the rollback proof keeps it with the revisions' reports."""
    histories: tuple[tuple[Literal["tenant", "platform"], str], ...] = (
        ("tenant", settings.db_test_schema),
        ("platform", settings.db_test_platform_schema),
    )
    for history, schema in histories:
        output = run_alembic(settings, "current", history=history).stdout
        sessions = [
            json.loads(line) for line in output.splitlines() if line.startswith('{"report": "migration_')
        ]
        assert sessions == [
            {
                "report": "migration_session",
                "history": history,
                "schema": schema,
                "statement_timeout": "15min",
                "unfinished": None,
            }
        ]
