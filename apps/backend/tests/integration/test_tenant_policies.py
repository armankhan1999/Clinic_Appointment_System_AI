"""Tenant revisions 0007 to 0009 on Postgres: tenant_isolation decides on every tenant table, for the app role
(0008) and the owner (0009) too, and each runtime role holds exactly its listed rights (P2-S04-AC1, AC2, AC6;
P2-S04-T04, T05; data LLD 2.3-2.5, 4.5).

Needs infrastructure/db/bootstrap_phase2.sql and DB_TEST_MAINTENANCE_PASSWORD.
"""

import json
import subprocess
import uuid
from collections.abc import AsyncIterator, Iterable, Mapping

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from clinic.config import DbTarget, SchemaSet, Settings
from clinic.db.models import Base
from clinic.db.profiles import AppendOnlyRow
from clinic.db.session import make_engine
from clinic.shared.tenancy import TENANT_1_ID

from .conftest import run_alembic
from .test_schema_matches_models import CONTEXT_TABLES, PARTITIONS
from .test_tenant_foundation import KERNEL_ROWS, TENANT_B_ID, reset_engines, schema_tx

PHASE1_TABLES = (
    "staff_users", "staff_sessions", "clinic_settings", "doctors", "doctor_schedules", "doctor_leaves",
    "patients", "appointments", "reminders", "notifications", "handoff_tickets", "emergency_alerts",
    "clinic_info", "audit_log", "login_failures",
)  # fmt: skip
ROOT_TABLES = ("organisations", "tenant_counters")
KERNEL_TABLES = tuple(KERNEL_ROWS)
APPEND_ONLY = "audit_log"
AUDIT_WRITABLE = sorted({column.name for column in Base.metadata.tables[APPEND_ONLY].columns} - {"id", "ts"})
TENANT_TABLES = (*ROOT_TABLES, *PHASE1_TABLES, *KERNEL_TABLES)
# The tables of the contexts, from revision 0010 on.
NEW_TABLES = tuple(table.name for table in CONTEXT_TABLES)
NEW_APPEND_ONLY = {
    mapper.class_.__tablename__ for mapper in Base.registry.mappers if AppendOnlyRow in mapper.class_.__mro__
}
DML = ("SELECT", "INSERT", "UPDATE", "DELETE")

NO_CONTEXT = "42501 tenant context is not set"
NOT_GRANTED = "42501 permission denied for table {}"
OTHER_TENANT = '42501 new row violates row-level security policy for table "{}"'

