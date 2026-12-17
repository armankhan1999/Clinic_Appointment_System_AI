"""The shared fingerprint helper on the migrated test schema (data LLD 4.3, P1-S08-T03)."""

import hashlib
from collections.abc import Mapping
from datetime import UTC, datetime

import pytest
from db_move import ReportError, take_fingerprint
from sqlalchemy import Connection, text, update
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from clinic.config import Settings
from clinic.db.models import Appointment, Patient
from clinic.shared.tenancy import TENANT_1_ID
from fingerprint import (
    PHASE1_TABLES,
    RANGE_SIZE,
    RANGE_THRESHOLD_ROWS,
    TableFingerprint,
    differences,
    fingerprint_tables,
)

from .factories import future_slot, make_appointment, make_doctor, make_patient
from .test_tenant_foundation import schema_tx
from .test_tenant_keys import TENANT_B_ID, add_tenant_b_organisation

Factory = async_sessionmaker[AsyncSession]
EMPTY_HASH = hashlib.sha256(b"").hexdigest()


async def _seed(session_factory: Factory) -> Patient:
    async with session_factory() as session:
        doctor = await make_doctor(session)
        patient = await make_patient(session)
        await make_appointment(session, doctor=doctor, patient=patient, start=future_slot(10, 0))
        await make_appointment(session, doctor=doctor, patient=patient, start=future_slot(11, 0))
        await make_appointment(session, doctor=doctor, patient=patient, start=future_slot(12, 0))
        await session.commit()
        return patient


async def _fingerprints(
    engine: AsyncEngine,
    schema: str,
    *,
    range_threshold: int = RANGE_THRESHOLD_ROWS,
    range_size: int = RANGE_SIZE,
) -> dict[str, TableFingerprint]:
    async with schema_tx(engine, schema, TENANT_1_ID) as conn:
        result: dict[str, TableFingerprint] = await conn.run_sync(
            lambda sync: fingerprint_tables(
                sync, schema, range_threshold=range_threshold, range_size=range_size
            )
        )
        return result


async def test_every_frozen_column_exists_and_each_key_is_the_primary_key(
    settings: Settings, migrator_engine: AsyncEngine
) -> None:
    async with migrator_engine.connect() as conn:
        rows = await conn.execute(
            text("select table_name, column_name from information_schema.columns where table_schema = :s"),
            {"s": settings.db_test_schema},
        )
        columns: dict[str, set[str]] = {}
        for table, column in rows:
            columns.setdefault(table, set()).add(column)
        keys = await conn.execute(
            text(
                "select tc.table_name, kcu.column_name from information_schema.table_constraints tc "
                "join information_schema.key_column_usage kcu using (constraint_schema, constraint_name) "
                "where tc.table_schema = :s and tc.constraint_type = 'PRIMARY KEY'"
            ),
            {"s": settings.db_test_schema},
        )
        primary_keys: dict[str, str] = {}
        for table, column in keys:
            primary_keys[table] = column
    for table, spec in PHASE1_TABLES.items():
        assert set(spec.columns) <= columns[table], table
        assert primary_keys[table] == spec.key, table


async def test_counts_and_hashes_are_stable_and_empty_tables_hash_the_empty_string(
    settings: Settings, session_factory: Factory, migrator_engine: AsyncEngine
) -> None:
    await _seed(session_factory)
    first = await _fingerprints(migrator_engine, settings.db_test_schema)
    second = await _fingerprints(migrator_engine, settings.db_test_schema)
    assert differences(first, second) == []
    assert (first["appointments"].row_count, first["patients"].row_count) == (3, 1)
    assert first["appointments"].method == "whole"
    assert first["reminders"] == TableFingerprint("reminders", 0, EMPTY_HASH, "whole")


async def test_a_changed_value_changes_only_that_tables_hash(
    settings: Settings, session_factory: Factory, migrator_engine: AsyncEngine
) -> None:
    patient = await _seed(session_factory)
    before = await _fingerprints(migrator_engine, settings.db_test_schema)
    async with session_factory() as session:
        await session.execute(
            update(Patient)
            .where(Patient.id == patient.id)
            .values(updated_at=datetime(2031, 1, 1, tzinfo=UTC))
        )
        await session.commit()
    after = await _fingerprints(migrator_engine, settings.db_test_schema)
    assert differences(before, after) == ["patients"]
    assert after["patients"].row_count == before["patients"].row_count


async def test_session_settings_do_not_change_the_hash_and_are_restored(
    settings: Settings, session_factory: Factory, migrator_engine: AsyncEngine
) -> None:
    await _seed(session_factory)
    reference = await _fingerprints(migrator_engine, settings.db_test_schema)

    def under_other_settings(conn: Connection) -> tuple[Mapping[str, TableFingerprint], list[str]]:
        names = ("TimeZone", "DateStyle", "bytea_output")
        conn.execute(
            text(
                "select set_config('TimeZone', 'Asia/Kolkata', true), "
                "set_config('DateStyle', 'SQL, DMY', true), set_config('bytea_output', 'escape', true)"
            )
        )
        result = fingerprint_tables(conn, settings.db_test_schema)
        after = [conn.execute(text("select current_setting(:n)"), {"n": n}).scalar_one() for n in names]
        return result, after

    async with schema_tx(migrator_engine, settings.db_test_schema, TENANT_1_ID) as conn:
        result, restored = await conn.run_sync(under_other_settings)
    assert differences(reference, result) == []
    assert restored == ["Asia/Kolkata", "SQL, DMY", "escape"]


async def test_the_move_script_reads_tenant_1_and_refuses_a_second_tenant(
    settings: Settings, session_factory: Factory, migrator_engine: AsyncEngine
) -> None:
    """From revision 0009 on the owner reads one tenant at a time, so a fingerprint of a cluster with more
    tenants would pass over the others' rows without a word."""
    schema = settings.db_test_schema
    await _seed(session_factory)
    taken = await take_fingerprint(settings, schema)
    assert taken.tables == await _fingerprints(migrator_engine, schema)
    assert taken.tables["appointments"].row_count == 3
    async with schema_tx(migrator_engine, schema, TENANT_B_ID) as conn:
        await add_tenant_b_organisation(conn)
    with pytest.raises(ReportError, match="1 tenant"):
        await take_fingerprint(settings, schema)


async def test_large_tables_are_hashed_in_ranges(
    settings: Settings, session_factory: Factory, migrator_engine: AsyncEngine
) -> None:
    patient = await _seed(session_factory)
    whole = await _fingerprints(migrator_engine, settings.db_test_schema)
    ranged = await _fingerprints(migrator_engine, settings.db_test_schema, range_threshold=2, range_size=2)
    again = await _fingerprints(migrator_engine, settings.db_test_schema, range_threshold=2, range_size=2)
    assert ranged["appointments"].method == "ranged"
    assert ranged["appointments"].row_count == whole["appointments"].row_count == 3
    assert ranged["appointments"].row_hash != whole["appointments"].row_hash
    assert differences(ranged, again) == []
    # One-row tables stay below the threshold of 2 and keep the whole-table hash.
    assert ranged["patients"] == whole["patients"]

    async with session_factory() as session:
        await session.execute(
            update(Appointment)
            .where(Appointment.patient_id == patient.id, Appointment.start_time == future_slot(12, 0))
            .values(updated_at=datetime(2031, 1, 1, tzinfo=UTC))
        )
        await session.commit()
    changed = await _fingerprints(migrator_engine, settings.db_test_schema, range_threshold=2, range_size=2)
    assert differences(ranged, changed) == ["appointments"]
