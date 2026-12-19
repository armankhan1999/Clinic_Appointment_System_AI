"""Tenant revision 0026: connectors, sync runs and outbound webhooks, KPI targets, branch groups and exports
in the tenant schema, and the roll-ups in the analytics schema (data LLD 3.14, 3.16, 4.1; E04, E12, E13, E22).

What every tenant-schema table must have is in test_schema_matches_models.py. The roll-ups have no ORM model
(the metadata maps the tenant schema only), so their privileges and policies are checked here. All names and
numbers are synthetic.
"""

import subprocess
import uuid
from collections.abc import AsyncIterator

import pytest
from rollback_proof import SCHEMA_OBJECTS, schema_objects
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from clinic.config import DbTarget, SchemaSet, Settings
from clinic.db.session import make_engine
from clinic.shared.tenancy import TENANT_1_ID

from .conftest import run_alembic
from .isolation import ISOLATED, isolation_of
from .test_identity_tables import add_tenant_b, phase1_rows
from .test_operations_tables import PARENTS as OPERATIONS_PARENTS
from .test_operations_tables import ROWS as OPERATIONS_ROWS
from .test_operations_tables import codes, with_id
from .test_tenant_foundation import KERNEL_ROWS, TENANT_B_ID, reset_engines, schema_tx
from .test_tenant_policies import every, run_each

# One row per table, parents first. A tenant's rows share one id, so each reference names it.
PARENTS = {
    **{table: OPERATIONS_PARENTS[table] for table in ("branches", "staff_users", "doctors")},
    "outbox_events": "insert into outbox_events (id, event_type, aggregate_type, aggregate_id, payload, "
    "idempotency_key) values (:x, 'appointment.booked', 'appointment', :x, '{}', 'k-1')",
}
ROWS = {
    "connectors": "insert into connectors (id, connector_type_code, adapter_version, name, environment) "
    "values (:x, 'hl7_v2', '1.0.0', 'Main HIS', 'sandbox')",
    "connector_credentials": "insert into connector_credentials (connector_id, version_no, kind, secret_ct, "
    "enc_key_version, fingerprint) values (:x, 1, 'api_key', 'sealed', 1, 'fp-1')",
    "connector_mappings": "insert into connector_mappings (connector_id, entity, external_system, "
    "external_code, internal_id) values (:x, 'doctor', 'his', 'D-1', :x)",
    "sync_runs": "insert into sync_runs (id, connector_id, entity, trigger) "
    "values (:x, :x, 'doctors', 'manual')",
    "outbound_webhook_subscriptions": "insert into outbound_webhook_subscriptions (id, name, url, "
    "event_types, secret_ct, enc_key_version) "
    "values (:x, 'CRM', 'https://crm.example/hook', '{appointment.booked}', 'sealed', 1)",
    "outbound_webhook_deliveries": "insert into outbound_webhook_deliveries (subscription_id, "
    "outbox_event_id, event_type) values (:x, :x, 'appointment.booked')",
    "kpi_targets": "insert into kpi_targets (kpi_code, target_value, direction, effective_from) "
    "values ('nabh_kpi_22', 15.5, 'lower_is_better', '2031-01-01')",
    "branch_groups": "insert into branch_groups (id, name, kind) values (:x, 'South', 'region')",
    "branch_group_members": "insert into branch_group_members (branch_group_id, branch_id) values (:x, :x)",
    "export_schedules": "insert into export_schedules (id, name, report_code, frequency, "
    "owner_staff_user_id) values (:x, 'Weekly OPD', 'opd_waiting', 'weekly', :x)",
    "export_recipients": "insert into export_recipients (export_schedule_id, staff_user_id) values (:x, :x)",
    "export_jobs": "insert into export_jobs (id, kind) values (:x, 'report')",
}
# The four earlier columns that 0026 points at its new tables, with the rows that hold them.
HOLDERS = {
    "his_slots": OPERATIONS_ROWS["his_slots"],
    "dead_letters": KERNEL_ROWS["dead_letters"],
    "onboarding_imports": "insert into onboarding_imports (kind, source) values ('doctors', 'csv')",
    "rights_requests": OPERATIONS_ROWS["rights_requests"],
}
EARLIER_COLUMNS = {
    "his_slots": "connector_id",
    "dead_letters": "connector_id",
    "onboarding_imports": "sync_run_id",
    "rights_requests": "export_id",
}
ROLLUPS = {
    "kpi_daily": "insert into {a}.kpi_daily (metric_date, metric_code, numerator) "
    "values ('2031-01-06', 'no_show_rate', 3)",
    "fact_opd_visits": "insert into {a}.fact_opd_visits (queue_token_id, service_date, branch_id, "
    "patient_pseudo_id, visit_kind, arrived_opd_at) "
    "values (gen_random_uuid(), '2031-01-06', gen_random_uuid(), sha256('p'), 'walk_in', now())",
    "fact_bookings": "insert into {a}.fact_bookings (appointment_id, booked_at, service_date, branch_id, "
    "doctor_id, patient_pseudo_id, final_status) values (gen_random_uuid(), now(), '2031-01-06', "
    "gen_random_uuid(), gen_random_uuid(), sha256('p'), 'completed')",
    "fact_conversations": "insert into {a}.fact_conversations (conversation_id, channel, started_date, "
    "ai_contained, handed_off, booked) "
    "values (gen_random_uuid(), 'whatsapp', '2031-01-06', true, false, true)",
    "fact_enquiries": "insert into {a}.fact_enquiries (metric_date, source, service_type, enquiries) "
    "values ('2031-01-06', 'website', 'opd', 4)",
}