# One row per Phase 1 table, parents first, written with Phase 1's columns only. $1 holds the tenant's ids;
# login_failures is keyed by its hash for the whole cluster, so that differs by tenant too.
PHASE1_ROWS = {
    "staff_users": "insert into staff_users (id, username, display_name, password_hash, role) values "
    "(($1->>'staff')::uuid, 'seed_desk', 'Seed Desk', 'placeholder-hash', 'receptionist')",
    "staff_sessions": "insert into staff_sessions (staff_user_id, token_hash, expires_at) values "
    "(($1->>'staff')::uuid, sha256(($1->>'staff')::bytea), now() + interval '1 hour')",
    "clinic_settings": "insert into clinic_settings (id, clinic_name, phone, address, staff_hours_text, "
    "timezone, emergency_number) values (1, 'Demo Family Clinic', '+12025550100', '12 Example Road', "
    "'Daily', 'Asia/Kolkata', '112')",
    "doctors": "insert into doctors (id, name, specialty) values "
    "(($1->>'doctor')::uuid, 'Dr. Seed One', 'General Physician')",
    "doctor_schedules": "insert into doctor_schedules (doctor_id, weekday, start_time, end_time) values "
    "(($1->>'doctor')::uuid, 1, '09:00', '13:00')",
    "doctor_leaves": "insert into doctor_leaves (doctor_id, leave_date, reason) values "
    "(($1->>'doctor')::uuid, '2031-03-10', 'Conference')",
    "patients": "insert into patients (id, phone, full_name, consent_at, consent_source, registered_via) "
    "values (($1->>'patient')::uuid, '+12025550101', 'Seed Patient', now(), 'telegram', 'bot')",
    "appointments": "insert into appointments (id, ref, patient_id, doctor_id, start_time, end_time, source) "
    "values (($1->>'appointment')::uuid, 'APT-000001', ($1->>'patient')::uuid, ($1->>'doctor')::uuid, "
    "'2031-03-03 04:00+00', '2031-03-03 04:15+00', 'bot')",
    "reminders": "insert into reminders (appointment_id, type, status) values "
    "(($1->>'appointment')::uuid, '24h', 'sent')",
    "notifications": "insert into notifications (appointment_id, patient_id, kind, reason) values "
    "(($1->>'appointment')::uuid, ($1->>'patient')::uuid, 'doctor_leave', 'leave')",
    "handoff_tickets": "insert into handoff_tickets (patient_id, reason) values "
    "(($1->>'patient')::uuid, 'patient_requested')",
    "emergency_alerts": "insert into emergency_alerts (patient_id) values (($1->>'patient')::uuid)",
    "clinic_info": "insert into clinic_info (topic, answer) values ('parking', 'Free parking at the back.')",
    "audit_log": "insert into audit_log (actor_type, patient_id, action, args_json, result) values "
    "('agent', ($1->>'patient')::uuid, 'book_appointment', '{}', 'OK')",
    "login_failures": "insert into login_failures (username_hash, failed_attempts) values "
    "(sha256(($1->>'staff')::bytea), 2)",
}
# From revision 0017 on an appointment names its branch; `clean_db` and `add_branch` make one per tenant.
HEAD_ROWS = PHASE1_ROWS | {
    "appointments": "insert into appointments (id, ref, patient_id, doctor_id, start_time, end_time, source, "
    "branch_id) values (($1->>'appointment')::uuid, 'APT-000001', ($1->>'patient')::uuid, "
    "($1->>'doctor')::uuid, '2031-03-03 04:00+00', '2031-03-03 04:15+00', 'bot', "
    "(select id from branches))",
}
BRANCH_ROW = {
    "branches": "insert into branches (code, name, kind, address, city, state_code, pincode, phone) values "
    "('main', 'Main', 'clinic', '12 Example Road', 'Bengaluru', 'KA', '560001', '+12025550100')",
}
ROOT_ROWS = {
    "organisations": "insert into organisations (legal_name, display_name, kind) values "
    "('Sunrise Hospitals', 'Sunrise Hospitals', 'chain')",
    "tenant_counters": "insert into tenant_counters (counter, prefix) values ('appointment', 'APT')",
}


def for_tenant(inserts: Mapping[str, str]) -> dict[str, str]:
    """The same inserts naming tenant_id, taken from the ids."""
    named = {}
    for table, insert in inserts.items():
        columns, values = insert.split(" values (", 1)
        target, rest = columns.split(" (", 1)
        named[table] = f"{target} (tenant_id, {rest} values (($1->>'tenant')::uuid, {values}"
    return named


def reading(tables: Iterable[str]) -> dict[str, str]:
    return {table: f"select from {table}" for table in tables}


def updating(tables: Iterable[str], tenant: str = "tenant_id") -> dict[str, str]:
    return {
        table: f"update {table} set tenant_id = {tenant}"  # noqa: S608  # constants
        for table in tables
    }


def deleting(tables: Iterable[str]) -> dict[str, str]:
    """Children first."""
    return {table: f"delete from {table}" for table in reversed(tuple(tables))}  # noqa: S608  # constants


# Each statement in a subtransaction of its own, so a refusal leaves the next one a clean transaction, and all
# of them in one round trip: the database is remote.
RUN_EACH = """
do $run$
declare
  item record;
  touched bigint;
  outcome jsonb := '{}';
begin
  for item in
    select entry->>0 as name, entry->>1 as statement
      from jsonb_array_elements(current_setting('test.statements')::jsonb) with ordinality as e(entry, place)
     order by place
  loop
    begin
      execute item.statement using current_setting('test.ids')::jsonb;
      get diagnostics touched = row_count;
      outcome := outcome || jsonb_build_object(item.name, touched);
    exception when others then
      outcome := outcome || jsonb_build_object(item.name, sqlstate || ' ' || sqlerrm);
    end;
  end loop;
  perform set_config('test.outcome', outcome::text, true);
end
$run$
"""

type Outcome = dict[str, int | str]


