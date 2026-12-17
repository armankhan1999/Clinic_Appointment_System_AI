"""Tables born final in a tenant revision (data LLD 2.3, 2.5, 4.1 rules M-11 to M-13).

A revision holds its CREATE TABLE text, frozen, and passes it here. The session's search_path is the tenant
schema (env.py), so the text names tables and current_tenant_id() without a schema.

    where = target()
    create_tables(where, TABLE_DDL, TABLES, append_only=("consent_records",))
    ...
    drop_tables(revision, TABLES)

Every table gets row-level security, enabled and forced, the tenant_isolation policy of template T1 for the
whole role list, and the grants of section 2.3: the app and maintenance roles read and write, and on an
append-only table (template T5) only read and insert, with a trigger that also stops the owner. The
agent-state, gateway and analytics roles get nothing; a revision grants them what section 3 says.

Importable as `newtables`, like `fingerprint` and `batching`. Statements of one step go to the server together
in a DO block: one round trip, and the locks on existing parents last only for the step's transaction.
"""

import re
from collections.abc import Collection, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass

from alembic import context, op
from sqlalchemy import Connection, text

from clinic.config import SchemaSet

LOCK_TIMEOUT = "3s"  # rule M-3
OWNER = "clinic_migrator"
APPEND_ONLY_FUNCTION = "reject_append_only_change"
_IDENTIFIER = re.compile(r"[a-z_][a-z0-9_]{0,62}")


@dataclass(frozen=True)
class Target:
    """The schema and roles of this run. Every name passed `checked` before it can reach SQL text."""

    schema: str
    roles: SchemaSet

    @property
    def policy_roles(self) -> str:
        """Template T1's role list (data LLD 2.5)."""
        roles = self.roles
        return ", ".join(
            (roles.app_role, roles.gateway_role, roles.maintenance_role, roles.analytics_ro_role, OWNER)
        )

    @property
    def writers(self) -> str:
        return f"{self.roles.app_role}, {self.roles.maintenance_role}"


def checked(*names: str) -> None:
    for name in names:
        if not _IDENTIFIER.fullmatch(name):
            raise ValueError(f"unsafe identifier {name!r}")


def target() -> Target:
    config = op.get_context().config
    if config is None:
        raise RuntimeError("run migrations through the Alembic command line (env.py sets the target)")
    where = Target(schema=config.attributes["schema"], roles=config.attributes["schema_set"])
    roles = where.roles
    checked(
        where.schema, roles.app_role, roles.gateway_role, roles.maintenance_role, roles.agent_state_role,
        roles.analytics_ro_role,
    )  # fmt: skip
    return where


def run_together(statements: Iterable[str]) -> None:
    """One round trip and one implicit transaction for several statements."""
    body = ";\n".join(statements)
    if body:
        op.execute(f"DO $migration$ BEGIN\n{body};\nEND $migration$")


def create_append_only_function(where: Target) -> None:
    """Template T5's trigger function, one per schema: revision 0010 creates it for every later revision."""
    op.execute(
        f"CREATE FUNCTION {where.schema}.{APPEND_ONLY_FUNCTION}() RETURNS trigger "
        "LANGUAGE plpgsql SET search_path = '' AS $$ BEGIN "
        "RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = TG_TABLE_NAME || ' is append-only'; "
        "END $$"
    )
    op.execute(f"REVOKE ALL ON FUNCTION {where.schema}.{APPEND_ONLY_FUNCTION}() FROM PUBLIC")


def drop_append_only_function(where: Target) -> None:
    op.execute(f"DROP FUNCTION IF EXISTS {where.schema}.{APPEND_ONLY_FUNCTION}()")


