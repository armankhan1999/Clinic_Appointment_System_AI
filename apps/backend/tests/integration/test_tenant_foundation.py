"""Tenant revision 0004: the Phase 1 clinic becomes tenant 1 with no stored value changed (P2-S05-AC1, AC2;
data LLD 2.4, 3.4, 3.17, 4.1, 4.3).

The migration tests seed Phase 1 rows at revision 0003 through the Phase 1 columns only, as a copy of the
Phase 1 database holds them, then upgrade. The isolation tests on the new tables run as clinic_test_app.
All data is synthetic (phones in the fictional range +1 202-555-01xx).
"""

import hashlib
import json
import re
import subprocess
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, AsyncSession, async_sessionmaker

from clinic.config import SchemaSet, Settings
from clinic.db.models import Doctor
from fingerprint import PHASE1_TABLES, TableFingerprint, fingerprint_tables

from .conftest import run_alembic
from .factories import future_slot, make_appointment, make_clinic_settings, make_doctor, make_patient
from .test_platform_schema import TENANT_1_ID

Factory = async_sessionmaker[AsyncSession]

TENANT_B_ID = uuid.UUID("0190a5f2-0000-7000-8000-00000000000b")
NEW_TABLES = (
    "organisations", "tenant_counters", "outbox_events", "webhook_inbox", "consumed_events",
    "idempotency_keys", "scheduled_jobs", "dead_letters",
)  # fmt: skip
# Data LLD section 3: the mutable Phase 1 tables gain a row version (section 1.7); the others do not.
VERSIONED_TABLES = {
    "staff_users", "clinic_settings", "doctors", "doctor_schedules", "patients", "appointments",
    "handoff_tickets", "clinic_info",
}  # fmt: skip
_BIND = re.compile(r"(?<![:\w]):(\w+)")


def sqlstate(exc: DBAPIError) -> Any:
    return getattr(exc.orig, "sqlstate", None)


def server_message(exc: DBAPIError) -> Any:
    """The server's primary message: the driver error's first argument."""
    return exc.orig.args[0] if exc.orig is not None and exc.orig.args else None


def report_of(output: str) -> dict[str, Any]:
    lines = [line for line in output.splitlines() if line.startswith('{"report": "phase1_fingerprint"')]
    assert len(lines) == 1, output
    report: dict[str, Any] = json.loads(lines[0])
    return report


async def reset_engines(*engines: AsyncEngine) -> None:
    """Pooled connections cache statements for tables a revision altered; start fresh."""
    for engine in engines:
        await engine.dispose()


@asynccontextmanager
async def schema_tx(
    engine: AsyncEngine, schema: str, tenant_id: uuid.UUID | str | None = None
) -> AsyncIterator[AsyncConnection]:
    """One transaction on `schema`, with the tenant context set first when given, as the unit of work does
    (data LLD 2.4). Both settings are transaction-local."""
    async with engine.connect() as conn, conn.begin():
        await conn.execute(text("select set_config('search_path', :schema, true)"), {"schema": schema})
        if tenant_id is not None:
            await conn.execute(
                text("select set_config('app.tenant_id', :tenant, true)"), {"tenant": str(tenant_id)}
            )
        yield conn


async def fingerprints(engine: AsyncEngine, schema: str) -> dict[str, TableFingerprint]:
    async with engine.connect() as conn:
        result: dict[str, TableFingerprint] = await conn.run_sync(
            lambda sync: fingerprint_tables(sync, schema)
        )
        return result


async def physical_identity(engine: AsyncEngine, schema: str) -> dict[str, tuple[str, list[str]]]:
    """Each Phase 1 table's file node and its rows' xmin in key order: a rewrite changes the first, an UPDATE
    the second."""
    identity: dict[str, tuple[str, list[str]]] = {}
    async with schema_tx(engine, schema) as conn:
        for table, spec in PHASE1_TABLES.items():
            node = await conn.scalar(
                text("select relfilenode::text from pg_class where oid = to_regclass(:name)"), {"name": table}
            )
            # Names come from the frozen Phase 1 list.
            xmins = await conn.execute(text(f"select xmin::text from {table} order by {spec.key}"))  # noqa: S608
            identity[table] = (str(node), list(xmins.scalars()))
    return identity


