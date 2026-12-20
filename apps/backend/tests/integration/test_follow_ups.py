"""Tenant revision 0027: the index of a branch's active appointments (E01-S02-T01) and a second person to
approve an answer (E10-S12-T01); tenant revision 0031: the index of claimed timers. All names and numbers are
synthetic."""

import re
import subprocess
import uuid

import pytest
from rollback_proof import schema_objects
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from clinic.config import Settings
from clinic.shared.tenancy import TENANT_1_ID

from .conftest import run_alembic
from .test_operations_tables import PARENTS as OPERATIONS_PARENTS
from .test_operations_tables import codes, with_id
from .test_tenant_foundation import reset_engines, schema_tx
from .test_tenant_policies import every, run_each

BRANCH_INDEX = "ix_appointments_tenant_id_branch_id_start_time"
CLAIMED_INDEX = "ix_scheduled_jobs_claimed"
ACTIVE = "('pending_payment', 'pending_his', 'booked', 'booked_pay_at_counter')"
PARENTS = {table: OPERATIONS_PARENTS[table] for table in ("staff_users", "doctors", "patients")} | {
    "second staff user": (
        "insert into staff_users (email, display_name) values ('second@hospital.example', 'Second')"
    )
}
# A chain of 20 branches with 100 visits each, one in ten of them still holding its slot.
BRANCHES = (
    "insert into branches (code, name, kind, address, city, state_code, pincode, phone) "
    "select 'b' || i, 'Branch ' || i, 'hospital', i || ' Ring Road', 'Pune', 'MH', '411001', '+12025550100' "
    "from generate_series(1, 20) as i"
)
VISITS = (
    "insert into appointments (patient_id, doctor_id, branch_id, start_time, end_time, source, status) "
    "select :x, :x, b.id, s.start, s.start + interval '15 minutes', 'bot', "
    "case when n % 10 = 0 then 'booked' else 'completed' end "
    "from generate_series(0, 1999) as n "
    "cross join lateral (select timestamptz '2031-01-06 03:30+00' + n * interval '15 minutes' as start) as s "
    "join (select id, row_number() over (order by code) - 1 as place from branches) as b on b.place = n % 20"
)
ANSWER = (
    "insert into translation_strings (kind, message_key, locale, text_value, status, approved_by, "
    "approved_at, created_by) "
    "values ('answer', '{}', 'en', 'Parking is in the basement.', 'approved', {}, now(), :x)"
)


def unordered_acls(objects: frozenset[str]) -> frozenset[str]:
    """The same objects with each access list's entries sorted. Revoked and granted again on the way down
    and up (0028's grants on current_tenant_id()), an access list keeps its entries but may list them in
    another order, which PostgreSQL gives no meaning."""
    return frozenset(
        re.sub(r"acl=\{([^}]*)\}", lambda m: "acl={" + ",".join(sorted(m.group(1).split(","))) + "}", line)
        for line in objects
    )


async def test_the_deactivation_count_reads_the_index_of_active_appointments(
    settings: Settings, clean_db: None, migrator_engine: AsyncEngine, test_engine: AsyncEngine
) -> None:
    """E01-S02-AC4: before a branch is deactivated its future bookings are counted. EXPLAIN of that count, as
    the app role, on a tenant with 20 branches."""
    schema, x = settings.db_test_schema, uuid.uuid7()
    async with schema_tx(test_engine, schema, TENANT_1_ID) as conn:
        assert await run_each(conn, with_id({**PARENTS, "branches": BRANCHES}, x)) == {
            **every(PARENTS, 1),
            "branches": 20,
        }
        assert await run_each(conn, with_id({"visits": VISITS}, x)) == {"visits": 2000}
    async with schema_tx(migrator_engine, schema) as conn:
        await conn.execute(text("analyze appointments"))
    async with schema_tx(test_engine, schema, TENANT_1_ID) as conn:
        branch = await conn.scalar(text("select id from branches where code = 'b7'"))
        plan = (
            await conn.execute(
                text(
                    "explain select count(*) from appointments "  # noqa: S608  # constant
                    f"where branch_id = :branch and start_time >= '2031-01-08' and status in {ACTIVE}"
                ),
                {"branch": branch},
            )
        ).scalars()
        assert BRANCH_INDEX in "\n".join(plan)


