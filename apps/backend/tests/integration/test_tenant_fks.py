"""Tenant revision 0006: composite tenant foreign keys and root keys to organisations (P2-S04-AC1; data LLD
1.1, 1.2, 4.1 rules M-5, M-12, 4.3).

Tenant B's rows are written by the owner with an explicit tenant_id, as in test_tenant_keys.py. All data is
synthetic.
"""

import subprocess
import uuid
from datetime import time, timedelta
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, AsyncSession, async_sessionmaker

from clinic.config import Settings
from clinic.services.booking import constraint_name
from fingerprint import PHASE1_TABLES

from .conftest import run_alembic
from .factories import (
    add_main_branch,
    add_schedule,
    future_slot,
    make_appointment,
    make_clinic_settings,
    make_doctor,
    make_patient,
)
from .test_tenant_foundation import fingerprints, reset_engines, schema_tx
from .test_tenant_keys import HEALTHY, TENANT_B_ID, add_tenant_b_organisation, schema_health

Factory = async_sessionmaker[AsyncSession]

TENANT_C_ID = uuid.UUID("0190a5f2-0000-7000-8000-00000000000c")  # never onboarded
TENANT_1_ID = uuid.UUID("00000000-0000-7000-8000-000000000001")  # 0004_tenant_foundation.py:71
# What 0006 creates first; the M-1 test creates it itself to resume a run that stopped right after it.
DIRECTORY_POLICY = (
    "create policy tenant_directory on organisations as permissive for select to clinic_migrator using (true)"
)
# The 18 Phase 1 foreign keys (0001_baseline.py:78-79, :108, :137-138, :152-153, :212-219, :246-247,
# :266-269, :290-292, :306-308, :325): name -> (table, column, parent, pg_constraint.confdeltype).
# ON DELETE stays as Phase 1 has it (data LLD 4.3): c = CASCADE, r = RESTRICT, a = NO ACTION.
PHASE1_FKS = {
    "fk_staff_sessions_staff_user_id": ("staff_sessions", "staff_user_id", "staff_users", "c"),
    "fk_clinic_settings_updated_by": ("clinic_settings", "updated_by", "staff_users", "a"),
    "fk_doctor_schedules_doctor_id": ("doctor_schedules", "doctor_id", "doctors", "r"),
    "fk_doctor_leaves_doctor_id": ("doctor_leaves", "doctor_id", "doctors", "r"),
    "fk_doctor_leaves_created_by": ("doctor_leaves", "created_by", "staff_users", "a"),
    "fk_appointments_patient_id": ("appointments", "patient_id", "patients", "r"),
    "fk_appointments_doctor_id": ("appointments", "doctor_id", "doctors", "r"),
    "fk_appointments_rescheduled_from": ("appointments", "rescheduled_from", "appointments", "a"),
    "fk_appointments_created_by_staff_id": ("appointments", "created_by_staff_id", "staff_users", "a"),
    "fk_appointments_attendance_marked_by": ("appointments", "attendance_marked_by", "staff_users", "a"),
    "fk_reminders_appointment_id": ("reminders", "appointment_id", "appointments", "r"),
    "fk_notifications_appointment_id": ("notifications", "appointment_id", "appointments", "r"),
    "fk_notifications_patient_id": ("notifications", "patient_id", "patients", "r"),
    "fk_handoff_tickets_patient_id": ("handoff_tickets", "patient_id", "patients", "r"),
    "fk_handoff_tickets_resolved_by": ("handoff_tickets", "resolved_by", "staff_users", "a"),
    "fk_emergency_alerts_patient_id": ("emergency_alerts", "patient_id", "patients", "r"),
    "fk_emergency_alerts_acknowledged_by": ("emergency_alerts", "acknowledged_by", "staff_users", "a"),
    "fk_clinic_info_updated_by": ("clinic_info", "updated_by", "staff_users", "a"),
}
# Root tables (no tenant-scoped parent): data LLD 4.3's list and login_failures (section 3, its spec).
ROOT_TABLES = ("staff_users", "clinic_settings", "doctors", "patients", "clinic_info", "login_failures")