async def tables_in(engine: AsyncEngine, schema: str) -> set[str]:
    async with engine.connect() as conn:
        rows = await conn.execute(
            text(
                "select table_name from information_schema.tables "
                "where table_schema = :schema and table_name <> 'alembic_version'"
            ),
            {"schema": schema},
        )
        return set(rows.scalars())


async def tenant_rows(engine: AsyncEngine, schema: str, tenant: uuid.UUID) -> dict[str, int]:
    """One tenant's rows in organisations and outbox_events (forced: read under its context) and doctors."""
    async with schema_tx(engine, schema, tenant) as conn:
        return {
            table: (
                await conn.execute(
                    text(f"select count(*) from {table} where tenant_id = :t"),  # noqa: S608  # constants
                    {"t": tenant},
                )
            ).scalar_one()
            for table in ("organisations", "outbox_events", "doctors")
        }


async def tables_with_column(engine: AsyncEngine, schema: str, column: str) -> set[str]:
    async with engine.connect() as conn:
        rows = await conn.execute(
            text(
                "select table_name from information_schema.columns "
                "where table_schema = :schema and column_name = :column"
            ),
            {"schema": schema, "column": column},
        )
        return set(rows.scalars())


async def sequence_state(engine: AsyncEngine, schema: str) -> tuple[int, bool]:
    async with schema_tx(engine, schema) as conn:
        row = (await conn.execute(text("select last_value, is_called from appointment_ref_seq"))).one()
        return int(row.last_value), bool(row.is_called)


PHASE1_SEED = (
    "insert into staff_users (id, username, display_name, password_hash, role) values "
    "(:admin, 'seed_admin', 'Seed Admin', 'placeholder-hash', 'admin'), "
    "(:desk, 'seed_desk', 'Seed Desk', 'placeholder-hash', 'receptionist')",
    "insert into staff_sessions (staff_user_id, token_hash, expires_at) values (:desk, :token, :expires)",
    "insert into clinic_settings (id, clinic_name, phone, address, staff_hours_text, timezone, "
    "emergency_number, emergency_phrases, updated_by) values (1, 'Demo Family Clinic', '+12025550100', "
    "'12 Example Road', 'Monday to Saturday, 9:00 AM to 6:00 PM', 'Asia/Kolkata', '112', "
    "array['chest pain'], :admin)",
    "insert into doctors (id, name, specialty) values "
    "(:doc1, 'Dr. Seed One', 'General Physician'), (:doc2, 'Dr. Seed Two', 'Paediatrician')",
    "insert into doctor_schedules (doctor_id, weekday, start_time, end_time) "
    "values (:doc1, 1, '09:00', '13:00')",
    "insert into doctor_leaves (doctor_id, leave_date, reason, created_by) "
    "values (:doc2, '2031-03-10', 'Conference', :admin)",
    "insert into patients (id, phone, full_name, consent_at, consent_source, registered_via) values "
    "(:pat1, '+12025550101', 'Seed Patient', now(), 'telegram', 'bot'), "
    "(:pat2, '+12025550102', 'Seed Walkin', now(), 'staff_verbal', 'staff')",
    "insert into appointments (id, patient_id, doctor_id, start_time, end_time, source, "
    "created_by_staff_id) values (:a1, :pat1, :doc1, :s1, :e1, 'bot', null), "
    "(:a2, :pat2, :doc1, :s2, :e2, 'staff', :desk)",
    "insert into appointments (id, patient_id, doctor_id, start_time, end_time, source, status, "
    "cancelled_at, cancelled_by_kind) values (:a3, :pat1, :doc2, :s3, :e3, 'bot', 'cancelled', now(), "
    "'patient')",
    "insert into reminders (appointment_id, type, status) values (:a1, '24h', 'sent')",
    "insert into notifications (appointment_id, patient_id, kind, reason) "
    "values (:a3, :pat1, 'doctor_leave', 'leave')",
    "insert into handoff_tickets (patient_id, reason) values (:pat1, 'patient_requested')",
    "insert into emergency_alerts (patient_id) values (:pat2)",
    "insert into clinic_info (topic, answer, updated_by) "
    "values ('parking', 'Free parking at the back.', :admin)",
    "insert into audit_log (actor_type, actor_id, patient_id, action, args_json, result) values "
    "('staff', :admin_text, :pat1, 'patient.create', '{}', 'OK'), "
    "('agent', null, :pat1, 'book_appointment', '{}', 'OK')",
    "insert into login_failures (username_hash, failed_attempts) values (:username_hash, 2)",
)


