"""Tenant revision 0011 on Postgres: the org tables keep tenants apart, tenant 1's main branch takes over
every Phase 1 row without changing one, and the rules that span tables hold (E01-S01-AC1, E01-S03-T01,
P2-S06-T01; data LLD 3.4, 4.1 rules M-2, M-12)."""

import subprocess
import uuid
from datetime import date

import pytest
from rollback_proof import schema_objects
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, AsyncSession, async_sessionmaker

from clinic.config import Settings
from clinic.db.models import DoctorLeave, EmergencyAlert, HandoffTicket
from clinic.shared.tenancy import TENANT_1_ID, TENANT_1_MAIN_BRANCH_ID
from seed import run_seed

from .conftest import run_alembic
from .factories import make_doctor, make_patient
from .isolation import ISOLATED, isolation_of
from .test_identity_tables import add_tenant_b, phase1_rows
from .test_tenant_foundation import TENANT_B_ID, reset_engines, schema_tx

Factory = async_sessionmaker[AsyncSession]
IDS = ("branch", "department", "emergency", "doctor", "unlinked")

# One row per table, parents first; every `:name` in IDS is an id of the tenant in context.
ROWS = {
    "doctors": "insert into doctors (id, name, specialty, slug) values "
    "(:doctor, 'Dr. One', 'Cardiology', 'dr-one'), (:unlinked, 'Dr. Two', 'General', 'dr-two')",
    "branches": "insert into branches (id, code, name, kind, address, city, state_code, pincode, "
    "phone) values (:branch, 'north', 'North', 'hospital', '1 North Road', 'Bengaluru', 'KA', "
    "'560001', '+12025550100')",
    "departments": "insert into departments (id, code, name, is_emergency) values "
    "(:department, 'cardiology', 'Cardiology', false), (:emergency, 'emergency', 'Emergency', true)",
    "branch_departments": "insert into branch_departments (branch_id, department_id, pay_to_confirm) values "
    "(:branch, :department, true), (:branch, :emergency, false)",
    "doctor_branches": "insert into doctor_branches (doctor_id, branch_id) values (:doctor, :branch)",
    "doctor_departments": "insert into doctor_departments (doctor_id, department_id, is_primary) values "
    "(:doctor, :department, true)",
    "holidays": "insert into holidays (holiday_date, name) values ('2030-01-26', 'Republic Day')",
    "fee_schedules": "insert into fee_schedules (branch_id, visit_type, fee_paise, effective_from) values "
    "(:branch, 'new', 50000, '2030-01-01')",
    "branch_settings": "insert into branch_settings (branch_id, overrides_doc) values "
    '(:branch, \'{"schema_version": 1, "cutoff_minutes": 60}\')',
    "feature_switches": "insert into feature_switches (feature_code, enabled) values ('F10.regional', true)",
    "tenant_branding": "insert into tenant_branding (status) values ('draft')",
    "translation_strings": "insert into translation_strings (kind, message_key, locale, text_value) values "
    "('ui_override', 'home.title', 'hi', 'Namaste')",
    "onboarding_checklists": "insert into onboarding_checklists (branch_id, item_code) values "
    "(:branch, 'hfr_registered')",
    "onboarding_imports": "insert into onboarding_imports (kind, source) values ('doctors', 'csv')",
    "tenant_identifier_patterns": "insert into tenant_identifier_patterns (name, entity_label, regex) values "
    "('UHID', 'UHID', 'SH[0-9]{8}')",
    "eval_cases": "insert into eval_cases (suite, source_kind, input_redacted_ct, expected_ct, "
    "enc_key_version) values ('hindi', 'manual', 'x', 'y', 1)",
    "doctor_schedules": "insert into doctor_schedules (doctor_id, branch_id, weekday, start_time, end_time) "
    "values (:doctor, :branch, 0, '09:00', '13:00')",
    "doctor_leaves": "insert into doctor_leaves (doctor_id, leave_date) values (:doctor, '2030-02-01')",
    "clinic_settings": "insert into clinic_settings (clinic_name, phone, address, staff_hours_text, "
    "timezone, emergency_number) values ('Clinic', '+12025550100', '1 Road', '9 to 5', "
    "'Asia/Kolkata', '112')",
}

