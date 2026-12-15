"""The outbox relay's lookups (P4-S01-T01, P4-S01-AC2; backend LLD 8.3; data LLD 3.17, 4.6).

Revision 0005 adds a partial index on unpublished rows that leads with tenant_id, for the relay's per-tenant
batch, and <schema>.outbox_due_tenants(p_now, p_limit), a definer function that returns only the ids of
tenants with due, unpublished rows, for the relay's first call, made before any tenant is in context.
The runtime role here is the test twin of clinic_app, on an engine without the tenant-context guard: the
lookup is the one call meant to run without a context. All data is synthetic.
"""

import json
import re
import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from clinic.config import DbTarget, SchemaSet, Settings
from clinic.db.session import make_engine

from .conftest import run_alembic
from .test_tenant_foundation import reset_engines, schema_tx

TENANTS = [uuid.uuid7() for _ in range(12)]
DUE = TENANTS[:8]  # the other four hold only published rows and one row that is not due yet
PUBLISHED_PER_TENANT = 400
NEW_INDEX = "ix_outbox_events_tenant_unpublished"
OLD_INDEX = "ix_outbox_events_unpublished"
NO_TENANT = "00000000-0000-0000-0000-000000000000"
RELAY_BATCH = (
    "select id from outbox_events where published_at is null and next_attempt_at <= now() "
    "order by id limit 100 for update skip locked"
)


@pytest.fixture
async def app_engine(settings: Settings) -> AsyncIterator[AsyncEngine]:
    engine = make_engine(DbTarget.test(settings), settings, null_pool=True)
    yield engine
    await engine.dispose()


async def seed_outbox(engine: AsyncEngine, schema: str) -> None:
    """Per tenant: one row due (tenant i due i + 1 minutes ago) or, for the last four, not due for a day, one
    row due tomorrow, and published rows. The owner writes each tenant's rows under its context (forced)."""
    for i, tenant in enumerate(TENANTS):
        async with schema_tx(engine, schema, tenant) as conn:
            await conn.execute(
                text(
                    "insert into outbox_events (event_type, aggregate_type, aggregate_id, payload, "
                    "idempotency_key, published_at, next_attempt_at) "
                    "select 'appointment.booked', 'appointment', gen_random_uuid(), '{}'::jsonb, 'k-' || g, "
                    "case when g > 2 then now() - interval '1 hour' end, "
                    "case when g = 1 and :due then now() - make_interval(mins => :minutes) "
                    "when g = 1 then now() + interval '1 day' "
                    "when g = 2 then now() + interval '1 day' "
                    "else now() - interval '2 hours' end "
                    "from generate_series(1, :n) as g"
                ),
                {"due": tenant in DUE, "minutes": i + 1, "n": PUBLISHED_PER_TENANT + 2},
            )
    async with engine.connect() as conn:
        await conn.execute(text(f'analyze "{schema}".outbox_events'))
        await conn.commit()


def plan_nodes(plan: dict[str, Any]) -> list[dict[str, Any]]:
    nodes = [plan]
    for child in plan.get("Plans", []):
        nodes += plan_nodes(child)
    return nodes


async def explain(conn: AsyncConnection, statement: str) -> list[dict[str, Any]]:
    document = (await conn.execute(text(f"explain (format json) {statement}"))).scalar_one()
    parsed = json.loads(document) if isinstance(document, str) else document
    return plan_nodes(parsed[0]["Plan"])


def scans(nodes: list[dict[str, Any]]) -> set[tuple[str, str | None]]:
    """(node type, index name) of every node that reads outbox_events or one of its indexes."""
    return {
        (node["Node Type"], node.get("Index Name"))
        for node in nodes
        if node.get("Relation Name") == "outbox_events"
        or str(node.get("Index Name", "")).startswith(
            ("ix_outbox_events", "uq_outbox_events", "pk_outbox_events")
        )
    }


def sqlstate(exc: DBAPIError) -> Any:
    return getattr(exc.orig, "sqlstate", None)