def pointing(value: str) -> dict[str, str]:
    return {
        table: f"update {table} set {column} = {value}"  # noqa: S608  # constants
        for table, column in EARLIER_COLUMNS.items()
    }


def rollups(analytics: str) -> dict[str, str]:
    return {table: insert.format(a=analytics) for table, insert in ROLLUPS.items()}


@pytest.fixture
async def clean_rollups(settings: Settings, clean_db: None, migrator_engine: AsyncEngine) -> None:
    """clean_db empties the tenant schema; only kpi_daily and fact_enquiries go with it, by their keys."""
    analytics = SchemaSet.named(settings, "test").analytics_schema
    async with migrator_engine.begin() as conn:
        await conn.execute(text(f"truncate table {', '.join(f'{analytics}.{table}' for table in ROLLUPS)}"))


@pytest.fixture(scope="module")
async def maintenance(settings: Settings, migrated: None) -> AsyncIterator[AsyncEngine]:
    engine = make_engine(DbTarget.maintenance(settings, settings.db_test_schema), settings)
    yield engine
    await engine.dispose()


async def test_the_new_tables_keep_tenants_apart_and_earlier_columns_take_their_keys(
    settings: Settings, clean_db: None, migrator_engine: AsyncEngine, test_engine: AsyncEngine
) -> None:
    """As the app role: the same names and codes in two tenants, and no way from one to the other."""
    schema = settings.db_test_schema
    await add_tenant_b(migrator_engine, schema)
    ids = {TENANT_1_ID: uuid.uuid7(), TENANT_B_ID: uuid.uuid7()}
    rows = {**PARENTS, **ROWS, **HOLDERS}
    for tenant_id, x in ids.items():
        async with schema_tx(test_engine, schema, tenant_id) as conn:
            assert await run_each(conn, with_id(rows, x)) == every(rows, 1)

    report = await isolation_of(test_engine, schema, ROWS, me=TENANT_B_ID, other=TENANT_1_ID)
    assert report == dict.fromkeys(ROWS, ISOLATED)

    inserts = {table: f"insert into {table} (tenant_id) values ('{TENANT_1_ID}')" for table in ROWS}  # noqa: S608  # constants
    async with schema_tx(test_engine, schema, TENANT_B_ID) as conn:
        assert codes(await run_each(conn, inserts)) == every(ROWS, "42501")
        # Rule M-15: the earlier columns now take the tenant's own connector, sync run or export only.
        assert codes(await run_each(conn, pointing("gen_random_uuid()"))) == every(EARLIER_COLUMNS, "23503")
        assert codes(await run_each(conn, pointing(f"'{ids[TENANT_1_ID]}'"))) == every(
            EARLIER_COLUMNS, "23503"
        )
        assert await run_each(conn, pointing(f"'{ids[TENANT_B_ID]}'")) == every(EARLIER_COLUMNS, 1)