async def run_each(
    conn: AsyncConnection, statements: Mapping[str, str], ids: Mapping[str, str] | None = None
) -> Outcome:
    """Run the statements in order as the connected role: rows touched, or 'SQLSTATE message', by name."""
    await conn.execute(
        text("select set_config('test.statements', :statements, true), set_config('test.ids', :ids, true)"),
        {"statements": json.dumps(list(statements.items())), "ids": json.dumps(dict(ids or {}))},
    )
    await conn.execute(text(RUN_EACH))
    outcome: Outcome = json.loads(await conn.scalar(text("select current_setting('test.outcome')")) or "{}")
    return outcome


def ids_of(tenant: uuid.UUID) -> dict[str, str]:
    names = ("staff", "doctor", "patient", "appointment")
    return {"tenant": str(tenant), **{name: str(uuid.uuid7()) for name in names}}


def every[T](tables: Iterable[str], outcome: T) -> dict[str, T | str]:
    """The same outcome for each table; a message is completed with the table's name."""
    return {table: outcome.format(table) if isinstance(outcome, str) else outcome for table in tables}


@pytest.fixture
def roles(settings: Settings) -> SchemaSet:
    return SchemaSet.named(settings, "test")


@pytest.fixture(scope="module")
async def maintenance_engine(settings: Settings, migrated: None) -> AsyncIterator[AsyncEngine]:
    engine = make_engine(DbTarget.maintenance(settings, settings.db_test_schema), settings)
    yield engine
    await engine.dispose()


async def policies(engine: AsyncEngine, schema: str) -> dict[tuple[str, str], tuple[object, ...]]:
    """(table, policy) -> (permissive, command, roles, USING, WITH CHECK), for every policy in the schema."""
    async with engine.connect() as conn:
        rows = await conn.execute(
            text(
                "select tablename, policyname, permissive, cmd, roles::text[] as roles, qual, with_check "
                "from pg_policies where schemaname = :schema"
            ),
            {"schema": schema},
        )
        return {
            (row.tablename, row.policyname): (
                row.permissive, row.cmd, frozenset(row.roles), row.qual, row.with_check,
            )
            for row in rows
        }  # fmt: skip


async def partitions(engine: AsyncEngine, schema: str) -> tuple[str, ...]:
    async with schema_tx(engine, schema) as conn:
        return tuple((await conn.execute(PARTITIONS)).scalars())


# --- P2-S04-AC1: the policy on every tenant table ---


async def test_ac1_every_tenant_table_has_the_template_policy_and_no_policy_is_unexpected(
    settings: Settings, roles: SchemaSet, migrator_engine: AsyncEngine
) -> None:
    schema = settings.db_test_schema
    tenant = f"(tenant_id = ( SELECT {schema}.current_tenant_id() AS current_tenant_id))"
    template = (
        "PERMISSIVE", "ALL",
        frozenset({
            roles.app_role, roles.gateway_role, roles.maintenance_role, roles.analytics_ro_role,
            "clinic_migrator",
        }),
        tenant, tenant,
    )  # fmt: skip
    owner = frozenset({"clinic_migrator"})
    tables = (*TENANT_TABLES, *NEW_TABLES, *await partitions(migrator_engine, schema))
    expected = {
        **{(table, "tenant_isolation"): template for table in tables},
        ("organisations", "tenant_directory"): ("PERMISSIVE", "SELECT", owner, "true", None),
    }
    found = await policies(migrator_engine, schema)
    # Revision 0005's lookup reads every tenant's outbox rows as the owner; its own test covers the condition.
    lookup = found.pop(("outbox_events", "outbox_due_lookup"))
    assert lookup[:3] == ("PERMISSIVE", "SELECT", owner)
    # Revision 0029's inbox lookups read webhook_inbox as the owner, and only while they run.
    inbox = found.pop(("webhook_inbox", "inbox_lookup"))
    assert inbox == (
        "PERMISSIVE", "SELECT", owner, "(current_setting('app.inbox_lookup'::text, true) = 'on'::text)", None
    )  # fmt: skip
    assert found == expected