async def foreign_keys(engine: AsyncEngine, schema: str) -> dict[str, dict[str, Any]]:
    """Every foreign key in the schema: table, columns, parent, parent columns, ON DELETE and validity."""
    async with engine.connect() as conn:
        rows = await conn.execute(
            text(
                "select c.conname, t.relname as tbl, p.relname as parent, c.confdeltype::text as on_delete, "
                "c.convalidated, "
                "array(select a.attname::text from unnest(c.conkey) with ordinality k(n, i) "
                "join pg_attribute a on a.attrelid = c.conrelid and a.attnum = k.n order by k.i) as cols, "
                "array(select a.attname::text from unnest(c.confkey) with ordinality k(n, i) "
                "join pg_attribute a on a.attrelid = c.confrelid and a.attnum = k.n order by k.i) "
                "as parent_cols "
                "from pg_constraint c join pg_class t on t.oid = c.conrelid "
                "join pg_class p on p.oid = c.confrelid join pg_namespace n on n.oid = c.connamespace "
                "where n.nspname = :s and c.contype = 'f'"
            ),
            {"s": schema},
        )
        return {
            row.conname: {
                "table": row.tbl, "columns": list(row.cols), "parent": row.parent,
                "parent_columns": list(row.parent_cols), "on_delete": row.on_delete,
                "valid": row.convalidated,
            }
            for row in rows
        }  # fmt: skip


async def tenant_tables(engine: AsyncEngine, schema: str) -> set[str]:
    async with engine.connect() as conn:
        rows = await conn.execute(
            text(
                "select c.relname from pg_class c join pg_namespace n on n.oid = c.relnamespace "
                "join pg_attribute a on a.attrelid = c.oid and a.attname = 'tenant_id' "
                "and not a.attisdropped "
                "where n.nspname = :s and c.relkind in ('r', 'p')"
            ),
            {"s": schema},
        )
        return set(rows.scalars())


async def organisations_forced(engine: AsyncEngine, schema: str) -> bool:
    """0006 never lifts FORCE ROW LEVEL SECURITY: the owner reads organisations through tenant_directory."""
    async with engine.connect() as conn:
        forced = await conn.scalar(
            text(
                "select c.relforcerowsecurity from pg_class c join pg_namespace n on n.oid = c.relnamespace "
                "where n.nspname = :s and c.relname = 'organisations'"
            ),
            {"s": schema},
        )
    return bool(forced)


async def directory_policy(engine: AsyncEngine, schema: str) -> tuple[str, list[str], str] | None:
    async with engine.connect() as conn:
        row = (
            await conn.execute(
                text(
                    "select cmd, roles::text[] as roles, qual from pg_policies "
                    "where schemaname = :s and tablename = 'organisations' "
                    "and policyname = 'tenant_directory'"
                ),
                {"s": schema},
            )
        ).one_or_none()
    return None if row is None else (row.cmd, list(row.roles), row.qual)


def tenant_shape() -> dict[str, dict[str, Any]]:
    composite = {
        name: {
            "table": table, "columns": ["tenant_id", column], "parent": parent,
            "parent_columns": ["tenant_id", "id"], "on_delete": on_delete, "valid": True,
        }
        for name, (table, column, parent, on_delete) in PHASE1_FKS.items()
    }  # fmt: skip
    roots = {
        f"fk_{table}_tenant_id": {
            "table": table, "columns": ["tenant_id"], "parent": "organisations",
            "parent_columns": ["tenant_id"], "on_delete": "r", "valid": True,
        }
        for table in ROOT_TABLES
    }  # fmt: skip
    return composite | roots


def phase1_shape() -> dict[str, dict[str, Any]]:
    return {
        name: {
            "table": table, "columns": [column], "parent": parent, "parent_columns": ["id"],
            "on_delete": on_delete, "valid": True,
        }
        for name, (table, column, parent, on_delete) in PHASE1_FKS.items()
    }  # fmt: skip


# Keys later revisions added to Phase 1 tables; test_schema_matches_models.py compares them with the models.
LATER_KEYS = {
    "fk_staff_users_doctor_id",
    # Revision 0011
    "fk_doctors_bio_approved_by", "fk_doctors_profile_submitted_by", "fk_doctors_profile_published_by",
    "fk_doctors_registration_checked_by", "fk_doctor_schedules_branch_id",
    "fk_doctor_schedules_department_id", "fk_doctor_schedules_doctor_branch",
    "fk_doctor_leaves_branch_id", "fk_appointments_branch_id", "fk_handoff_tickets_branch_id",
    "fk_emergency_alerts_branch_id",
    # Revisions 0013 and 0016
    "fk_patients_merged_into_id",
    "fk_handoff_tickets_conversation_id",
    "fk_handoff_tickets_work_queue_id",
    "fk_handoff_tickets_assigned_staff_user_id",
    "fk_handoff_tickets_summary_id",
    "fk_notifications_account_holder_id",
    "fk_notifications_template_id",
    "fk_notifications_staff_user_id",
    "fk_emergency_alerts_account_holder_id",
    "fk_emergency_alerts_conversation_id",
    "fk_emergency_alerts_call_id",
    # Revisions 0017, 0021 and 0023
    "fk_appointments_department_id", "fk_appointments_booked_by_account_holder_id",
    "fk_appointments_fee_schedule_id", "fk_appointments_overbook_approved_by", "fk_clinic_info_branch_id",
    "fk_reminders_notification_id",
}  # fmt: skip


