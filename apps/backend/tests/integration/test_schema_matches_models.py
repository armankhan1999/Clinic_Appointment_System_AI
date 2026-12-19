"""The models of every context describe the schema the migrations build (data LLD 1.1, 2.5, 4.1 rule M-10).

Alembic's comparison finds missing or extra tables, columns, indexes, unique and foreign keys, and a changed
type or nullability. It does not look at CHECK constraints, at the names of keys it can match by their
columns, at index predicates or at row-level security, so the rest is read from the catalog here. Checks are
compared by name: the database stores its own rewriting of the text. The Phase 1 models in `clinic.db.models`
leave their checks to the migrations, so those are compared only for the tables of the contexts.
"""

from typing import Any

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import CheckConstraint, Connection, Table, text
from sqlalchemy.dialects.postgresql.base import ischema_names
from sqlalchemy.ext.asyncio import AsyncEngine

from clinic.config import SchemaSet, Settings
from clinic.db.models import Base
from clinic.db.profiles import AppendOnlyRow
from clinic.db.registry import metadata
from clinic.knowledge.infra.models import HalfVec

PHASE1_MODULE = "clinic.db.models"
CONTEXT_TABLES: tuple[Table, ...] = tuple(
    sorted(
        (
            mapper.local_table
            for mapper in Base.registry.mappers
            if mapper.class_.__module__ != PHASE1_MODULE and isinstance(mapper.local_table, Table)
        ),
        key=lambda table: table.name,
    )
)
# Template T5: the runtime roles may read and insert, never update or delete.
APPEND_ONLY_TABLES = frozenset(
    mapper.local_table.name
    for mapper in Base.registry.mappers
    if issubclass(mapper.class_, AppendOnlyRow) and isinstance(mapper.local_table, Table)
)

CONSTRAINTS = text(
    "SELECT t.relname, c.conname, c.contype::text FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid "
    "JOIN pg_namespace n ON n.oid = t.relnamespace "
    "WHERE n.nspname = :schema AND c.contype IN ('c', 'f', 'p', 'u')"
)
PARTIAL_INDEXES = text(
    "SELECT c.relname, i.indisunique FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid "
    "JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = :schema AND i.indpred IS NOT NULL"
)
UNFINISHED = text(
    "SELECT c.conname FROM pg_constraint c JOIN pg_namespace n ON n.oid = c.connamespace "
    "WHERE n.nspname = :schema AND NOT c.convalidated "
    "UNION ALL SELECT c.relname FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid "
    "JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = :schema AND NOT i.indisvalid"
)
PROTECTION = text(
    "SELECT c.relname, c.relrowsecurity AND c.relforcerowsecurity AS forced, "
    "(SELECT array_agg(r.rolname::text ORDER BY r.rolname) FROM pg_policy p "
    " JOIN pg_roles r ON r.oid = ANY(p.polroles) WHERE p.polrelid = c.oid AND p.polname = 'tenant_isolation' "
    " AND p.polpermissive AND p.polcmd = '*') AS roles, "
    "(SELECT pg_get_expr(p.polqual, p.polrelid) = pg_get_expr(p.polwithcheck, p.polrelid) "
    " AND pg_get_expr(p.polqual, p.polrelid) LIKE '(tenant_id = ( SELECT %current_tenant_id()%' "
    " FROM pg_policy p WHERE p.polrelid = c.oid AND p.polname = 'tenant_isolation') AS by_tenant, "
    "(SELECT count(*) FROM pg_policy p WHERE p.polrelid = c.oid) AS policies "
    "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
    "WHERE n.nspname = :schema AND c.relkind IN ('r', 'p')"
)
PARTITIONS = text(
    "SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
    "WHERE n.nspname = current_schema() AND c.relkind = 'r' AND c.relispartition"
)


def schema_differences(connection: Connection) -> list[Any]:
    """Without the monthly partitions: a job creates them, and each has the shape of its parent."""
    partitions = set(connection.scalars(PARTITIONS))
    # SQLAlchemy does not know pgvector's type: without this it warns and compares nothing.
    ischema_names["extensions.halfvec"] = HalfVec
    context = MigrationContext.configure(
        connection,
        opts={
            "compare_type": True,
            "compare_server_default": False,
            "include_name": lambda name, kind, _parents: kind != "table" or name not in partitions,
        },
    )
    return list(compare_metadata(context, metadata))


async def test_the_models_and_the_migrated_schema_are_the_same(
    settings: Settings, migrator_engine: AsyncEngine
) -> None:
    async with migrator_engine.connect() as conn:
        await conn.execute(text(f'set search_path to "{settings.db_test_schema}"'))
        differences = await conn.run_sync(schema_differences)
    assert differences == []


async def test_constraints_have_the_names_of_the_models(
    settings: Settings, migrator_engine: AsyncEngine
) -> None:
    async with migrator_engine.connect() as conn:
        rows = (await conn.execute(CONSTRAINTS, {"schema": settings.db_test_schema})).all()
        partial = (await conn.execute(PARTIAL_INDEXES, {"schema": settings.db_test_schema})).all()
        unfinished = (await conn.execute(UNFINISHED, {"schema": settings.db_test_schema})).all()
    assert unfinished == []

    found: dict[str, set[str]] = {}
    for table, name, kind in rows:
        if kind != "c" or table in {context_table.name for context_table in CONTEXT_TABLES}:
            found.setdefault(table, set()).add(name)
    expected: dict[str, set[str]] = {}
    for table in metadata.sorted_tables:
        expected[table.name] = {
            str(constraint.name)
            for constraint in table.constraints
            if table in CONTEXT_TABLES or not isinstance(constraint, CheckConstraint)
        }
    differences = {
        name: {"database only": found.get(name, set()) - names, "models only": names - found.get(name, set())}
        for name, names in expected.items()
        if found.get(name, set()) != names
    }
    assert differences == {}

    modelled = {
        (index.name, bool(index.unique))
        for table in CONTEXT_TABLES
        for index in table.indexes
        if index.dialect_options["postgresql"]["where"] is not None
    }
    assert modelled <= {tuple(row) for row in partial}


@pytest.mark.parametrize("table", CONTEXT_TABLES, ids=lambda table: table.name)
def test_names_fit_postgres_and_json_documents_are_bounded(table: Table) -> None:
    names = [str(constraint.name) for constraint in table.constraints]
    names += [str(index.name) for index in table.indexes]
    assert [name for name in names if len(name) > 63] == []
    checks = " ".join(str(c.sqltext) for c in table.constraints if isinstance(c, CheckConstraint))
    unbounded = [
        column.name
        for column in table.columns
        if column.type.__class__.__name__ == "JSONB" and f"octet_length({column.name}::text)" not in checks
    ]
    assert unbounded == []


async def test_every_table_of_a_context_is_isolated_by_tenant(
    settings: Settings, migrator_engine: AsyncEngine
) -> None:
    roles = SchemaSet.named(settings, "test")
    policy_roles = sorted(
        {roles.app_role, roles.gateway_role, roles.maintenance_role, roles.analytics_ro_role,
         "clinic_migrator"}
    )  # fmt: skip
    async with migrator_engine.connect() as conn:
        rows = (await conn.execute(PROTECTION, {"schema": settings.db_test_schema})).all()
    found = {row.relname: (row.forced, row.roles, row.by_tenant, row.policies) for row in rows}
    assert {table.name: found[table.name] for table in CONTEXT_TABLES} == {
        table.name: (True, policy_roles, True, 1) for table in CONTEXT_TABLES
    }