async def test_ac1_every_tenant_table_is_forced_and_takes_tenant_id_from_the_context(
    settings: Settings, migrator_engine: AsyncEngine
) -> None:
    schema = settings.db_test_schema
    async with migrator_engine.connect() as conn:
        rows = await conn.execute(
            text(
                "select c.relname, c.relrowsecurity, c.relforcerowsecurity, a.attnotnull, "
                "pg_get_expr(d.adbin, d.adrelid) as dflt from pg_class c "
                "join pg_namespace n on n.oid = c.relnamespace "
                "left join pg_attribute a on a.attrelid = c.oid and a.attname = 'tenant_id' "
                "left join pg_attrdef d on d.adrelid = c.oid and d.adnum = a.attnum "
                "where n.nspname = :schema and c.relkind in ('r', 'p') and c.relname <> 'alembic_version'"
            ),
            {"schema": schema},
        )
        found = {row.relname: tuple(row)[1:] for row in rows}
    from_context = (True, True, True, f"{schema}.current_tenant_id()")
    # The organisation's key is the tenant itself, so whoever creates it names it.
    tables = (*TENANT_TABLES, *NEW_TABLES, *await partitions(migrator_engine, schema))
    assert found == {**every(tables, from_context), "organisations": (True, True, True, None)}


# --- P2-S04-AC2: who may do what ---

# Every grant in the schema but the owner's own. `*` marks a grant option, which no role may hold.
GRANTS = text(
    """
    with ns as (select oid, nspacl, nspowner from pg_namespace where nspname = :schema),
    acls as (
      select 'schema' as kind, '' as name, nspowner as owner, nspacl as acl from ns
      union all
      select case c.relkind when 'S' then 'sequence' else 'table' end, c.relname, c.relowner,
             coalesce(c.relacl, acldefault(case c.relkind when 'S' then 's'::"char" else 'r' end, c.relowner))
        from pg_class c join ns on ns.oid = c.relnamespace where c.relkind in ('r', 'p', 'v', 'm', 'f', 'S')
      union all
      select 'column', c.relname || '.' || a.attname, c.relowner, a.attacl
        from pg_attribute a join pg_class c on c.oid = a.attrelid join ns on ns.oid = c.relnamespace
       where a.attacl is not null
      union all
      select 'function', p.proname, p.proowner, coalesce(p.proacl, acldefault('f', p.proowner))
        from pg_proc p join ns on ns.oid = p.pronamespace
      union all
      select 'default ' || d.defaclobjtype::text, '', d.defaclrole, d.defaclacl
        from pg_default_acl d where d.defaclnamespace = (select oid from ns)
         or (d.defaclnamespace = 0 and d.defaclrole = 'clinic_migrator'::regrole)
    )
    select kind, name, case g.grantee when 0 then 'PUBLIC' else pg_get_userbyid(g.grantee) end as grantee,
           array_agg(g.privilege_type || case when g.is_grantable then '*' else '' end) as privileges
      from acls, aclexplode(acl) as g
     where g.grantee <> owner
     group by kind, name, grantee
    """
)

type Grants = dict[tuple[str, str, str], frozenset[str]]

GATEWAY_ACCOUNT_COLUMNS = (
    "id", "provider", "merchant_account_id", "webhook_secret_ct", "connected_at", "created_at"
)  # fmt: skip