async def test_due_tenants_are_listed_without_a_context_oldest_first(
    settings: Settings, clean_db: None, migrator_engine: AsyncEngine, app_engine: AsyncEngine
) -> None:
    schema = settings.db_test_schema
    await seed_outbox(migrator_engine, schema)
    async with schema_tx(app_engine, schema) as conn:
        assert await conn.scalar(text("select current_setting('app.tenant_id', true)")) in (None, "")
        rows = (await conn.execute(text("select * from outbox_due_tenants(now(), 100)"))).all()
        first_three = (await conn.execute(text("select * from outbox_due_tenants(now(), 3)"))).scalars().all()
        # The function puts the caller's settings back: no tenant and no lookup gate are left behind.
        leftovers = (
            await conn.execute(
                text(
                    "select current_setting('app.tenant_id', true), "
                    "current_setting('app.outbox_due_lookup', true)"
                )
            )
        ).one()
    # A caller that already has a tenant in context keeps it, and the lookup's gate does not outlive the call.
    async with schema_tx(app_engine, schema, TENANTS[0]) as conn:
        await conn.execute(text("select * from outbox_due_tenants(now(), 1)"))
        kept = (
            await conn.execute(
                text(
                    "select current_setting('app.tenant_id', true), "
                    "current_setting('app.outbox_due_lookup', true)"
                )
            )
        ).one()
    # Only tenant ids, one column: no row content (backend LLD 8.3).
    assert all(len(row) == 1 for row in rows)
    assert [row[0] for row in rows] == list(reversed(DUE))
    assert first_three == list(reversed(DUE))[:3]
    assert all(value in (None, "") for value in leftovers)
    assert kept[0] == str(TENANTS[0])
    assert kept[1] in (None, "")


@pytest.mark.parametrize("limit", [0, 1001, None])
async def test_the_lookup_refuses_an_unbounded_or_empty_limit(
    settings: Settings, clean_db: None, app_engine: AsyncEngine, limit: int | None
) -> None:
    with pytest.raises(DBAPIError) as caught:
        async with schema_tx(app_engine, settings.db_test_schema) as conn:
            await conn.execute(text("select * from outbox_due_tenants(now(), :limit)"), {"limit": limit})
    assert sqlstate(caught.value) == "22023"


async def test_the_lookup_is_a_locked_down_definer(
    settings: Settings, clean_db: None, migrator_engine: AsyncEngine
) -> None:
    schema = settings.db_test_schema
    roles = SchemaSet.named(settings, "test")
    async with migrator_engine.connect() as conn:
        function = (
            await conn.execute(
                text(
                    "select pg_get_userbyid(p.proowner) as owner, p.prosecdef, p.proconfig, "
                    "pg_get_function_result(p.oid) as result, "
                    "has_function_privilege('public', p.oid, 'EXECUTE') as public_exec, "
                    "has_function_privilege(:app, p.oid, 'EXECUTE') as app_exec, "
                    "has_function_privilege(:gateway, p.oid, 'EXECUTE') as gateway_exec, "
                    "has_function_privilege(:maintenance, p.oid, 'EXECUTE') as maintenance_exec "
                    "from pg_proc p where p.oid = to_regprocedure(:name)"
                ),
                {
                    "app": roles.app_role,
                    "gateway": roles.gateway_role,
                    "maintenance": roles.maintenance_role,
                    "name": f"{schema}.outbox_due_tenants(timestamptz, integer)",
                },
            )
        ).one()
        policy = (
            await conn.execute(
                text(
                    "select cmd, roles::text[] as roles, qual from pg_policies "
                    "where schemaname = :schema and tablename = 'outbox_events' "
                    "and policyname = 'outbox_due_lookup'"
                ),
                {"schema": schema},
            )
        ).one()
    assert (function.owner, function.prosecdef, function.result) == ("clinic_migrator", True, "SETOF uuid")
    # pg_temp named last: an empty search_path still searches the session's temporary schema first for
    # relations and types (PostgreSQL docs, "Writing SECURITY DEFINER Functions Safely").
    assert function.proconfig == ["search_path=pg_catalog, pg_temp"]
    assert (function.public_exec, function.app_exec) == (False, True)
    assert (function.gateway_exec, function.maintenance_exec) == (False, False)
    # The owner reads every tenant's rows only while the lookup's setting is on (FORCE binds it otherwise).
    assert (policy.cmd, policy.roles) == ("SELECT", ["clinic_migrator"])
    assert policy.qual == "(current_setting('app.outbox_due_lookup'::text, true) = 'on'::text)"


