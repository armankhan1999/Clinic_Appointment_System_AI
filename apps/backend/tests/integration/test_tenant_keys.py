"""Tenant revision 0005: (tenant_id, id) keys, tenant_id NOT NULL and per-tenant natural keys
(P2-S04-AC3, AC4; data LLD 1.2, 2.8, 4.1 rules M-4, M-6, M-10, M-12, 4.3, 4.4).

Tenant B's rows are written by the owner with an explicit tenant_id: the Phase 1 tables are not forced before
revision 0009, so this is how a second tenant's rows look to the database in release R0. All data is
synthetic (phones in the fictional range +1 202-555-01xx).
"""

import asyncio
import subprocess
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, AsyncSession, async_sessionmaker

from clinic.config import Settings
from clinic.db.models import ClinicInfo, StaffUser
from clinic.db.session import COMMAND_TIMEOUT_S
from clinic.services.admin import TOPIC_TAKEN_CONSTRAINTS, USERNAME_TAKEN_CONSTRAINTS
from clinic.services.booking import DOUBLE_BOOKING_CONSTRAINTS, constraint_name
from fingerprint import PHASE1_TABLES

from .conftest import run_alembic
from .factories import future_slot, make_appointment, make_doctor, make_patient
from .test_tenant_foundation import fingerprints, reset_engines, schema_tx

Factory = async_sessionmaker[AsyncSession]

TENANT_B_ID = uuid.UUID("0190a5f2-0000-7000-8000-00000000000b")
PHONE, TELEGRAM_ID = "+12025550131", 7_000_000_131
# Data LLD 4.3: uq_<table>_tenant_id_id on every Phase 1 table with an id; login_failures is keyed by
# username_hash (section 3.3) and has none.
KEYED_TABLES = tuple(table for table, spec in PHASE1_TABLES.items() if spec.key == "id")
HEALTHY: dict[str, list[str]] = {"invalid": [], "unvalidated": [], "temporary": []}

# (name, table, key) as pg_get_indexdef prints them. Section 4.4's per-tenant keys and the double-booking
# guard rebuilt with tenant_id leading (task P2-S04-T02).
TENANT_KEYS = (
    ("ux_patients_tenant_phone", "patients", "(tenant_id, phone) WHERE (phone IS NOT NULL)"),
    (
        "ux_patients_tenant_telegram", "patients",
        "(tenant_id, telegram_user_id) WHERE (telegram_user_id IS NOT NULL)",
    ),
    ("ux_appointments_tenant_ref", "appointments", "(tenant_id, ref)"),
    ("ux_staff_users_tenant_username", "staff_users", "(tenant_id, lower(username))"),
    ("uq_clinic_info_topic", "clinic_info", "(tenant_id, topic)"),
    (
        "ux_appt_doctor_start_booked", "appointments",
        "(tenant_id, doctor_id, start_time) WHERE (status = 'booked'::text)",
    ),
)  # fmt: skip
# The same keys as Phase 1 built them (0001_baseline.py:66, :168-169, :203, :226-227, :322).
PHASE1_KEYS = (
    ("uq_patients_phone", "patients", "(phone)"),
    ("uq_patients_telegram_user_id", "patients", "(telegram_user_id)"),
    ("uq_appointments_ref", "appointments", "(ref)"),
    ("ux_staff_users_username_lower", "staff_users", "(lower(username))"),
    ("uq_clinic_info_topic", "clinic_info", "(topic)"),
    (
        "ux_appt_doctor_start_booked", "appointments",
        "(doctor_id, start_time) WHERE (status = 'booked'::text)",
    ),
)  # fmt: skip
# Phase 1 declared four of them as UNIQUE constraints; the user-name and slot keys were plain indexes.
PHASE1_CONSTRAINTS = ("uq_patients_phone", "uq_patients_telegram_user_id", "uq_appointments_ref")
GLOBAL_KEYS = (*PHASE1_CONSTRAINTS, "ux_staff_users_username_lower")