def expected_grants(roles: SchemaSet) -> Grants:
    """Data LLD 2.3's privileges for the tenant schema, written out in full."""
    app, gateway, maintenance = roles.app_role, roles.gateway_role, roles.maintenance_role
    grants: dict[tuple[str, str, str], Iterable[str]] = {
        ("schema", "", "clinic_migrator"): ("USAGE", "CREATE"),
        **{
            ("schema", "", role): ("USAGE",)
            for role in (app, gateway, maintenance, roles.agent_state_role)
        },
        **{
            ("table", table, role): DML
            for table in (*PHASE1_TABLES, *KERNEL_TABLES) if table != APPEND_ONLY
            for role in (app, maintenance)
        },
        **{
            ("table", table, role): ("SELECT", "INSERT") if table in NEW_APPEND_ONLY else DML
            for table in NEW_TABLES for role in (app, maintenance)
        },
        # A partition is reached through its table only, so it has no grant of its own.
        **{("table", "inbox_items", role): ("SELECT",) for role in (app, maintenance)},
        ("function", "ensure_partitions", maintenance): ("EXECUTE",),
        ("function", "create_tenant_partitions", maintenance): ("EXECUTE",),
        # The nightly job alone extends the audit chain.
        ("table", "audit_chain", app): ("SELECT",),
        ("table", "audit_chain", maintenance): ("SELECT", "INSERT"),
        # Writers set every audit_log column but id and ts, which only the database stamps (revision 0047).
        **{("table", APPEND_ONLY, role): ("SELECT",) for role in (app, maintenance)},
        **{
            ("column", f"{APPEND_ONLY}.{column}", role): ("INSERT",)
            for column in AUDIT_WRITABLE for role in (app, maintenance)
        },
        **{("table", table, app): ("SELECT", "UPDATE") for table in ROOT_TABLES},
        **{("table", table, maintenance): ("SELECT", "INSERT", "UPDATE") for table in ROOT_TABLES},
        ("table", "webhook_inbox", gateway): ("INSERT",),
        # The payment webhook check reads its account by id and provider (revision 0042, narrowed by 0050).
        **{
            ("column", f"payment_gateway_accounts.{column}", gateway): ("SELECT",)
            for column in GATEWAY_ACCOUNT_COLUMNS
        },
        ("sequence", "appointment_ref_seq", app): ("SELECT", "USAGE"),
        ("sequence", "audit_log_id_seq", app): ("SELECT", "USAGE"),
        **{
            ("function", "current_tenant_id", role): ("EXECUTE",)
            for role in (app, gateway, maintenance, roles.agent_state_role, roles.analytics_ro_role)
        },
        ("function", "outbox_due_tenants", app): ("EXECUTE",),
        # The inbox pump runs as the app role (revision 0029); the checkpoint prune and erasure run as the
        # maintenance role (revision 0037).
        ("function", "inbox_due_tenants", app): ("EXECUTE",),
        ("function", "inbox_purge_tenants", app): ("EXECUTE",),
        ("function", "delete_checkpoint_thread", maintenance): ("EXECUTE",),
        ("function", "prune_checkpoints", maintenance): ("EXECUTE",),
        # The record group of a branch: only the app role reads it (revision 0034, narrowed by 0039).
        ("function", "record_group_for", app): ("EXECUTE",),
        # Phase 1's two functions keep Postgres's default: they read no table.
        ("function", "format_appointment_ref", "PUBLIC"): ("EXECUTE",),
        ("function", "reject_audit_change", "PUBLIC"): ("EXECUTE",),
        ("default r", "", app): DML,
        ("default r", "", maintenance): DML,
        ("default S", "", app): ("SELECT", "USAGE"),
    }  # fmt: skip
    return {key: frozenset(privileges) for key, privileges in grants.items()}


async def grants_in(conn: AsyncConnection, schema: str) -> Grants:
    rows = await conn.execute(GRANTS, {"schema": schema})
    return {(row.kind, row.name, row.grantee): frozenset(row.privileges) for row in rows}


async def test_ac2_every_role_holds_exactly_the_listed_privileges(
    settings: Settings, roles: SchemaSet, migrator_engine: AsyncEngine
) -> None:
    """The whole catalog against one table, so a grant nobody listed fails here, to whichever role it goes.
    The same holds for a table a later revision creates: it reaches the app and maintenance roles only."""
    schema = settings.db_test_schema
    async with schema_tx(migrator_engine, schema) as conn:
        before = await grants_in(conn, schema)
        savepoint = await conn.begin_nested()
        await conn.execute(
            text("create table later_table (id integer, n bigint generated always as identity)")
        )
        added = {key: value for key, value in (await grants_in(conn, schema)).items() if key not in before}
        await savepoint.rollback()
    assert before == expected_grants(roles)
    assert added == {
        ("table", "later_table", roles.app_role): frozenset(DML),
        ("table", "later_table", roles.maintenance_role): frozenset(DML),
        ("sequence", "later_table_n_seq", roles.app_role): frozenset({"SELECT", "USAGE"}),
    }


async def test_ac2_the_migrator_owns_every_tenant_object(
    settings: Settings, migrator_engine: AsyncEngine
) -> None:
    """A runtime role that owned a table would pass its policies until FORCE, and could drop them after it."""
    async with migrator_engine.connect() as conn:
        rows = await conn.execute(
            text(
                "select c.relname as name, pg_get_userbyid(c.relowner) as owner from pg_class c "
                "join pg_namespace n on n.oid = c.relnamespace where n.nspname = :schema union all "
                "select p.proname, pg_get_userbyid(p.proowner) from pg_proc p "
                "join pg_namespace n on n.oid = p.pronamespace where n.nspname = :schema"
            ),
            {"schema": settings.db_test_schema},
        )
        owners = {row.name: row.owner for row in rows}
    assert set(TENANT_TABLES) | {"current_tenant_id"} <= set(owners)
    assert {name: owner for name, owner in owners.items() if owner != "clinic_migrator"} == {}