async def test_only_the_scheduler_writes_the_rollups_and_each_tenant_reads_its_own(
    settings: Settings,
    clean_rollups: None,
    migrator_engine: AsyncEngine,
    test_engine: AsyncEngine,
    maintenance: AsyncEngine,
) -> None:
    """Data LLD 3.16 and E22-S01: the maintenance role rebuilds the roll-ups; app and analytics roles read."""
    schema, roles = settings.db_test_schema, SchemaSet.named(settings, "test")
    analytics = roles.analytics_schema
    await add_tenant_b(migrator_engine, schema)
    for tenant_id in (TENANT_1_ID, TENANT_B_ID):
        async with schema_tx(maintenance, schema, tenant_id) as conn:
            assert await run_each(conn, rollups(analytics)) == every(ROLLUPS, 1)

    tables = [f"{analytics}.{table}" for table in ROLLUPS]
    report = await isolation_of(maintenance, schema, tables, me=TENANT_B_ID, other=TENANT_1_ID)
    assert report == dict.fromkeys(tables, ISOLATED)
    reads = {table: f"select from {analytics}.{table}" for table in ROLLUPS}
    async with schema_tx(test_engine, schema, TENANT_B_ID) as conn:
        assert await run_each(conn, reads) == every(ROLLUPS, 1)
        assert codes(await run_each(conn, rollups(analytics))) == every(ROLLUPS, "42501")
    async with schema_tx(test_engine, schema) as conn:
        assert codes(await run_each(conn, reads)) == every(ROLLUPS, "42501")

    privileges = (
        "select c.relname::text, r.rolname::text, "
        "string_agg(p.privilege, ',' order by p.privilege) filter (where has_table_privilege(r.oid, c.oid, "
        "p.privilege)) from pg_class c cross join pg_roles r "
        "cross join unnest(array['SELECT', 'INSERT', 'UPDATE', 'DELETE', 'TRUNCATE']) as p(privilege) "
        "where c.relnamespace = cast(:analytics as regnamespace) and c.relkind = 'r' "
        "and r.rolname in (:app, :maintenance, :reader, :gateway, :agent_state) group by 1, 2"
    )
    async with schema_tx(migrator_engine, schema) as conn:
        found = {
            (table, role): granted
            for table, role, granted in (
                await conn.execute(
                    text(privileges),
                    {
                        "analytics": analytics,
                        "app": roles.app_role,
                        "maintenance": roles.maintenance_role,
                        "reader": roles.analytics_ro_role,
                        "gateway": roles.gateway_role,
                        "agent_state": roles.agent_state_role,
                    },
                )
            ).all()
        }
    expected = {
        roles.app_role: "SELECT",
        roles.analytics_ro_role: "SELECT",
        roles.maintenance_role: "DELETE,INSERT,SELECT,UPDATE",
        roles.gateway_role: None,
        roles.agent_state_role: None,
    }
    assert found == {(table, role): granted for table in ROLLUPS for role, granted in expected.items()}


async def analytics_objects(engine: AsyncEngine, schema: str, analytics: str) -> frozenset[str]:
    async with schema_tx(engine, schema) as conn:
        return frozenset((await conn.execute(SCHEMA_OBJECTS, {"schema": analytics})).scalars().all())


async def test_round_trip_refuses_to_drop_rows_and_restores_both_schemas(
    settings: Settings,
    clean_rollups: None,
    migrator_engine: AsyncEngine,
    test_engine: AsyncEngine,
    maintenance: AsyncEngine,
) -> None:
    """Rule M-12 for the tenant tables and for the roll-ups, which only the maintenance role writes."""
    schema, x = settings.db_test_schema, uuid.uuid7()
    analytics = SchemaSet.named(settings, "test").analytics_schema
    at_head = (
        await schema_objects(settings, schema),
        await analytics_objects(migrator_engine, schema, analytics),
    )
    async with schema_tx(maintenance, schema, TENANT_1_ID) as conn:
        assert await run_each(conn, {"kpi_daily": ROLLUPS["kpi_daily"].format(a=analytics)}) == {
            "kpi_daily": 1
        }
    try:
        with pytest.raises(subprocess.CalledProcessError) as caught:
            run_alembic(settings, "downgrade", "0025")
        assert "0026 downgrade refused: rows this revision did not create exist {'kpi_daily': 1}" in (
            caught.value.stderr
        )
        async with schema_tx(migrator_engine, schema, TENANT_1_ID) as conn:
            assert await run_each(conn, with_id({**PARENTS, **ROWS}, x)) == every({**PARENTS, **ROWS}, 1)
        before = await phase1_rows(migrator_engine, schema)
        run_alembic(settings, "-x", "allow_data_loss=0026", "downgrade", "0025")
        await reset_engines(migrator_engine, test_engine)
        assert await analytics_objects(migrator_engine, schema, analytics) == at_head[1] - {
            line for line in at_head[1] if not line.startswith(("schema acl", "default acl"))
        }
        run_alembic(settings, "upgrade", "head")
        await reset_engines(migrator_engine, test_engine)
        assert (
            await schema_objects(settings, schema),
            await analytics_objects(migrator_engine, schema, analytics),
        ) == (at_head)
        assert await phase1_rows(migrator_engine, schema) == before
    finally:
        run_alembic(settings, "upgrade", "head")
        await reset_engines(migrator_engine, test_engine)