async def test_an_answer_is_approved_by_someone_other_than_its_author(
    settings: Settings, clean_db: None, test_engine: AsyncEngine
) -> None:
    """ck_translation_strings_answer_approver (E10-S12-T01); other kinds keep the one-person approval."""
    x = uuid.uuid7()
    other = "(select id from staff_users where email = 'second@hospital.example')"
    answers = {
        "by its author": ANSWER.format("parking", ":x"),
        "by a second person": ANSWER.format("parking", other),
        "an interface text by its author": ANSWER.replace("'answer'", "'ui_override'").format(
            "home.title", ":x"
        ),
    }
    async with schema_tx(test_engine, settings.db_test_schema, TENANT_1_ID) as conn:
        assert await run_each(conn, with_id(PARENTS, x)) == every(PARENTS, 1)
        assert codes(await run_each(conn, with_id(answers, x))) == {
            "by its author": "23514",
            "by a second person": 1,
            "an interface text by its author": 1,
        }


async def test_round_trip_and_a_self_approved_answer_stops_the_upgrade_until_it_is_corrected(
    settings: Settings, clean_db: None, migrator_engine: AsyncEngine, test_engine: AsyncEngine
) -> None:
    """Rules M-4 and M-5: built and validated step by step; a rerun after the correction finishes the run."""
    schema, x = settings.db_test_schema, uuid.uuid7()
    at_head = await schema_objects(settings, schema)
    try:
        run_alembic(settings, "downgrade", "0031")
        at_0031 = await schema_objects(settings, schema)
        swapped = at_head ^ at_0031
        assert swapped, "0032 changes the leave key"
        assert all("ux_doctor_leaves_" in line for line in swapped), "0032 swaps the leave key only"
        run_alembic(settings, "downgrade", "0030")
        at_0030 = await schema_objects(settings, schema)
        assert at_0030 < at_0031
        assert all(CLAIMED_INDEX in line for line in at_0031 - at_0030), "0031 adds its index only"
        run_alembic(settings, "downgrade", "0027")
        at_0027 = await schema_objects(settings, schema)
        run_alembic(settings, "downgrade", "0026")
        await reset_engines(migrator_engine, test_engine)
        at_0026 = await schema_objects(settings, schema)
        # Only the index and the check are gone, and nothing else changed.
        assert at_0026 < at_0027
        assert all(BRANCH_INDEX in line or "answer_approver" in line for line in at_0027 - at_0026)
        async with schema_tx(test_engine, schema, TENANT_1_ID) as conn:
            assert await run_each(conn, with_id(PARENTS, x)) == every(PARENTS, 1)
            assert await run_each(conn, with_id({"self": ANSWER.format("parking", ":x")}, x)) == {"self": 1}
        with pytest.raises(subprocess.CalledProcessError) as caught:
            run_alembic(settings, "upgrade", "head")
        assert (
            "0027 upgrade stopped at 'validated ck_translation_strings_answer_approver' (SQLSTATE 23514)"
            in (caught.value.stderr)
        )
        assert "hospital.example" not in caught.value.stderr + caught.value.stdout
        async with schema_tx(test_engine, schema, TENANT_1_ID) as conn:
            await conn.execute(
                text(
                    "update translation_strings "
                    "set approved_by = (select id from staff_users where email = :e)"
                ),
                {"e": "second@hospital.example"},
            )
        run_alembic(settings, "upgrade", "head")
        await reset_engines(migrator_engine, test_engine)
        assert unordered_acls(await schema_objects(settings, schema)) == unordered_acls(at_head)
    finally:
        run_alembic(settings, "upgrade", "head")
        await reset_engines(migrator_engine, test_engine)