# --- what the policies do ---


async def add_root_rows(engine: AsyncEngine, schema: str, *tenants: uuid.UUID) -> None:
    """Organisations and counters, as onboarding creates them; `clean_db` made tenant 1's organisation."""
    for tenant in tenants:
        inserts = for_tenant(ROOT_ROWS)
        if tenant == TENANT_1_ID:
            del inserts["organisations"]
        async with schema_tx(engine, schema, tenant) as conn:
            assert await run_each(conn, inserts, ids_of(tenant)) == every(inserts, 1)


async def add_branch(engine: AsyncEngine, schema: str, tenant: uuid.UUID) -> None:
    """`clean_db` made tenant 1's."""
    async with schema_tx(engine, schema, tenant) as conn:
        assert await run_each(conn, BRANCH_ROW) == every(BRANCH_ROW, 1)


async def assert_tenants_are_isolated(
    engine: AsyncEngine, schema: str, rows: Mapping[str, str], *, refused: Mapping[str, tuple[str, ...]]
) -> None:
    """Tenant 1 and tenant B each write, read and change their own rows in every table of `rows`, never the
    other's, and nothing at all without a tenant. `refused`: the commands the role has no grant for, by
    table. Both tenants' rows are committed, so each side is read against the other's real rows."""
    tables = tuple(rows)
    inserts = for_tenant(rows)

    def outcome(names: Iterable[str], command: str, allowed: int | str) -> Outcome:
        withheld = [name for name in names if command in refused.get(name, ())]
        return every(names, allowed) | every(withheld, NOT_GRANTED)

    ids = {TENANT_1_ID: ids_of(TENANT_1_ID), TENANT_B_ID: ids_of(TENANT_B_ID)}
    async with schema_tx(engine, schema, TENANT_1_ID) as conn:
        assert await run_each(conn, inserts, ids[TENANT_1_ID]) == every(tables, 1)
    async with schema_tx(engine, schema, TENANT_B_ID) as conn:
        assert await run_each(conn, reading(tables)) == every(tables, 0)
        assert await run_each(conn, updating(tables)) == outcome(tables, "UPDATE", 0)
        assert await run_each(conn, deleting(tables)) == outcome(tables, "DELETE", 0)
        foreign = await run_each(conn, inserts, ids_of(TENANT_1_ID))  # tenant B writing rows for tenant 1
        assert foreign == every(tables, OTHER_TENANT)
        assert await run_each(conn, inserts, ids[TENANT_B_ID]) == every(tables, 1)
        assert await run_each(conn, reading(tables)) == every(tables, 1)
        moved = await run_each(conn, updating(tables, f"'{TENANT_1_ID}'"))
        assert moved == outcome(tables, "UPDATE", OTHER_TENANT)
    async with schema_tx(engine, schema) as conn:
        assert await run_each(conn, reading(tables)) == every(tables, NO_CONTEXT)
        assert await run_each(conn, updating(tables)) == outcome(tables, "UPDATE", NO_CONTEXT)
        assert await run_each(conn, deleting(tables)) == outcome(tables, "DELETE", NO_CONTEXT)
        assert await run_each(conn, inserts, ids_of(TENANT_1_ID)) == every(tables, NO_CONTEXT)
    async with schema_tx(engine, schema, TENANT_1_ID) as conn:
        # Tenant B changed none of tenant 1's rows; tenant 1 still can, and leaves tenant B's alone.
        assert await run_each(conn, reading(tables)) == every(tables, 1)
        assert await run_each(conn, updating(tables)) == outcome(tables, "UPDATE", 1)
        assert await run_each(conn, deleting(tables)) == outcome(tables, "DELETE", 1)
    async with schema_tx(engine, schema, TENANT_B_ID) as conn:
        assert await run_each(conn, reading(tables)) == every(tables, 1)