# (what would go wrong, statement, the rule that refuses it)
REFUSED = (
    (
        "an emergency department asks for payment",
        "update branch_departments set pay_to_confirm = true where department_id = :emergency",
        "branch_departments_emergency_guard",
    ),
    (
        "a department that asks for payment becomes an emergency department",
        "update departments set is_emergency = true where id = :department",
        "departments_emergency_guard",
    ),
    (
        "two prices on one day",
        "insert into fee_schedules (branch_id, visit_type, fee_paise, effective_from, effective_to) values "
        "(:branch, 'new', 60000, '2030-06-01', '2030-07-01')",
        "ex_fee_schedules_no_overlap",
    ),
    (
        "two roster blocks at one time",
        "insert into doctor_schedules (doctor_id, weekday, start_time, end_time) values "
        "(:doctor, 0, '12:45', '14:00')",
        "ex_doctor_schedules_no_overlap",
    ),
    (
        "a roster at a branch the doctor does not work at",
        "insert into doctor_schedules (doctor_id, branch_id, weekday, start_time, end_time) values "
        "(:unlinked, :branch, 0, '09:00', '13:00')",
        "fk_doctor_schedules_doctor_branch",
    ),
    (
        "a new branch without a city",
        "insert into branches (code, name, kind, address, phone) values "
        "('south', 'South', 'clinic', '2 South Road', '+12025550101')",
        "ck_branches_location",
    ),
    (
        "the same holiday twice for every branch",
        "insert into holidays (holiday_date, name) values ('2030-01-26', 'Again')",
        "uq_holidays_day",
    ),
    (
        "a branch cutoff over a day",
        "update branch_settings set overrides_doc = '{\"cutoff_minutes\": 1441}'",
        "ck_branch_settings_cutoff",
    ),
    (
        "a booking window that is text",
        'update branch_settings set overrides_doc = \'{"booking_window_days": "30"}\'',
        "ck_branch_settings_window",
    ),
    (
        "a second whole-day leave",
        "insert into doctor_leaves (doctor_id, leave_date) values (:doctor, '2030-02-01')",
        "ux_doctor_leaves_branch_day",
    ),
    (
        "half of a part-day leave",
        "insert into doctor_leaves (doctor_id, leave_date, from_time) "
        "values (:doctor, '2030-02-02', '09:00')",
        "ck_doctor_leaves_part_day",
    ),
    (
        "a second settings row",
        "insert into clinic_settings (id, clinic_name, phone, address, staff_hours_text, timezone, "
        "emergency_number) values (2, 'Clinic', '+12025550100', '1 Road', '9 to 5', 'Asia/Kolkata', '112')",
        "pk_clinic_settings",
    ),
    (
        "a profile published by the person who submitted it",
        "update doctors set profile_status = 'published', profile_published_at = now() where id = :doctor",
        "ck_doctors_profile_published",
    ),
)
ALLOWED = (
    # Phase 1 sends no branch until 0017.
    "insert into doctor_schedules (doctor_id, weekday, start_time, end_time) values "
    "(:doctor, 0, '13:00', '17:00')",
    # A price for the doctor alone does not overlap the branch's; a part-day leave joins a whole day.
    "insert into fee_schedules (doctor_id, visit_type, fee_paise, effective_from) values "
    "(:doctor, 'new', 70000, '2030-01-01')",
    "insert into doctor_leaves (doctor_id, leave_date, from_time, to_time) values "
    "(:doctor, '2030-02-01', '09:00', '10:00')",
)


async def write_rows(conn: AsyncConnection) -> dict[str, uuid.UUID]:
    ids = {name: uuid.uuid7() for name in IDS}
    for statement in ROWS.values():
        await run(conn, statement, ids)
    return ids


async def run(conn: AsyncConnection, statement: str, ids: dict[str, uuid.UUID]) -> None:
    clause = text(statement)
    await conn.execute(clause, {name: ids[name] for name in clause.compile().params})


async def test_the_org_tables_keep_tenants_apart(
    settings: Settings, clean_db: None, migrator_engine: AsyncEngine, test_engine: AsyncEngine
) -> None:
    """The same branch code, doctor slug and settings row id in two tenants, and no way from one to the
    other."""
    schema = settings.db_test_schema
    await add_tenant_b(migrator_engine, schema)
    ids: dict[uuid.UUID, dict[str, uuid.UUID]] = {}
    for tenant_id in (TENANT_1_ID, TENANT_B_ID):
        async with schema_tx(test_engine, schema, tenant_id) as conn:
            ids[tenant_id] = await write_rows(conn)

    report = await isolation_of(test_engine, schema, ROWS, me=TENANT_B_ID, other=TENANT_1_ID)
    assert report == dict.fromkeys(ROWS, ISOLATED)

    with pytest.raises(IntegrityError) as caught:
        async with schema_tx(test_engine, schema, TENANT_B_ID) as conn:
            await conn.execute(
                text("insert into doctor_branches (doctor_id, branch_id) values (:doctor, :branch)"),
                {"doctor": ids[TENANT_B_ID]["unlinked"], "branch": ids[TENANT_1_ID]["branch"]},
            )
    assert getattr(caught.value.orig, "sqlstate", None) == "23503"


async def test_rules_the_database_keeps(settings: Settings, clean_db: None, test_engine: AsyncEngine) -> None:
    refused = {}
    async with schema_tx(test_engine, settings.db_test_schema, TENANT_1_ID) as conn:
        ids = await write_rows(conn)
        for wrong, statement, rule in REFUSED:
            refused[wrong] = "allowed"
            try:
                async with conn.begin_nested():
                    await run(conn, statement, ids)
            except DBAPIError as exc:
                cause = getattr(exc.orig, "__cause__", None)
                refused[wrong] = str(getattr(cause, "constraint_name", None))
            assert refused[wrong] == rule, wrong
        for statement in ALLOWED:
            await run(conn, statement, ids)