async def seed_phase1(engine: AsyncEngine, schema: str) -> None:
    """Rows in all 15 Phase 1 tables through the Phase 1 columns only (the schema is at 0003). Three
    appointments draw APT-000001..3 from appointment_ref_seq."""
    ids = {key: uuid.uuid7() for key in ("admin", "desk", "doc1", "doc2", "pat1", "pat2", "a1", "a2", "a3")}
    start = datetime(2031, 3, 3, 4, 0, tzinfo=UTC)
    slot = timedelta(minutes=15)
    params: dict[str, Any] = {
        **ids,
        "admin_text": str(ids["admin"]),
        "token": hashlib.sha256(b"synthetic session").digest(),
        "username_hash": hashlib.sha256(b"synthetic unknown user").digest(),
        "expires": start,
        "s1": start, "e1": start + slot, "s2": start + 2 * slot, "e2": start + 3 * slot,
        "s3": start + 4 * slot, "e3": start + 5 * slot,
    }  # fmt: skip
    async with schema_tx(engine, schema) as conn:
        for statement in PHASE1_SEED:
            await conn.execute(text(statement), {name: params[name] for name in _BIND.findall(statement)})


@pytest.fixture
def roles(settings: Settings) -> SchemaSet:
    return SchemaSet.named(settings, "test")


@pytest.fixture
async def at_0003(
    settings: Settings, clean_db: None, migrator_engine: AsyncEngine, test_engine: AsyncEngine
) -> AsyncIterator[None]:
    """An empty test schema at revision 0003; the session's schema is back at head afterwards."""
    try:
        run_alembic(settings, "downgrade", "0003")
        await reset_engines(migrator_engine, test_engine)
        yield
    finally:
        run_alembic(settings, "upgrade", "head")
        await reset_engines(migrator_engine, test_engine)


async def test_ac1_ac2_phase1_data_becomes_tenant_1_with_unchanged_counts_and_hashes(
    settings: Settings, at_0003: None, migrator_engine: AsyncEngine
) -> None:
    schema = settings.db_test_schema
    await seed_phase1(migrator_engine, schema)
    f0 = await fingerprints(migrator_engine, schema)
    identity_before = await physical_identity(migrator_engine, schema)
    sequence_before = await sequence_state(migrator_engine, schema)

    upgraded = run_alembic(settings, "upgrade", "0004")
    await reset_engines(migrator_engine)

    # AC2: the revision's own report, one JSON line of counts and hashes, equal to F0 for every table.
    report = report_of(upgraded.stdout)
    assert [report[key] for key in ("revision", "step", "schema", "ok")] == ["0004", "upgrade", schema, True]
    assert (report["changed_tables"], report["other_tenant_tables"]) == ([], [])
    assert {row["table"]: row for row in report["tables"]} == {
        table: {
            "table": table, "rows_before": f.row_count, "rows_after": f.row_count, "hash_before": f.row_hash,
            "hash_after": f.row_hash, "other_tenant_rows": 0,
        }
        for table, f in f0.items()
    }  # fmt: skip
    assert "Seed" not in upgraded.stdout
    assert "Demo Family" not in upgraded.stdout
    assert await fingerprints(migrator_engine, schema) == f0
    # Metadata-only: no table was rewritten and no row was updated (audit_log's trigger never fired).
    assert await physical_identity(migrator_engine, schema) == identity_before

    async with schema_tx(migrator_engine, schema, TENANT_1_ID) as conn:
        # AC1: every row of every Phase 1 table belongs to tenant 1.
        for table in PHASE1_TABLES:
            # A name from the frozen Phase 1 list; the tenant is bound.
            totals = f"select count(*) as total, count(*) filter (where tenant_id = :t) as t1 from {table}"  # noqa: S608
            counts = (await conn.execute(text(totals), {"t": TENANT_1_ID})).one()
            assert counts.total > 0, table
            assert counts.t1 == counts.total, table
        # AC1: tenant 1 exists with the clinic's name; its time zone and settings are tenant 1's row.
        organisations = await conn.execute(
            text("select tenant_id, legal_name, display_name, kind, version from organisations")
        )
        counters = await conn.execute(
            text("select tenant_id, counter, prefix, next_value from tenant_counters")
        )
        clinic = (
            await conn.execute(text("select tenant_id, timezone, cutoff_minutes from clinic_settings"))
        ).one()
        trigger = await conn.scalar(
            text(
                "select tgenabled::text from pg_trigger where tgname = 'audit_log_append_only' "
                "and tgrelid = to_regclass('audit_log')"
            )
        )
        assert [tuple(row) for row in organisations] == [
            (TENANT_1_ID, "Demo Family Clinic", "Demo Family Clinic", "clinic", 1)
        ]
        # The counter continues where appointment_ref_seq would; the sequence itself is untouched.
        assert [tuple(row) for row in counters] == [(TENANT_1_ID, "appointment", "APT", 4)]
    assert tuple(clinic) == (TENANT_1_ID, "Asia/Kolkata", 120)
    assert sequence_before == (3, True)
    assert await sequence_state(migrator_engine, schema) == sequence_before
    assert trigger == "O"
    assert await tables_with_column(migrator_engine, schema, "version") == VERSIONED_TABLES | {
        "organisations", "dead_letters"
    }  # fmt: skip