def unique_indexes(schema: str, keys: tuple[tuple[str, str, str], ...]) -> dict[str, str]:
    return {
        name: f"CREATE UNIQUE INDEX {name} ON {schema}.{table} USING btree {key}" for name, table, key in keys
    }


async def index_definitions(engine: AsyncEngine, schema: str) -> dict[str, str]:
    async with engine.connect() as conn:
        rows = await conn.execute(
            text("select indexname, indexdef from pg_indexes where schemaname = :s"), {"s": schema}
        )
        return {row.indexname: row.indexdef for row in rows}


async def constraint_types(engine: AsyncEngine, schema: str) -> dict[str, str]:
    """Constraint name -> contype (cast to text: asyncpg returns "char" as bytes)."""
    async with engine.connect() as conn:
        rows = await conn.execute(
            text(
                "select c.conname, c.contype::text as contype from pg_constraint c "
                "join pg_namespace n on n.oid = c.connamespace where n.nspname = :s"
            ),
            {"s": schema},
        )
        return {row.conname: row.contype for row in rows}


async def schema_health(engine: AsyncEngine, schema: str) -> dict[str, list[str]]:
    """What a finished revision must not leave behind: invalid indexes, unvalidated constraints and the
    stand-ins of a rebuild (suffix _t or _p)."""
    queries = {
        "invalid": (
            "select c.relname from pg_index i join pg_class c on c.oid = i.indexrelid "
            "join pg_namespace n on n.oid = c.relnamespace where n.nspname = :s and not i.indisvalid"
        ),
        "unvalidated": (
            "select c.conname from pg_constraint c join pg_namespace n on n.oid = c.connamespace "
            "where n.nspname = :s and not c.convalidated"
        ),
        "temporary": (
            "select c.relname from pg_class c join pg_namespace n on n.oid = c.relnamespace "
            "where n.nspname = :s and c.relkind = 'i' and c.relname ~ '_[tp]$' "
            "union all select c.conname from pg_constraint c join pg_namespace n on n.oid = c.connamespace "
            "where n.nspname = :s and c.conname ~ '_[tp]$'"
        ),
    }
    async with engine.connect() as conn:
        return {
            name: sorted((await conn.execute(text(query), {"s": schema})).scalars())
            for name, query in queries.items()
        }


async def tenant_id_nullable(engine: AsyncEngine, schema: str) -> dict[str, bool]:
    async with engine.connect() as conn:
        rows = await conn.execute(
            text(
                "select table_name, is_nullable = 'YES' as nullable from information_schema.columns "
                "where table_schema = :s and column_name = 'tenant_id' and table_name = any(:tables)"
            ),
            {"s": schema, "tables": list(PHASE1_TABLES)},
        )
        return {row.table_name: row.nullable for row in rows}


async def add_tenant_b_organisation(conn: AsyncConnection) -> None:
    await conn.execute(
        text(
            "insert into organisations (tenant_id, legal_name, display_name, kind) "
            "values (:t, 'Sunrise Hospitals', 'Sunrise Hospitals', 'chain')"
        ),
        {"t": TENANT_B_ID},
    )


async def execute_with(conn: AsyncConnection, statement: str, params: dict[str, object]) -> None:
    """Bind only the parameters the statement names."""
    named = {name: value for name, value in params.items() if f":{name}" in statement}
    await conn.execute(text(statement), named)


async def add_tenant_b_rows(conn: AsyncConnection, *, ref: str) -> None:
    """Tenant B holds the same phone, Telegram ID, user name (other case), FAQ topic and reference as
    tenant 1."""
    doctor, patient = uuid.uuid7(), uuid.uuid7()
    start = future_slot(10, 0)
    params: dict[str, object] = {
        "t": TENANT_B_ID, "doctor": doctor, "patient": patient, "phone": PHONE, "tg": TELEGRAM_ID, "ref": ref,
        "start": start, "end": start + timedelta(minutes=15), "now": datetime.now(UTC),
    }  # fmt: skip
    for statement in (
        "insert into staff_users (tenant_id, username, display_name, password_hash, role) "
        "values (:t, 'RIYA', 'Riya B', 'placeholder-hash', 'receptionist')",
        "insert into doctors (tenant_id, id, name, specialty) "
        "values (:t, :doctor, 'Dr. Sunrise', 'Cardiology')",
        "insert into patients (tenant_id, id, phone, telegram_user_id, full_name, consent_at, "
        "consent_source, registered_via) "
        "values (:t, :patient, :phone, :tg, 'Sunrise Patient', :now, 'telegram', 'bot')",
        "insert into appointments (tenant_id, ref, patient_id, doctor_id, start_time, end_time, source) "
        "values (:t, :ref, :patient, :doctor, :start, :end, 'bot')",
        "insert into clinic_info (tenant_id, topic, answer) "
        "values (:t, 'parking', 'Valet parking at gate 2.')",
    ):
        await execute_with(conn, statement, params)