BRANCH_OF_ROWS = text(
    "select 'appointments', count(*), count(*) filter (where branch_id = :main) from appointments "
    "union all select 'doctor_schedules', count(*), count(*) filter (where branch_id = :main) "
    "from doctor_schedules "
    "union all select 'handoff_tickets', count(*), count(*) filter (where branch_id = :main) "
    "from handoff_tickets "
    "union all select 'emergency_alerts', count(*), count(*) filter (where branch_id = :main) "
    "from emergency_alerts "
    "union all select 'doctors', (select count(*) from doctors), count(*) from doctor_branches "
    "where branch_id = :main and status = 'active'"
)


async def test_round_trip_gives_every_phase1_row_the_main_branch_and_changes_none(
    settings: Settings, session_factory: Factory, migrator_engine: AsyncEngine, test_engine: AsyncEngine
) -> None:
    schema = settings.db_test_schema

    async def alembic(*arguments: str) -> str:
        try:
            return run_alembic(settings, *arguments).stdout
        finally:
            await reset_engines(migrator_engine, test_engine)

    async def refused(*arguments: str) -> str:
        with pytest.raises(subprocess.CalledProcessError) as caught:
            await alembic(*arguments)
        return str(caught.value.stderr + caught.value.stdout)

    async def execute(statement: str) -> None:
        async with schema_tx(migrator_engine, schema, TENANT_1_ID) as conn:
            await conn.execute(text(statement))

    await run_seed(session_factory, clinic_timezone=settings.clinic_timezone, today=date(2030, 1, 9))
    async with session_factory() as session:
        doctor, patient = await make_doctor(session, name="Dr. On Leave"), await make_patient(session)
        session.add_all(
            [
                DoctorLeave(doctor_id=doctor.id, leave_date=date(2030, 1, 14), reason="Conference"),
                HandoffTicket(patient_id=patient.id, reason="patient_requested"),
                EmergencyAlert(patient_id=patient.id),
            ]
        )
        await session.commit()
    before = await phase1_rows(migrator_engine, schema)
    try:
        await alembic("downgrade", "0011")
        at_0011 = await schema_objects(settings, schema)
        await alembic("downgrade", "0010")
        at_0010 = await schema_objects(settings, schema)
        assert await phase1_rows(migrator_engine, schema) == before

        # A roster Phase 1 allowed and 0011 does not: refused before anything changes.
        await execute(
            "insert into doctor_schedules (id, doctor_id, weekday, start_time, end_time) "
            "select '00000000-0000-7000-8000-0000000000ff', doctor_id, weekday, start_time, end_time "
            "from doctor_schedules limit 1"
        )
        assert "0011 upgrade refused: 1 pair(s) of roster blocks" in await refused("upgrade", "0011")
        assert await schema_objects(settings, schema) == at_0010
        await execute("delete from doctor_schedules where id = '00000000-0000-7000-8000-0000000000ff'")

        # A name in the way stops the run near its end; the same command then finishes it.
        await execute("create sequence pk_clinic_settings_next")
        await refused("upgrade", "0011")
        await execute("drop sequence pk_clinic_settings_next")
        await alembic("upgrade", "0011")
        assert await schema_objects(settings, schema) == at_0011
        assert await phase1_rows(migrator_engine, schema) == before
        async with schema_tx(migrator_engine, schema, TENANT_1_ID) as conn:
            rows = (await conn.execute(BRANCH_OF_ROWS, {"main": TENANT_1_MAIN_BRANCH_ID})).all()
            branch = (
                await conn.execute(
                    text(
                        "select b.code, b.status, b.kind, b.city, b.went_live_at, "
                        "(b.name, b.address, b.phone) = (s.clinic_name, s.address, s.phone) as from_settings "
                        "from branches b join clinic_settings s using (tenant_id)"
                    )
                )
            ).one()
        assert {table: total for table, total, _ in rows if not total} == {}
        assert {table: (total, at_main) for table, total, at_main in rows if total != at_main} == {}
        assert tuple(branch) == ("main", "active", "clinic", None, None, True)

        await execute("insert into departments (code, name) values ('cardiology', 'Cardiology Wing')")
        output = await refused("downgrade", "0010")
        assert "0011 downgrade refused" in output
        assert "{'departments': 1}" in output
        assert "Cardiology Wing" not in output
        await alembic("-x", "allow_data_loss=0011", "downgrade", "0010")
        assert await schema_objects(settings, schema) == at_0010
        assert await phase1_rows(migrator_engine, schema) == before
    finally:
        await alembic("upgrade", "head")