async def test_downgrade_restores_phase1_and_continues_the_reference_numbers(
    settings: Settings, session_factory: Factory, migrator_engine: AsyncEngine, test_engine: AsyncEngine
) -> None:
    """Data LLD 4.3 rollback: the sequence continues past tenant 1's counter; the added columns, tables and
    helper are gone; the Phase 1 fingerprints are equal."""
    schema = settings.db_test_schema
    async with session_factory() as session:
        await make_clinic_settings(session)
        doctor, patient = await make_doctor(session), await make_patient(session)
        await make_appointment(session, doctor=doctor, patient=patient, start=future_slot(10, 0))
        await session.commit()
    # clean_db onboarded tenant 1 (its organisations row); its counter is set here.
    async with schema_tx(migrator_engine, schema, TENANT_1_ID) as conn:
        await conn.execute(
            text(
                "insert into tenant_counters (counter, prefix, next_value) values ('appointment', 'APT', 50)"
            )
        )
    before = await fingerprints(migrator_engine, schema)
    try:
        downgraded = run_alembic(settings, "downgrade", "0003")
        await reset_engines(migrator_engine, test_engine)
        report = report_of(downgraded.stdout)
        assert (report["step"], report["ok"], report["changed_tables"]) == ("downgrade", True, [])
        assert await fingerprints(migrator_engine, schema) == before
        assert await sequence_state(migrator_engine, schema) == (50, False)
        assert await tables_in(migrator_engine, schema) == set(PHASE1_TABLES)
        assert await tables_with_column(migrator_engine, schema, "tenant_id") == set()
        assert await tables_with_column(migrator_engine, schema, "version") == set()
        async with schema_tx(migrator_engine, schema) as conn:
            assert await conn.scalar(text("select to_regprocedure('current_tenant_id()')")) is None
    finally:
        run_alembic(settings, "upgrade", "head")
        await reset_engines(migrator_engine, test_engine)