async def test_ac3_two_tenants_can_hold_the_same_natural_keys(
    settings: Settings, session_factory: Factory, migrator_engine: AsyncEngine
) -> None:
    """P2-S04-AC3: phone, Telegram ID, lower(user name), FAQ topic and reference are unique per tenant, so
    two hospitals can each hold the same phone number."""
    schema = settings.db_test_schema
    async with session_factory() as session:
        session.add(StaffUser(username="riya", display_name="Riya", password_hash="x", role="receptionist"))
        session.add(ClinicInfo(topic="parking", answer="Free parking at the back."))
        doctor = await make_doctor(session)
        patient = await make_patient(session, phone=PHONE, telegram_user_id=TELEGRAM_ID)
        booked = await make_appointment(session, doctor=doctor, patient=patient, start=future_slot(10, 0))
        await session.commit()
    async with schema_tx(migrator_engine, schema, TENANT_B_ID) as conn:
        await add_tenant_b_organisation(conn)
        await add_tenant_b_rows(conn, ref=booked.ref)
    async with schema_tx(migrator_engine, schema) as conn:
        shared = await conn.execute(
            text(
                "select (select count(distinct tenant_id) from patients where phone = :phone), "
                "(select count(distinct tenant_id) from patients where telegram_user_id = :tg), "
                "(select count(distinct tenant_id) from staff_users where lower(username) = 'riya'), "
                "(select count(distinct tenant_id) from clinic_info where topic = 'parking'), "
                "(select count(distinct tenant_id) from appointments where ref = :ref)"
            ),
            {"phone": PHONE, "tg": TELEGRAM_ID, "ref": booked.ref},
        )
        assert tuple(shared.one()) == (2, 2, 2, 2, 2)


DUPLICATES_IN_TENANT_B = {
    "ux_patients_tenant_phone": (
        "insert into patients (tenant_id, phone, full_name, consent_at, consent_source, registered_via) "
        "values (:t, :phone, 'Second Patient', now(), 'staff_verbal', 'staff')"
    ),
    "ux_patients_tenant_telegram": (
        "insert into patients (tenant_id, phone, telegram_user_id, full_name, consent_at, consent_source, "
        "registered_via) values (:t, '+12025550132', :tg, 'Second Patient', now(), 'telegram', 'bot')"
    ),
    "ux_staff_users_tenant_username": (
        "insert into staff_users (tenant_id, username, display_name, password_hash, role) "
        "values (:t, 'Riya', 'Another Riya', 'placeholder-hash', 'receptionist')"
    ),
    "uq_clinic_info_topic": (
        "insert into clinic_info (tenant_id, topic, answer) values (:t, 'parking', 'Again.')"
    ),
    "ux_appointments_tenant_ref": (
        "insert into appointments (tenant_id, ref, patient_id, doctor_id, start_time, end_time, source) "
        "select tenant_id, ref, patient_id, doctor_id, start_time + interval '1 day', "
        "end_time + interval '1 day', source from appointments where tenant_id = :t"
    ),
}