def on_phase1_tables(keys: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {
        name: key for name, key in keys.items() if key["table"] in PHASE1_TABLES and name not in LATER_KEYS
    }


async def test_ac1_every_foreign_key_to_a_tenant_table_includes_tenant_id(
    settings: Settings, migrator_engine: AsyncEngine
) -> None:
    """P2-S04-AC1, the catalog test: a reference to a tenant table carries tenant_id on both sides, paired,
    so no row can point at another tenant's row."""
    schema = settings.db_test_schema
    tenant = await tenant_tables(migrator_engine, schema)
    keys = await foreign_keys(migrator_engine, schema)
    to_tenant_tables = {name: key for name, key in keys.items() if key["parent"] in tenant}
    assert to_tenant_tables, "the schema has foreign keys to tenant tables"
    unpaired = {
        name: (key["columns"], key["parent_columns"])
        for name, key in to_tenant_tables.items()
        if "tenant_id" not in key["parent_columns"]
        or key["columns"][key["parent_columns"].index("tenant_id")] != "tenant_id"
    }
    assert unpaired == {}


async def test_the_phase1_foreign_keys_are_composite_with_their_names_and_on_delete(
    settings: Settings, migrator_engine: AsyncEngine
) -> None:
    """Data LLD 4.3: the 18 keys keep their names (section 1.1: named after the non-tenant column) and their
    ON DELETE; the root tables reference organisations; all validated, no stand-in left."""
    schema = settings.db_test_schema
    keys = await foreign_keys(migrator_engine, schema)
    assert on_phase1_tables(keys) == tenant_shape()
    assert await schema_health(migrator_engine, schema) == HEALTHY
    assert await organisations_forced(migrator_engine, schema)


async def add_tenant_b_doctor(conn: AsyncConnection) -> uuid.UUID:
    doctor = uuid.uuid7()
    await conn.execute(
        text(
            "insert into doctors (tenant_id, id, name, specialty) "
            "values (:t, :d, 'Dr. Sunrise', 'Cardiology')"
        ),
        {"t": TENANT_B_ID, "d": doctor},
    )
    return doctor


async def test_a_row_cannot_reference_another_tenants_row(
    settings: Settings, session_factory: Factory, migrator_engine: AsyncEngine
) -> None:
    schema = settings.db_test_schema
    async with session_factory() as session:
        patient = await make_patient(session)
        await session.commit()
    branch = uuid.uuid7()
    async with schema_tx(migrator_engine, schema, TENANT_B_ID) as conn:
        await add_tenant_b_organisation(conn)
        await add_main_branch(conn, schema, branch)
        doctor = await add_tenant_b_doctor(conn)
    start = future_slot(10, 0)
    with pytest.raises(IntegrityError) as caught:
        async with schema_tx(migrator_engine, schema, TENANT_B_ID) as conn:
            # Tenant B's appointment for tenant 1's patient.
            await conn.execute(
                text(
                    "insert into appointments (tenant_id, patient_id, doctor_id, branch_id, start_time, "
                    "end_time, source) values (:t, :p, :d, :b, :s, :e, 'bot')"
                ),
                {
                    "t": TENANT_B_ID,
                    "b": branch,
                    "p": patient.id,
                    "d": doctor,
                    "s": start,
                    "e": start + timedelta(minutes=15),
                },
            )
    assert constraint_name(caught.value) == "fk_appointments_patient_id"


async def test_a_tenant_without_an_organisation_cannot_hold_rows(
    settings: Settings, clean_db: None, migrator_engine: AsyncEngine
) -> None:
    schema = settings.db_test_schema
    with pytest.raises(IntegrityError) as caught:
        async with schema_tx(migrator_engine, schema, TENANT_C_ID) as conn:
            await conn.execute(
                text("insert into doctors (tenant_id, name, specialty) values (:t, 'Dr. Nobody', 'General')"),
                {"t": TENANT_C_ID},
            )
    assert constraint_name(caught.value) == "fk_doctors_tenant_id"


async def test_on_delete_behaviour_is_unchanged(
    settings: Settings, session_factory: Factory, migrator_engine: AsyncEngine
) -> None:
    """staff_sessions still cascades with its user; a doctor with a schedule still cannot be deleted."""
    schema = settings.db_test_schema
    async with session_factory() as session:
        doctor = await make_doctor(session)
        await add_schedule(session, doctor, 1, time(9), time(11))
        await session.commit()
    async with schema_tx(migrator_engine, schema, TENANT_1_ID) as conn:
        user_id = await conn.scalar(
            text(
                "insert into staff_users (username, display_name, password_hash, role) "
                "values ('riya', 'Riya', 'x', 'receptionist') returning id"
            )
        )
        await conn.execute(
            text(
                "insert into staff_sessions (staff_user_id, token_hash, expires_at) "
                "values (:u, '\\x01'::bytea, now() + interval '1 hour')"
            ),
            {"u": user_id},
        )
    async with schema_tx(migrator_engine, schema, TENANT_1_ID) as conn:
        await conn.execute(text("delete from staff_users where id = :u"), {"u": user_id})
        assert await conn.scalar(text("select count(*) from staff_sessions")) == 0
    with pytest.raises(IntegrityError) as caught:
        async with schema_tx(migrator_engine, schema, TENANT_1_ID) as conn:
            await conn.execute(text("delete from doctors where id = :d"), {"d": doctor.id})
    assert constraint_name(caught.value) == "fk_doctor_schedules_doctor_id"


async def test_upgrade_refuses_cross_tenant_references_and_tenants_without_an_organisation(
    settings: Settings, session_factory: Factory, migrator_engine: AsyncEngine, test_engine: AsyncEngine
) -> None:
    """Rule M-12 in the forward direction: rows the new keys would reject stop the revision before it adds
    anything, with counts only."""
    schema = settings.db_test_schema
    async with session_factory() as session:
        patient = await make_patient(session)
        await session.commit()
    try:
        run_alembic(settings, "downgrade", "0005")
        await reset_engines(migrator_engine, test_engine)
        start = future_slot(10, 0)
        async with schema_tx(migrator_engine, schema, TENANT_B_ID) as conn:
            await add_tenant_b_organisation(conn)
            doctor = await add_tenant_b_doctor(conn)
            await conn.execute(
                text(
                    "insert into appointments (tenant_id, patient_id, doctor_id, start_time, end_time, "
                    "source) "
                    "values (:t, :p, :d, :s, :e, 'bot')"
                ),
                {
                    "t": TENANT_B_ID,
                    "p": patient.id,
                    "d": doctor,
                    "s": start,
                    "e": start + timedelta(minutes=15),
                },
            )
            await conn.execute(
                text("insert into doctors (tenant_id, name, specialty) values (:t, 'Dr. Nobody', 'General')"),
                {"t": TENANT_C_ID},
            )
        before = await foreign_keys(migrator_engine, schema)
        with pytest.raises(subprocess.CalledProcessError) as caught:
            run_alembic(settings, "upgrade", "0006")
        output = caught.value.stderr + caught.value.stdout
        assert "0006 upgrade refused" in output
        assert "'fk_appointments_patient_id': 1" in output
        assert "'fk_doctors_tenant_id': 1" in output
        assert "Sunrise" not in output
        assert "Nobody" not in output
        await reset_engines(migrator_engine, test_engine)
        assert await foreign_keys(migrator_engine, schema) == before
        assert on_phase1_tables(before) == phase1_shape()
        async with schema_tx(migrator_engine, schema) as conn:
            await conn.execute(text("delete from appointments where tenant_id = :t"), {"t": TENANT_B_ID})
            await conn.execute(text("delete from doctors where tenant_id = :t"), {"t": TENANT_C_ID})
    finally:
        run_alembic(settings, "upgrade", "head")
        await reset_engines(migrator_engine, test_engine)


async def test_downgrade_restores_the_phase1_foreign_keys_without_changing_a_row(
    settings: Settings, session_factory: Factory, migrator_engine: AsyncEngine, test_engine: AsyncEngine
) -> None:
    schema = settings.db_test_schema
    async with session_factory() as session:
        await make_clinic_settings(session)  # 0011 makes the branch from them on the way back up
        doctor, patient = await make_doctor(session), await make_patient(session)
        await make_appointment(session, doctor=doctor, patient=patient, start=future_slot(10, 0))
        await session.commit()
    before = await fingerprints(migrator_engine, schema)
    try:
        run_alembic(settings, "downgrade", "0005")
        await reset_engines(migrator_engine, test_engine)
        assert on_phase1_tables(await foreign_keys(migrator_engine, schema)) == phase1_shape()
        assert await schema_health(migrator_engine, schema) == HEALTHY
        assert await fingerprints(migrator_engine, schema) == before
        assert await directory_policy(migrator_engine, schema) is None
    finally:
        run_alembic(settings, "upgrade", "head")
        await reset_engines(migrator_engine, test_engine)
    assert on_phase1_tables(await foreign_keys(migrator_engine, schema)) == tenant_shape()
    after = await fingerprints(migrator_engine, schema)
    # Revision 0012 logs the consents it copies.
    assert {**after, "audit_log": before["audit_log"]} == before
    assert await organisations_forced(migrator_engine, schema)
    assert await directory_policy(migrator_engine, schema) == ("SELECT", ["clinic_migrator"], "true")


async def test_an_interrupted_upgrade_resumes(
    settings: Settings, session_factory: Factory, migrator_engine: AsyncEngine, test_engine: AsyncEngine
) -> None:
    """Rules M-2 and M-5: a run that stopped after adding a key NOT VALID leaves it in place; the re-run
    validates it, swaps it in and leaves no stand-in."""
    schema = settings.db_test_schema
    async with session_factory() as session:
        await make_clinic_settings(session)  # 0011 makes the branch from them on the way back up
        doctor, patient = await make_doctor(session), await make_patient(session)
        await make_appointment(session, doctor=doctor, patient=patient, start=future_slot(10, 0))
        await session.commit()
    try:
        run_alembic(settings, "downgrade", "0005")
        await reset_engines(migrator_engine, test_engine)
        async with schema_tx(migrator_engine, schema) as conn:
            await conn.execute(
                text(
                    "alter table appointments add constraint fk_appointments_patient_id_t "
                    "foreign key (tenant_id, patient_id) references patients (tenant_id, id) "
                    "on delete restrict not valid"
                )
            )
        run_alembic(settings, "upgrade", "0006")
        await reset_engines(migrator_engine, test_engine)
        assert on_phase1_tables(await foreign_keys(migrator_engine, schema)) == tenant_shape()
        assert await schema_health(migrator_engine, schema) == HEALTHY
        assert await organisations_forced(migrator_engine, schema)
    finally:
        run_alembic(settings, "upgrade", "head")
        await reset_engines(migrator_engine, test_engine)


async def test_root_keys_validate_while_a_session_reads_organisations(
    settings: Settings, session_factory: Factory, migrator_engine: AsyncEngine, test_engine: AsyncEngine
) -> None:
    """Security review M-1: each root VALIDATE takes SHARE UPDATE EXCLUSIVE on its table and ROW SHARE on
    organisations, and reads organisations through tenant_directory, so FORCE stays on and a transaction that
    holds organisations open does not hold the upgrade up. Lifting FORCE took ACCESS EXCLUSIVE, which waited
    for that reader until lock_timeout. The run resumes after its first statement (CREATE POLICY, which takes
    its own instant of ACCESS EXCLUSIVE), as a re-run after an interruption would."""
    schema = settings.db_test_schema
    async with session_factory() as session:
        await make_clinic_settings(session)  # 0011 makes the branch from them on the way back up
        doctor, patient = await make_doctor(session), await make_patient(session)
        await make_appointment(session, doctor=doctor, patient=patient, start=future_slot(10, 0))
        await session.commit()
    try:
        run_alembic(settings, "downgrade", "0005")
        await reset_engines(migrator_engine, test_engine)
        async with schema_tx(migrator_engine, schema) as conn:
            await conn.execute(text(DIRECTORY_POLICY))
        async with schema_tx(migrator_engine, schema, TENANT_1_ID) as reader:
            assert await reader.scalar(text("select count(*) from organisations")) == 1
            run_alembic(settings, "upgrade", "0006")
            # The reader's lock was held throughout: its transaction is still open and usable.
            assert await reader.scalar(text("select count(*) from organisations")) == 1
        await reset_engines(migrator_engine, test_engine)
        assert on_phase1_tables(await foreign_keys(migrator_engine, schema)) == tenant_shape()
        assert await organisations_forced(migrator_engine, schema)
        assert await schema_health(migrator_engine, schema) == HEALTHY
    finally:
        run_alembic(settings, "upgrade", "head")
        await reset_engines(migrator_engine, test_engine)