async def test_downgrade_refuses_while_rows_it_did_not_create_exist(
    settings: Settings, session_factory: Factory, migrator_engine: AsyncEngine, test_engine: AsyncEngine
) -> None:
    """Rule M-12: another tenant's rows stop the downgrade with counts only; it changes nothing unless data
    loss is approved."""
    schema = settings.db_test_schema
    async with session_factory() as session:
        # The settings row lets the re-upgrade's 0004 recreate tenant 1's organisation for the doctor (0006).
        await make_clinic_settings(session)
        await make_doctor(session)
        await session.commit()
    # Revision 0005 refuses a second tenant too (test_tenant_keys.py), so this test starts below it.
    run_alembic(settings, "downgrade", "0004")
    await reset_engines(migrator_engine, test_engine)
    async with schema_tx(migrator_engine, schema, TENANT_B_ID) as conn:
        await conn.execute(
            text(
                "insert into organisations (tenant_id, legal_name, display_name, kind) "
                "values (:t, 'Sunrise Hospitals', 'Sunrise Hospitals', 'chain')"
            ),
            {"t": TENANT_B_ID},
        )
        await conn.execute(
            text(
                "insert into outbox_events (event_type, aggregate_type, aggregate_id, payload, "
                "idempotency_key) values ('tenant.created', 'tenant', :t, '{}', 'k-1')"
            ),
            {"t": TENANT_B_ID},
        )
        # Phase 1 tables are not forced before revision 0009: the owner writes another tenant's row directly.
        await conn.execute(
            text("insert into doctors (name, specialty, tenant_id) values ('Dr. Sunrise', 'Cardiology', :t)"),
            {"t": TENANT_B_ID},
        )
    f0 = await fingerprints(migrator_engine, schema)
    try:
        with pytest.raises(subprocess.CalledProcessError) as caught:
            run_alembic(settings, "downgrade", "0003")
        output = caught.value.stderr + caught.value.stdout
        assert "0004 downgrade refused" in output
        assert "'organisations': 1" in output
        assert "'outbox_events': 1" in output
        assert "'doctors (other tenants)': 1" in output
        assert "Sunrise" not in output
        await reset_engines(migrator_engine, test_engine)
        assert await tables_in(migrator_engine, schema) == set(PHASE1_TABLES) | set(NEW_TABLES)
        assert await tables_with_column(migrator_engine, schema, "tenant_id") >= set(PHASE1_TABLES)

        # Security review M1: without tenant_id, tenant B's doctor would merge into tenant 1's data, so an
        # approved data loss does not cover another tenant's Phase 1 rows.
        with pytest.raises(subprocess.CalledProcessError) as caught:
            run_alembic(settings, "-x", "allow_data_loss=0004", "downgrade", "0003")
        output = caught.value.stderr + caught.value.stdout
        assert "0004 downgrade refused" in output
        assert "no flag overrides this" in output
        assert "'doctors (other tenants)': 1" in output
        assert "Sunrise" not in output
        await reset_engines(migrator_engine, test_engine)
        assert await tables_in(migrator_engine, schema) == set(PHASE1_TABLES) | set(NEW_TABLES)
        assert await tables_with_column(migrator_engine, schema, "tenant_id") >= set(PHASE1_TABLES)
        assert await fingerprints(migrator_engine, schema) == f0
        assert await tenant_rows(migrator_engine, schema, TENANT_B_ID) == {
            "organisations": 1, "outbox_events": 1, "doctors": 1,
        }  # fmt: skip

        # The flag still covers rows in this revision's own tables once no other tenant's Phase 1 row is left.
        async with schema_tx(migrator_engine, schema) as conn:
            await conn.execute(text("delete from doctors where tenant_id = :t"), {"t": TENANT_B_ID})
        run_alembic(settings, "-x", "allow_data_loss=0004", "downgrade", "0003")
        await reset_engines(migrator_engine, test_engine)
        assert await tables_in(migrator_engine, schema) == set(PHASE1_TABLES)
    finally:
        run_alembic(settings, "upgrade", "head")
        await reset_engines(migrator_engine, test_engine)


async def test_upgrade_counts_a_clinic_name_too_short_for_the_organisation(
    settings: Settings, at_0003: None, migrator_engine: AsyncEngine
) -> None:
    """Security review L1: a check constraint must not be the detector, because the driver's message would
    carry the failing row (its DETAIL) into the deploy log. The name rules are counted first."""
    schema = settings.db_test_schema
    async with schema_tx(migrator_engine, schema) as conn:
        await conn.execute(
            text(
                "insert into clinic_settings (id, clinic_name, phone, address, staff_hours_text, timezone, "
                "emergency_number) values (1, 'Q', '+12025550100', '12 Example Road', 'Daily', "
                "'Asia/Kolkata', '112')"
            )
        )
    try:
        with pytest.raises(subprocess.CalledProcessError) as caught:
            run_alembic(settings, "upgrade", "0004")
        output = caught.value.stderr + caught.value.stdout
        assert "0004 upgrade refused: 1 clinic_settings row" in output
        assert "Failing row" not in output
        assert "CheckViolation" not in output
        await reset_engines(migrator_engine)
        assert await tables_in(migrator_engine, schema) == set(PHASE1_TABLES)
    finally:
        async with schema_tx(migrator_engine, schema) as conn:
            await conn.execute(text("delete from clinic_settings"))