async def test_ac3_a_duplicate_inside_one_tenant_is_refused_by_the_per_tenant_key(
    settings: Settings, clean_db: None, migrator_engine: AsyncEngine
) -> None:
    schema = settings.db_test_schema
    async with schema_tx(migrator_engine, schema, TENANT_B_ID) as conn:
        await add_tenant_b_organisation(conn)
        await add_tenant_b_rows(conn, ref="APT-000777")
    refused: dict[str, str | None] = {}
    params: dict[str, object] = {"t": TENANT_B_ID, "phone": PHONE, "tg": TELEGRAM_ID}
    for expected, statement in DUPLICATES_IN_TENANT_B.items():
        with pytest.raises(IntegrityError) as caught:
            async with schema_tx(migrator_engine, schema, TENANT_B_ID) as conn:
                await execute_with(conn, statement, params)
        refused[expected] = constraint_name(caught.value)
    assert refused == {name: name for name in DUPLICATES_IN_TENANT_B}


async def test_ac3_ac4_global_keys_are_replaced_by_tenant_leading_keys(
    settings: Settings, migrator_engine: AsyncEngine
) -> None:
    """Section 4.4: the global keys are gone, the per-tenant keys lead with tenant_id, and the double-booking
    guard keeps its name and status = 'booked' predicate with tenant_id leading (P2-S04-AC4 in R0)."""
    schema = settings.db_test_schema
    definitions = await index_definitions(migrator_engine, schema)
    constraints = await constraint_types(migrator_engine, schema)
    expected = unique_indexes(schema, TENANT_KEYS)
    assert {name: definitions.get(name) for name in expected} == expected
    assert [name for name in GLOBAL_KEYS if name in definitions or name in constraints] == []
    # The FAQ key keeps its constraint form and its name, which services/admin.py matches (rule M-10).
    assert constraints["uq_clinic_info_topic"] == "u"


async def test_ac4_tenant_id_is_not_null_with_a_tenant_leading_unique_key(
    settings: Settings, migrator_engine: AsyncEngine
) -> None:
    """Data LLD 1.2 and 2.8: tenant_id NOT NULL on all 15 Phase 1 tables (by the CHECK route, rule M-6, so no
    helper CHECK stays) and UNIQUE (tenant_id, id) attached as a constraint on each table with an id."""
    schema = settings.db_test_schema
    assert await tenant_id_nullable(migrator_engine, schema) == dict.fromkeys(PHASE1_TABLES, False)
    definitions = await index_definitions(migrator_engine, schema)
    constraints = await constraint_types(migrator_engine, schema)
    keys = tuple((f"uq_{table}_tenant_id_id", table, "(tenant_id, id)") for table in KEYED_TABLES)
    assert {name: definitions.get(name) for name, _, _ in keys} == unique_indexes(schema, keys)
    assert {name: constraints.get(name) for name, _, _ in keys} == {name: "u" for name, _, _ in keys}
    assert [name for name in constraints if name.endswith("_tenant_id_not_null")] == []
    assert await schema_health(migrator_engine, schema) == HEALTHY


async def test_m10_the_names_services_map_are_the_names_of_the_keys(
    settings: Settings, migrator_engine: AsyncEngine
) -> None:
    """Rule M-10: every unique or exclusion key that refuses a taken slot, user name or FAQ topic carries a
    name that release N0 turns into a conflict (409), never a 500."""
    schema = settings.db_test_schema
    async with migrator_engine.connect() as conn:
        rows = await conn.execute(
            text(
                "select t.relname as tbl, i.relname as name, pg_get_indexdef(x.indexrelid) as definition "
                "from pg_index x join pg_class i on i.oid = x.indexrelid "
                "join pg_class t on t.oid = x.indrelid "
                "join pg_namespace n on n.oid = t.relnamespace "
                "left join pg_constraint c on c.conindid = x.indexrelid "
                "where n.nspname = :s and (x.indisunique or c.contype = 'x')"
            ),
            {"s": schema},
        )
        keys = [(row.tbl, row.name, row.definition) for row in rows]
    slot = {name for table, name, d in keys if table == "appointments" and "doctor_id" in d}
    username = {name for table, name, d in keys if table == "staff_users" and "username" in d}
    topic = {name for table, name, d in keys if table == "clinic_info" and "topic" in d}
    assert slot == {"ux_appt_doctor_start_booked", "ex_appt_no_overlap"}
    assert slot <= DOUBLE_BOOKING_CONSTRAINTS
    assert username == {"ux_staff_users_tenant_username"}
    assert username <= USERNAME_TAKEN_CONSTRAINTS
    assert topic == {"uq_clinic_info_topic"}
    assert topic <= TOPIC_TAKEN_CONSTRAINTS