async def test_the_runtime_role_still_reads_only_its_tenants_outbox_rows(
    settings: Settings, clean_db: None, migrator_engine: AsyncEngine, app_engine: AsyncEngine
) -> None:
    schema = settings.db_test_schema
    await seed_outbox(migrator_engine, schema)
    mine, other = TENANTS[0], TENANTS[1]
    async with schema_tx(app_engine, schema, mine) as conn:
        # The lookup's gate is a setting any session can set; the policy that reads it names the owner only.
        await conn.execute(text("select set_config('app.outbox_due_lookup', 'on', true)"))
        visible = (await conn.execute(text("select tenant_id, count(*) from outbox_events group by 1"))).all()
        others = await conn.scalar(
            text("select count(*) from outbox_events where tenant_id = :t"), {"t": other}
        )
    assert visible == [(mine, PUBLISHED_PER_TENANT + 2)]
    assert others == 0
    with pytest.raises(DBAPIError) as caught:
        async with schema_tx(app_engine, schema) as conn:
            await conn.execute(text("select count(*) from outbox_events"))
    assert sqlstate(caught.value) == "42501"


async def test_ac2_the_relay_queries_use_index_scans(
    settings: Settings, clean_db: None, migrator_engine: AsyncEngine, app_engine: AsyncEngine
) -> None:
    """P4-S01-AC2, without enable_seqscan = off: 4,824 rows, 24 of them unpublished. The per-tenant batch runs
    as the runtime role under the tenant's context; the lookup's query, read from the function itself, runs as
    the owner with the function's settings, once as the custom plan and once as the generic plan PL/pgSQL may
    switch to."""
    schema = settings.db_test_schema
    await seed_outbox(migrator_engine, schema)
    async with schema_tx(app_engine, schema, TENANTS[0]) as conn:
        batch = scans(await explain(conn, RELAY_BATCH))

    async with schema_tx(migrator_engine, schema) as conn:
        source = await conn.scalar(
            text("select prosrc from pg_proc where oid = to_regprocedure(:name)"),
            {"name": f"{schema}.outbox_due_tenants(timestamptz, integer)"},
        )
        match = re.search(r"RETURN QUERY\s+(.*?);", source or "", re.DOTALL)
        assert match is not None
        query = re.sub(r"\bp_limit\b", "$2", re.sub(r"\bp_now\b", "$1", match.group(1)))
        await conn.execute(text("select set_config('app.tenant_id', :t, true)"), {"t": NO_TENANT})
        await conn.execute(text("select set_config('app.outbox_due_lookup', 'on', true)"))
        # The function's own query text, read back from the catalog.
        await conn.execute(text(f"prepare outbox_due_probe(timestamptz, integer) as {query}"))
        try:
            lookup = {}
            for mode in ("force_custom_plan", "force_generic_plan"):
                await conn.execute(text(f"set local plan_cache_mode = {mode}"))
                lookup[mode] = scans(await explain(conn, "execute outbox_due_probe(now(), 100)"))
        finally:
            await conn.execute(text("deallocate outbox_due_probe"))

    for name, found in {"relay batch": batch, **lookup}.items():
        assert not any(node_type == "Seq Scan" for node_type, _ in found), (name, found)
        assert any(index for _, index in found), (name, found)
    assert NEW_INDEX in {index for _, index in batch}, batch


async def relay_objects(engine: AsyncEngine, schema: str) -> tuple[bool, ...]:
    """(lookup function, new index, 0004's index, lookup policy) exist."""
    async with engine.connect() as conn:
        row = (
            await conn.execute(
                text(
                    "select to_regprocedure(:function) is not null, to_regclass(:index) is not null, "
                    "to_regclass(:old) is not null, exists (select 1 from pg_policies "
                    "where schemaname = :s and policyname = 'outbox_due_lookup')"
                ),
                {
                    "function": f"{schema}.outbox_due_tenants(timestamptz, integer)",
                    "index": f"{schema}.{NEW_INDEX}",
                    "old": f"{schema}.{OLD_INDEX}",
                    "s": schema,
                },
            )
        ).one()
    return tuple(row)


async def test_downgrade_drops_the_lookup_and_the_index(
    settings: Settings, clean_db: None, migrator_engine: AsyncEngine, test_engine: AsyncEngine
) -> None:
    schema = settings.db_test_schema
    assert await relay_objects(migrator_engine, schema) == (True, True, True, True)
    try:
        run_alembic(settings, "downgrade", "0004")
        await reset_engines(migrator_engine, test_engine)
        assert await relay_objects(migrator_engine, schema) == (False, False, True, False)
    finally:
        run_alembic(settings, "upgrade", "head")
        await reset_engines(migrator_engine, test_engine)
    assert await relay_objects(migrator_engine, schema) == (True, True, True, True)