async def test_the_app_role_is_held_to_its_tenant(
    settings: Settings, clean_db: None, migrator_engine: AsyncEngine, test_engine: AsyncEngine
) -> None:
    schema = settings.db_test_schema
    await add_root_rows(migrator_engine, schema, TENANT_1_ID, TENANT_B_ID)
    await add_branch(migrator_engine, schema, TENANT_B_ID)
    await assert_tenants_are_isolated(
        test_engine, schema, HEAD_ROWS, refused={APPEND_ONLY: ("UPDATE", "DELETE")}
    )


async def test_the_owner_is_held_to_its_tenant(
    settings: Settings, clean_db: None, migrator_engine: AsyncEngine
) -> None:
    """Revision 0009 on the tables it forces, without audit_log: its trigger refuses the owner's changes."""
    schema = settings.db_test_schema
    await add_root_rows(migrator_engine, schema, TENANT_1_ID, TENANT_B_ID)
    await add_branch(migrator_engine, schema, TENANT_B_ID)
    rows = {table: insert for table, insert in HEAD_ROWS.items() if table != APPEND_ONLY}
    await assert_tenants_are_isolated(migrator_engine, schema, rows, refused={})


async def test_a_row_belongs_to_the_tenant_in_context_and_is_refused_without_one(
    settings: Settings, clean_db: None, migrator_engine: AsyncEngine, test_engine: AsyncEngine
) -> None:
    """The application never names tenant_id, so its default decides whose row it writes."""
    schema = settings.db_test_schema
    await add_root_rows(migrator_engine, schema, TENANT_B_ID)
    await add_branch(migrator_engine, schema, TENANT_B_ID)
    async with schema_tx(test_engine, schema) as conn:
        assert await run_each(conn, HEAD_ROWS, ids_of(TENANT_B_ID)) == every(PHASE1_TABLES, NO_CONTEXT)
    async with schema_tx(test_engine, schema, TENANT_B_ID) as conn:
        assert await run_each(conn, HEAD_ROWS, ids_of(TENANT_B_ID)) == every(PHASE1_TABLES, 1)
        assert await run_each(conn, reading(PHASE1_TABLES)) == every(PHASE1_TABLES, 1)


async def test_the_maintenance_role_is_held_to_its_tenant(
    settings: Settings, clean_db: None, migrator_engine: AsyncEngine, maintenance_engine: AsyncEngine
) -> None:
    """It may create a tenant, so its inserts cover the tenant's root rows too, and still only its own."""
    schema = settings.db_test_schema
    async with schema_tx(migrator_engine, schema, TENANT_1_ID) as conn:
        await conn.execute(text("delete from branches"))
        await conn.execute(text("delete from organisations"))
    await assert_tenants_are_isolated(
        maintenance_engine,
        schema,
        {**ROOT_ROWS, **BRANCH_ROW, **HEAD_ROWS, **KERNEL_ROWS},
        refused={APPEND_ONLY: ("UPDATE", "DELETE"), **dict.fromkeys(ROOT_TABLES, ("DELETE",))},
    )


async def test_the_app_role_changes_its_tenants_root_rows_but_never_creates_or_removes_them(
    settings: Settings, clean_db: None, migrator_engine: AsyncEngine, test_engine: AsyncEngine
) -> None:
    schema = settings.db_test_schema
    await add_root_rows(migrator_engine, schema, TENANT_1_ID)
    async with schema_tx(test_engine, schema, TENANT_1_ID) as conn:
        assert await run_each(conn, reading(ROOT_TABLES)) == every(ROOT_TABLES, 1)
        assert await run_each(conn, updating(ROOT_TABLES)) == every(ROOT_TABLES, 1)
        assert await run_each(conn, deleting(ROOT_TABLES)) == every(ROOT_TABLES, NOT_GRANTED)
        created = await run_each(conn, for_tenant(ROOT_ROWS), ids_of(TENANT_1_ID))
        assert created == every(ROOT_TABLES, NOT_GRANTED)


# --- the migration itself ---


async def version(engine: AsyncEngine, schema: str) -> str:
    async with schema_tx(engine, schema) as conn:
        return str(await conn.scalar(text("select version_num from alembic_version")))