async def test_downgrade_restores_the_phase1_keys_without_changing_a_row(
    settings: Settings, session_factory: Factory, migrator_engine: AsyncEngine, test_engine: AsyncEngine
) -> None:
    """Section 4.3 rollback of 0005: the global keys come back under their Phase 1 names and definitions,
    tenant_id is nullable again and the (tenant_id, id) keys are gone; no row changes."""
    schema = settings.db_test_schema
    async with session_factory() as session:
        doctor = await make_doctor(session)
        patient = await make_patient(session, phone=PHONE, telegram_user_id=TELEGRAM_ID)
        await make_appointment(session, doctor=doctor, patient=patient, start=future_slot(10, 0))
        await session.commit()
    before = await fingerprints(migrator_engine, schema)
    try:
        run_alembic(settings, "downgrade", "0004")
        await reset_engines(migrator_engine, test_engine)
        definitions = await index_definitions(migrator_engine, schema)
        constraints = await constraint_types(migrator_engine, schema)
        expected = unique_indexes(schema, PHASE1_KEYS)
        assert {name: definitions.get(name) for name in expected} == expected
        restored = (*PHASE1_CONSTRAINTS, "uq_clinic_info_topic")
        assert {name: constraints.get(name) for name in restored} == dict.fromkeys(restored, "u")
        tenant_only = {name for name, _, _ in TENANT_KEYS} - set(expected)
        assert [name for name in tenant_only if name in definitions] == []
        assert [table for table in KEYED_TABLES if f"uq_{table}_tenant_id_id" in constraints] == []
        assert await tenant_id_nullable(migrator_engine, schema) == dict.fromkeys(PHASE1_TABLES, True)
        assert await schema_health(migrator_engine, schema) == HEALTHY
        assert await fingerprints(migrator_engine, schema) == before
    finally:
        run_alembic(settings, "upgrade", "head")
        await reset_engines(migrator_engine, test_engine)
    assert await fingerprints(migrator_engine, schema) == before


async def test_downgrade_refuses_while_two_tenants_share_a_natural_key(
    settings: Settings, session_factory: Factory, migrator_engine: AsyncEngine, test_engine: AsyncEngine
) -> None:
    """Rule M-12: the global key cannot be rebuilt over two tenants' equal values, so the downgrade stops
    with counts only and leaves the per-tenant keys in place."""
    schema = settings.db_test_schema
    async with session_factory() as session:
        await make_patient(session, phone=PHONE)
        await session.commit()
    # Revision 0008 refuses a second tenant too (test_tenant_policies.py), so this starts below it.
    run_alembic(settings, "downgrade", "0007")
    await reset_engines(migrator_engine, test_engine)
    async with schema_tx(migrator_engine, schema, TENANT_B_ID) as conn:
        await add_tenant_b_organisation(conn)
        await conn.execute(
            text(
                "insert into patients (tenant_id, phone, full_name, consent_at, consent_source, "
                "registered_via) values (:t, :phone, 'Sunrise Patient', now(), 'staff_verbal', 'staff')"
            ),
            {"t": TENANT_B_ID, "phone": PHONE},
        )
    try:
        with pytest.raises(subprocess.CalledProcessError) as caught:
            run_alembic(settings, "downgrade", "0004")
        output = caught.value.stderr + caught.value.stdout
        assert "0005 downgrade refused" in output
        assert "'patients.phone': 1" in output
        assert PHONE not in output
        assert "Sunrise" not in output
        await reset_engines(migrator_engine, test_engine)
        definitions = await index_definitions(migrator_engine, schema)
        expected = unique_indexes(schema, TENANT_KEYS)["ux_patients_tenant_phone"]
        assert definitions.get("ux_patients_tenant_phone") == expected
        assert "uq_patients_phone" not in definitions
        assert await tenant_id_nullable(migrator_engine, schema) == dict.fromkeys(PHASE1_TABLES, False)
    finally:
        run_alembic(settings, "upgrade", "head")
        await reset_engines(migrator_engine, test_engine)