def create_tables(
    where: Target, ddl: Sequence[str], tables: Sequence[str], *, append_only: Collection[str] = ()
) -> None:
    """Create `tables` with the revision's own `ddl` (tables, then their indexes) and protect each of them."""
    checked(*tables)
    if unknown := set(append_only) - set(tables):
        raise ValueError(f"append_only names tables the revision does not create: {sorted(unknown)}")
    op.execute(f"SET LOCAL lock_timeout = '{LOCK_TIMEOUT}'")
    run_together(ddl)
    statements = []
    for table in tables:
        statements += [
            f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY",
            f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY",
            f"CREATE POLICY tenant_isolation ON {table} AS PERMISSIVE FOR ALL TO {where.policy_roles} "
            f"USING (tenant_id = (SELECT {where.schema}.current_tenant_id())) "
            f"WITH CHECK (tenant_id = (SELECT {where.schema}.current_tenant_id()))",
            # The default privileges of 0001 and 0007 already grant DML; the table's own list is stated here.
            f"REVOKE ALL ON {table} FROM {where.writers}",
        ]
        if table in append_only:
            statements += [
                f"GRANT SELECT, INSERT ON {table} TO {where.writers}",
                f"CREATE TRIGGER {table}_append_only BEFORE UPDATE OR DELETE ON {table} "
                f"FOR EACH ROW EXECUTE FUNCTION {where.schema}.{APPEND_ONLY_FUNCTION}()",
            ]
        else:
            statements.append(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {table} TO {where.writers}")
    run_together(statements)


@contextmanager
def as_tenant(bind: Connection, tenant_id: str) -> Iterator[None]:
    """Rule M-13: the owner is bound by FORCE, so it reads and writes one tenant's rows at a time. The setting
    ends with the transaction at the latest; a VALIDATE must not run under it (rule M-5)."""
    setting = text("SELECT set_config('app.tenant_id', :tenant_id, true)")
    bind.execute(setting, {"tenant_id": tenant_id})
    yield
    bind.execute(setting, {"tenant_id": ""})


def tenant_ids(bind: Connection) -> list[str]:
    """Every tenant of this cluster, through the owner's tenant_directory policy (revision 0006)."""
    return [
        str(row) for row in bind.execute(text("SELECT tenant_id FROM organisations ORDER BY 1")).scalars()
    ]


def existing_tables(bind: Connection, tables: Iterable[str]) -> list[str]:
    """Those of `tables` that exist: a downgrade also undoes an upgrade that stopped before creating them."""
    names = list(tables)
    rows = bind.execute(
        text("SELECT name FROM unnest(CAST(:names AS text[])) AS name WHERE to_regclass(name) IS NOT NULL"),
        {"names": names},
    )
    found = set(rows.scalars())
    return [name for name in names if name in found]


def has_column(bind: Connection, table: str, column: str) -> bool:
    return bool(
        bind.execute(
            text(
                "SELECT EXISTS (SELECT FROM pg_attribute WHERE attrelid = to_regclass(:table) "
                "AND attname = :column AND NOT attisdropped)"
            ),
            {"table": table, "column": column},
        ).scalar_one()
    )


def count_rows(bind: Connection, conditions: Mapping[str, str]) -> dict[str, int]:
    """Rows of each existing table that match its condition, over every tenant; tables without one are left
    out. Not inside an autocommit block: the tenant setting lasts for one transaction."""
    checked(*conditions)
    tables = existing_tables(bind, conditions)
    counts = " UNION ALL ".join(
        f"SELECT '{table}' AS table_name, count(*) AS found "  # noqa: S608  # names checked above
        f"FROM {table} WHERE {conditions[table]}"
        for table in tables
    )
    found: dict[str, int] = {}
    if counts:
        for tenant_id in tenant_ids(bind):
            with as_tenant(bind, tenant_id):
                for row in bind.execute(text(counts)).all():
                    if row.found:
                        found[row.table_name] = found.get(row.table_name, 0) + row.found
    return found


def refuse_data_loss(revision: str, conditions: Mapping[str, str]) -> None:
    """Rule M-12: stop a downgrade, with counts only, while rows exist that the revision did not create.

    `conditions` gives, per table, the rows that count: "true" for all of them. The caller locks the tables
    first, so no row arrives between the count and the drop."""
    found = count_rows(op.get_bind(), conditions)
    if found and context.get_x_argument(as_dictionary=True).get("allow_data_loss") != revision:
        raise RuntimeError(
            f"{revision} downgrade refused: rows this revision did not create exist {found}. They are "
            "tenants' data (data LLD 4.1 rule M-12); with an approved change record run again with "
            f"-x allow_data_loss={revision}."
        )


def lock_tables(tables: Sequence[str]) -> None:
    checked(*tables)
    op.execute(f"SET LOCAL lock_timeout = '{LOCK_TIMEOUT}'")
    op.execute(f"LOCK TABLE {', '.join(tables)} IN ACCESS EXCLUSIVE MODE")


def drop_tables(revision: str, tables: Sequence[str], *, in_use: Mapping[str, str] | None = None) -> None:
    """Drop the revision's tables together, so their order does not matter, unless one holds rows.

    `in_use` replaces "any row" for a table in which the revision wrote rows itself, and adds the tables whose
    columns the same transaction drops: `{"staff_users": "email IS NOT NULL"}`."""
    conditions = {**dict.fromkeys(tables, "true"), **(in_use or {})}
    present = existing_tables(op.get_bind(), conditions)
    if present:
        lock_tables(present)
        refuse_data_loss(revision, {table: conditions[table] for table in present})
    if dropped := [table for table in present if table in tables]:
        op.execute(f"DROP TABLE {', '.join(dropped)}")