async def test_an_upgrade_that_cannot_get_its_lock_leaves_0006_and_reruns(
    settings: Settings, clean_db: None, migrator_engine: AsyncEngine, test_engine: AsyncEngine
) -> None:
    """Rules M-2 and M-3. The reader holds the last table the revision changes, so every grant and most
    policies have run when the lock times out; none of them may stay."""
    schema = settings.db_test_schema
    at_head = await policies(migrator_engine, schema)
    try:
        run_alembic(settings, "downgrade", "0006")
        await reset_engines(migrator_engine, test_engine)
        at_0006 = await policies(migrator_engine, schema)
        async with schema_tx(migrator_engine, schema) as conn:
            grants_at_0006 = await grants_in(conn, schema)
        async with schema_tx(migrator_engine, schema) as reader:
            await reader.execute(text("lock table dead_letters in access share mode"))
            with pytest.raises(subprocess.CalledProcessError) as caught:
                run_alembic(settings, "upgrade", "0007")
        assert "lock timeout" in caught.value.stderr
        assert await version(migrator_engine, schema) == "0006"
        assert await policies(migrator_engine, schema) == at_0006
        async with schema_tx(migrator_engine, schema) as conn:
            assert await grants_in(conn, schema) == grants_at_0006
    finally:
        run_alembic(settings, "upgrade", "head")
        await reset_engines(migrator_engine, test_engine)
    assert await policies(migrator_engine, schema) == at_head


async def test_ac6_below_0008_the_app_role_works_without_a_tenant_as_phase_1_did(
    settings: Settings, clean_db: None, migrator_engine: AsyncEngine, test_engine: AsyncEngine
) -> None:
    """The way back from release R0.3, and the state of R0.2. The helper raises without a context, so this
    also proves that Postgres never evaluates it beside USING (true): neither for reads, nor for updates and
    deletes, nor in WITH CHECK."""
    schema = settings.db_test_schema
    writable = tuple(table for table in PHASE1_TABLES if table != APPEND_ONLY)
    try:
        run_alembic(settings, "downgrade", "0007")
        await reset_engines(migrator_engine, test_engine)
        async with schema_tx(test_engine, schema) as conn:
            assert await run_each(conn, PHASE1_ROWS, ids_of(TENANT_1_ID)) == every(PHASE1_TABLES, 1)
            assert await run_each(conn, reading(PHASE1_TABLES)) == every(PHASE1_TABLES, 1)
            changed = await run_each(conn, updating(PHASE1_TABLES))
            assert changed == every(writable, 1) | every([APPEND_ONLY], NOT_GRANTED)
            gone = await run_each(conn, deleting(PHASE1_TABLES))
            assert gone == every(writable, 1) | every([APPEND_ONLY], NOT_GRANTED)
    finally:
        run_alembic(settings, "upgrade", "head")
        await reset_engines(migrator_engine, test_engine)


async def test_neither_0009_nor_0008_is_undone_while_a_second_tenant_exists(
    settings: Settings, clean_db: None, migrator_engine: AsyncEngine, test_engine: AsyncEngine
) -> None:
    """Rule M-12: each downgrade would open one tenant's rows to the other, so it changes nothing."""
    schema = settings.db_test_schema

    async def refused(target: str) -> str:
        with pytest.raises(subprocess.CalledProcessError) as caught:
            run_alembic(settings, "downgrade", target)
        assert "Sunrise" not in caught.value.stderr + caught.value.stdout
        return str(caught.value.stderr)

    await add_root_rows(migrator_engine, schema, TENANT_B_ID)
    try:
        assert "0009 downgrade refused: the cluster holds 1 tenant(s)" in await refused("0008")
        assert await version(migrator_engine, schema) == "0009"
        async with schema_tx(migrator_engine, schema, TENANT_B_ID) as conn:
            await run_each(conn, deleting(ROOT_TABLES))
        run_alembic(settings, "downgrade", "0008")
        await reset_engines(migrator_engine, test_engine)
        # Measured at 0008 itself: later revisions add policies to these tables (0029's inbox lookup, say), so
        # the policies at head are not the ones a refused downgrade of 0008 must leave.
        at_0008 = await policies(migrator_engine, schema)
        await add_root_rows(migrator_engine, schema, TENANT_B_ID)
        assert "0008 downgrade refused: the cluster holds 1 tenant(s)" in await refused("0007")
        assert await version(migrator_engine, schema) == "0008"
        assert await policies(migrator_engine, schema) == at_0008
    finally:
        run_alembic(settings, "upgrade", "head")
        await reset_engines(migrator_engine, test_engine)