async def test_an_interrupted_upgrade_resumes_and_rebuilds_an_invalid_index(
    settings: Settings, session_factory: Factory, migrator_engine: AsyncEngine, test_engine: AsyncEngine
) -> None:
    """Rules M-2 and M-4: a concurrent build that died leaves an INVALID index; the re-run drops and
    rebuilds it, keeps what is valid, and finishes with nothing invalid or temporary left."""
    schema = settings.db_test_schema
    async with session_factory() as session:
        await make_patient(session, phone=PHONE)
        await session.commit()
    try:
        run_alembic(settings, "downgrade", "0004")
        await reset_engines(migrator_engine, test_engine)
        async with migrator_engine.connect() as conn:
            auto = await conn.execution_options(isolation_level="AUTOCOMMIT")
            # A build that fails on the first row (1 / 0), as a killed or timed-out build would leave it.
            with pytest.raises(DBAPIError, match="division by zero"):
                await auto.execute(
                    text(
                        f'create unique index concurrently ux_patients_tenant_phone on "{schema}".patients '
                        "(tenant_id, (1 / (length(phone) - length(phone))))"
                    )
                )
        assert (await schema_health(migrator_engine, schema))["invalid"] == ["ux_patients_tenant_phone"]

        run_alembic(settings, "upgrade", "0005")
        await reset_engines(migrator_engine, test_engine)
        definitions = await index_definitions(migrator_engine, schema)
        expected = unique_indexes(schema, TENANT_KEYS)["ux_patients_tenant_phone"]
        assert definitions["ux_patients_tenant_phone"] == expected
        assert await schema_health(migrator_engine, schema) == HEALTHY
    finally:
        run_alembic(settings, "upgrade", "head")
        await reset_engines(migrator_engine, test_engine)


async def until_blocked_by(engine: AsyncEngine, pid: int, limit_s: float = 120) -> None:
    """Wait until some session waits for `pid`'s locks."""
    deadline = asyncio.get_running_loop().time() + limit_s
    while asyncio.get_running_loop().time() < deadline:
        async with engine.connect() as conn:
            blocked = await conn.scalar(
                text("select count(*) from pg_stat_activity where :pid = any(pg_blocking_pids(pid))"),
                {"pid": pid},
            )
        if blocked:
            return
        await asyncio.sleep(0.5)
    pytest.fail(f"nothing waited for the writer within {limit_s} s")


async def test_a_concurrent_build_outlasts_the_client_command_timeout(
    settings: Settings, session_factory: Factory, migrator_engine: AsyncEngine, test_engine: AsyncEngine
) -> None:
    """Rule M-4: CREATE INDEX CONCURRENTLY waits for every open writer of its table, bounded by lock_timeout;
    the migration's connection must not cancel it at the application's client-side command timeout
    (clinic.db.session.COMMAND_TIMEOUT_S), which would leave it half built."""
    schema = settings.db_test_schema
    async with session_factory() as session:
        await make_patient(session, phone=PHONE)
        await session.commit()
    try:
        run_alembic(settings, "downgrade", "0004")
        await reset_engines(migrator_engine, test_engine)
        async with schema_tx(migrator_engine, schema) as writer:
            # An open writer of patients (ROW EXCLUSIVE), as a slow request would hold it.
            await writer.execute(text("update patients set updated_at = updated_at where false"))
            writer_pid = await writer.scalar(text("select pg_backend_pid()"))
            upgrade = asyncio.create_task(asyncio.to_thread(run_alembic, settings, "upgrade", "0005"))
            await until_blocked_by(migrator_engine, writer_pid)
            await asyncio.sleep(COMMAND_TIMEOUT_S + 5)
            assert not upgrade.done(), "the build is still waiting for the writer"
        upgraded = await upgrade
        assert '"step": "upgrade"' in upgraded.stdout
        await reset_engines(migrator_engine, test_engine)
        assert await schema_health(migrator_engine, schema) == HEALTHY
    finally:
        run_alembic(settings, "upgrade", "head")
        await reset_engines(migrator_engine, test_engine)