async def test_an_upgrade_that_cannot_get_its_lock_rolls_back_whole_and_reruns(
    settings: Settings, at_0003: None, migrator_engine: AsyncEngine
) -> None:
    """Rules M-2 and M-3: lock_timeout stops the revision, nothing of it stays, and a re-run completes.
    P2-S05-AC3: after the re-run every row is tenant 1's through the constant default, with no table rewritten
    and no row updated (no batches)."""
    schema = settings.db_test_schema
    await seed_phase1(migrator_engine, schema)
    f0 = await fingerprints(migrator_engine, schema)
    identity_before = await physical_identity(migrator_engine, schema)
    async with schema_tx(migrator_engine, schema) as holder:
        # A reader that stays in its transaction: SHARE is compatible, ALTER TABLE's ACCESS EXCLUSIVE is not.
        await holder.execute(text("lock table audit_log in access share mode"))
        with pytest.raises(subprocess.CalledProcessError) as caught:
            run_alembic(settings, "upgrade", "0004")
    assert "lock timeout" in caught.value.stderr
    await reset_engines(migrator_engine)
    assert await tables_in(migrator_engine, schema) == set(PHASE1_TABLES)
    assert await tables_with_column(migrator_engine, schema, "tenant_id") == set()
    assert await fingerprints(migrator_engine, schema) == f0

    run_alembic(settings, "upgrade", "0004")
    await reset_engines(migrator_engine)
    assert await tables_with_column(migrator_engine, schema, "tenant_id") >= set(PHASE1_TABLES)
    assert await fingerprints(migrator_engine, schema) == f0
    assert await physical_identity(migrator_engine, schema) == identity_before
    async with schema_tx(migrator_engine, schema, TENANT_1_ID) as conn:
        for table in PHASE1_TABLES:
            # A name from the frozen Phase 1 list; the tenant is bound.
            others = f"select count(*) from {table} where tenant_id is distinct from :t"  # noqa: S608
            assert await conn.scalar(text(others), {"t": TENANT_1_ID}) == 0, table


async def test_current_tenant_id_fails_closed_without_a_context(
    settings: Settings, test_engine: AsyncEngine
) -> None:
    """Data LLD 2.4, as the runtime role: unset or empty raises SQLSTATE 42501 with the exact message the unit
    of work recognises (P2-S02-AC3); a set context comes back as a uuid."""
    schema = settings.db_test_schema
    for tenant in (None, ""):
        with pytest.raises(DBAPIError) as caught:
            async with schema_tx(test_engine, schema, tenant) as conn:
                await conn.execute(text("select current_tenant_id()"))
        assert (sqlstate(caught.value), server_message(caught.value)) == (
            "42501",
            "tenant context is not set",
        )
    async with schema_tx(test_engine, schema, TENANT_B_ID) as conn:
        assert await conn.scalar(text("select current_tenant_id()")) == TENANT_B_ID