async def test_downgrade_refuses_while_a_second_tenant_holds_phase1_rows(
    settings: Settings, session_factory: Factory, migrator_engine: AsyncEngine, test_engine: AsyncEngine
) -> None:
    """Security review L-2 (rule M-12): over two tenants' rows the rebuilt global keys would let one tenant
    learn another's values from a conflict, and a row written after a shared-value count would make the build
    the detector. The downgrade refuses while a second tenant holds Phase 1 rows, with counts only, before it
    changes anything; no flag overrides it."""
    schema = settings.db_test_schema
    async with session_factory() as session:
        await make_doctor(session)
        await session.commit()
    # Revision 0008 refuses a second tenant too (test_tenant_policies.py), so this starts below it.
    run_alembic(settings, "downgrade", "0007")
    await reset_engines(migrator_engine, test_engine)
    async with schema_tx(migrator_engine, schema, TENANT_B_ID) as conn:
        await add_tenant_b_organisation(conn)
        await conn.execute(
            text("insert into doctors (tenant_id, name, specialty) values (:t, 'Dr. Sunrise', 'Cardiology')"),
            {"t": TENANT_B_ID},
        )
    before = await fingerprints(migrator_engine, schema)
    try:
        with pytest.raises(subprocess.CalledProcessError) as caught:
            run_alembic(settings, "downgrade", "0004")
        output = caught.value.stderr + caught.value.stdout
        assert "0005 downgrade refused: rows of 2 tenants" in output
        assert "no flag overrides" in output
        assert "Sunrise" not in output
        assert str(TENANT_B_ID) not in output
        await reset_engines(migrator_engine, test_engine)
        assert await tenant_id_nullable(migrator_engine, schema) == dict.fromkeys(PHASE1_TABLES, False)
        assert "ux_patients_tenant_phone" in await index_definitions(migrator_engine, schema)
        assert await fingerprints(migrator_engine, schema) == before
    finally:
        run_alembic(settings, "upgrade", "head")
        await reset_engines(migrator_engine, test_engine)


async def test_an_upgrade_refuses_to_build_on_a_half_finished_downgrade(
    settings: Settings, clean_db: None, migrator_engine: AsyncEngine, test_engine: AsyncEngine
) -> None:
    """Rule M-2: a downgrade of 0005 that stops half way leaves the version at 0005 with the tenant keys
    already dropped. An upgrade from there must not reach head without them: 0006 refuses, changes nothing
    and names the way out, which is to finish the downgrade first."""
    schema = settings.db_test_schema
    try:
        run_alembic(settings, "downgrade", "0005")
        async with schema_tx(migrator_engine, schema) as reader:
            # A slow report on audit_log: 0005 reaches that table last, after the keys are gone.
            await reader.execute(text("lock table audit_log in access share mode"))
            with pytest.raises(subprocess.CalledProcessError) as stopped:
                await asyncio.to_thread(run_alembic, settings, "downgrade", "0004")
        assert "lock timeout" in stopped.value.stderr
        assert "ux_patients_tenant_phone" not in await index_definitions(migrator_engine, schema)

        with pytest.raises(subprocess.CalledProcessError) as refused:
            run_alembic(settings, "upgrade", "head")
        assert "0006 upgrade refused: revision 0005 is incomplete" in refused.value.stderr
        assert "downgrade 0004" in refused.value.stderr
    finally:
        run_alembic(settings, "downgrade", "0004")
        run_alembic(settings, "upgrade", "head")
        await reset_engines(migrator_engine, test_engine)
    definitions = await index_definitions(migrator_engine, schema)
    expected = unique_indexes(schema, TENANT_KEYS)
    assert {name: definitions.get(name) for name in expected} == expected
    assert await tenant_id_nullable(migrator_engine, schema) == dict.fromkeys(PHASE1_TABLES, False)
    assert await schema_health(migrator_engine, schema) == HEALTHY