async def test_new_tables_are_born_final(
    settings: Settings, roles: SchemaSet, migrator_engine: AsyncEngine
) -> None:
    """Rule M-11 and template T1: tenant_id uuid NOT NULL defaulting to the helper (organisations: its key),
    RLS enabled and forced, one tenant_isolation policy for the runtime roles and the owner; the helper is a
    stable invoker function with an empty search_path that PUBLIC cannot execute."""
    schema = settings.db_test_schema
    async with migrator_engine.connect() as conn:
        tables = {
            row.relname: row
            for row in await conn.execute(
                text(
                    "select c.relname, c.relrowsecurity, c.relforcerowsecurity, a.attnotnull, "
                    "format_type(a.atttypid, a.atttypmod) as type, pg_get_expr(d.adbin, d.adrelid) as dflt "
                    "from pg_class c join pg_namespace n on n.oid = c.relnamespace "
                    "join pg_attribute a on a.attrelid = c.oid and a.attname = 'tenant_id' "
                    "left join pg_attrdef d on d.adrelid = c.oid and d.adnum = a.attnum "
                    "where n.nspname = :schema and c.relname = any(:tables)"
                ),
                {"schema": schema, "tables": list(NEW_TABLES)},
            )
        }
        policies = {
            (row.tablename, row.policyname): row
            for row in await conn.execute(
                text(
                    "select tablename, policyname, permissive, cmd, roles::text[] as roles, qual, with_check "
                    "from pg_policies where schemaname = :schema and tablename = any(:tables)"
                ),
                {"schema": schema, "tables": list(NEW_TABLES)},
            )
        }
        helper = (
            await conn.execute(
                text(
                    "select p.prosecdef, p.proconfig, p.provolatile::text, p.proparallel::text, "
                    "has_function_privilege('public', p.oid, 'EXECUTE') as public_exec, "
                    "has_function_privilege(:app, p.oid, 'EXECUTE') as app_exec, "
                    "has_function_privilege(:gateway, p.oid, 'EXECUTE') as gateway_exec, "
                    "has_function_privilege(:maintenance, p.oid, 'EXECUTE') as maintenance_exec, "
                    "has_function_privilege('clinic_migrator', p.oid, 'EXECUTE') as migrator_exec "
                    "from pg_proc p where p.oid = to_regprocedure(:name)"
                ),
                {
                    "app": roles.app_role,
                    "gateway": roles.gateway_role,
                    "maintenance": roles.maintenance_role,
                    "name": f"{schema}.current_tenant_id()",
                },
            )
        ).one()
        privileges: dict[tuple[str, str, str], bool] = {}
        for role in (roles.app_role, roles.gateway_role):
            for table in NEW_TABLES:
                for privilege in ("SELECT", "INSERT", "UPDATE", "DELETE"):
                    privileges[role, table, privilege] = await conn.scalar(
                        text("select has_table_privilege(:role, :table, :privilege)"),
                        {"role": role, "table": f"{schema}.{table}", "privilege": privilege},
                    )
    assert set(tables) == set(NEW_TABLES)
    assert {name for name, _ in policies} == set(NEW_TABLES)
    runtime = sorted([roles.app_role, roles.gateway_role, roles.maintenance_role, "clinic_migrator"])
    predicate = f"(tenant_id = ( SELECT {schema}.current_tenant_id() AS current_tenant_id))"
    for name, row in tables.items():
        assert (row.relrowsecurity, row.relforcerowsecurity, row.attnotnull, row.type) == (
            True, True, True, "uuid"
        ), name  # fmt: skip
        assert row.dflt == (None if name == "organisations" else f"{schema}.current_tenant_id()"), name
        policy = policies[name, "tenant_isolation"]
        assert (policy.permissive, policy.cmd, sorted(policy.roles)) == ("PERMISSIVE", "ALL", runtime), name
        assert (policy.qual, policy.with_check) == (predicate, predicate), name
    assert (helper.prosecdef, helper.proconfig, helper.provolatile, helper.proparallel) == (
        False, ['search_path=""'], "s", "s"
    )  # fmt: skip
    executable = (helper.app_exec, helper.gateway_exec, helper.maintenance_exec, helper.migrator_exec)
    assert (helper.public_exec, *executable) == (
        False, True, True, True, True
    )  # fmt: skip
    # The app role has DML on every new table (0001's default privileges); the gateway only inserts webhooks.
    assert {key for key, allowed in privileges.items() if key[0] == roles.app_role and not allowed} == set()
    assert {key for key, allowed in privileges.items() if key[0] == roles.gateway_role and allowed} == {
        (roles.gateway_role, "webhook_inbox", "INSERT")
    }


# One valid row per shared-kernel table, written under the tenant in context (tenant_id from its default).
KERNEL_ROWS = {
    "outbox_events": (
        "insert into outbox_events (event_type, aggregate_type, aggregate_id, payload, idempotency_key) "
        "values ('appointment.booked', 'appointment', gen_random_uuid(), '{}', 'k-1')"
    ),
    "webhook_inbox": (
        "insert into webhook_inbox (provider, provider_event_id, payload_sha256, purge_after) "
        "values ('telegram', 'update-1', sha256('x'::bytea), now() + interval '30 days')"
    ),
    "consumed_events": (
        "insert into consumed_events (consumer, event_id) values ('reminders', gen_random_uuid())"
    ),
    "idempotency_keys": (
        "insert into idempotency_keys (scope, key, actor, request_hash, expires_at) "
        "values ('POST /v1/appointments', 'k-1', 'agent', sha256('x'::bytea), now() + interval '1 day')"
    ),
    "scheduled_jobs": (
        "insert into scheduled_jobs (job_kind, subject_type, subject_id, due_at, idempotency_key) "
        "values ('handoff_sla', 'handoff_ticket', gen_random_uuid(), now(), 'k-1')"
    ),
    "dead_letters": (
        "insert into dead_letters (source, message_id, payload_ct, enc_key_version, error_code, "
        "first_failed_at, attempts) values ('sqs', 'm-1', sha256('x'::bytea), 1, 'HANDLER_FAILED', now(), 3)"
    ),
}


def with_explicit_tenant(insert: str) -> str:
    """The same insert naming tenant_id as its first column, bound to :tenant."""
    columns, values = insert.split(" values (", 1)
    table, rest = columns.split(" (", 1)
    return f"{table} (tenant_id, {rest} values (:tenant, {values}"


async def add_organisation(engine: AsyncEngine, schema: str, tenant: uuid.UUID, name: str) -> None:
    async with schema_tx(engine, schema, tenant) as conn:
        await conn.execute(
            text(
                "insert into organisations (tenant_id, legal_name, display_name, kind) "
                "values (:tenant, :name, :name, 'hospital')"
            ),
            {"tenant": tenant, "name": name},
        )
        await conn.execute(text("insert into tenant_counters (counter, prefix) values ('complaint', 'CMP')"))


async def test_new_tables_isolate_tenants_and_refuse_work_without_a_context(
    settings: Settings, clean_db: None, test_engine: AsyncEngine
) -> None:
    """NFR-SEC-6 for the new tables, as clinic_test_app: tenant B sees and changes none of tenant A's rows,
    cannot write a row for A, and no statement runs without a context (SQLSTATE 42501)."""
    schema = settings.db_test_schema
    tenant_a = uuid.uuid7()
    await add_organisation(test_engine, schema, tenant_a, "Hospital A")
    await add_organisation(test_engine, schema, TENANT_B_ID, "Hospital B")
    for insert in KERNEL_ROWS.values():
        async with schema_tx(test_engine, schema, tenant_a) as conn:
            await conn.execute(text(insert))

    for table in NEW_TABLES:
        # Names come from the constant tuple above; tenants are bound.
        async with schema_tx(test_engine, schema, tenant_a) as conn:
            seen = (await conn.execute(text(f"select tenant_id from {table}"))).scalars().all()  # noqa: S608
        assert seen == [tenant_a], table
        async with schema_tx(test_engine, schema, TENANT_B_ID) as conn:
            other = await conn.scalar(
                text(f"select count(*) from {table} where tenant_id = :a"),  # noqa: S608
                {"a": tenant_a},
            )
            changed = await conn.execute(
                text(f"update {table} set tenant_id = tenant_id where tenant_id = :a"),  # noqa: S608
                {"a": tenant_a},
            )
        assert (other, changed.rowcount) == (0, 0), table
        with pytest.raises(DBAPIError) as caught:
            async with schema_tx(test_engine, schema) as conn:
                await conn.execute(text(f"select count(*) from {table}"))  # noqa: S608
        assert sqlstate(caught.value) == "42501", table

    for table, insert in KERNEL_ROWS.items():
        with pytest.raises(DBAPIError) as caught:
            async with schema_tx(test_engine, schema, TENANT_B_ID) as conn:
                await conn.execute(text(with_explicit_tenant(insert)), {"tenant": tenant_a})
        assert sqlstate(caught.value) == "42501", table
        with pytest.raises(DBAPIError) as caught:
            async with schema_tx(test_engine, schema) as conn:
                await conn.execute(text(insert))
        assert sqlstate(caught.value) == "42501", table


async def test_phase1_code_without_a_context_keeps_writing_tenant_1_rows(
    settings: Settings, session_factory: Factory, migrator_engine: AsyncEngine
) -> None:
    """Until revision 0008 the Phase 1 tables keep app_access, and until 0009 the tenant-1 constant default,
    so code that sets no context works and every row it writes is tenant 1's (data LLD 4.3, 4.5)."""
    schema = settings.db_test_schema
    async with session_factory() as session:
        doctor, patient = await make_doctor(session), await make_patient(session)
        appointment = await make_appointment(session, doctor=doctor, patient=patient, start=future_slot())
        await session.commit()
    assert (doctor.tenant_id, doctor.version) == (TENANT_1_ID, 1)
    assert (appointment.tenant_id, appointment.version, appointment.ref) == (TENANT_1_ID, 1, "APT-000001")
    async with session_factory() as session:
        stored = await session.get_one(Doctor, doctor.id)
        assert (stored.tenant_id, stored.version) == (TENANT_1_ID, 1)
    async with schema_tx(migrator_engine, schema) as conn:
        for table in PHASE1_TABLES:
            others = await conn.scalar(
                text(f"select count(*) from {table} where tenant_id is distinct from :t"),  # noqa: S608
                {"t": TENANT_1_ID},
            )
            assert others == 0, table
