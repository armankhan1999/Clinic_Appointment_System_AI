"""Resumable steps on tables that already hold rows (data LLD 4.1 rules M-2 to M-6, M-14).

For a revision that builds indexes concurrently or validates constraints, inside
`clinic.db.unfinished.step_by_step(...)`. Each call commits on its own and reads the catalog first, so a run
that stopped is simply run again, and a downgrade also removes what a half-built upgrade left.

    with step_by_step(op.get_context(), where.schema, "upgrade", "0010", revision):
        steps = Steps(revision, "upgrade", where)
        steps.build_index("ux_doctors_tenant_slug", "doctors", "(tenant_id, slug)", unique=True)
        steps.add_checks({"ck_doctors_slug": ("doctors", "CHECK (...)")})
        steps.add_foreign_keys([tenant_key("doctors", "bio_approved_by", "staff_users")])
    steps.report()

Importable as `steps`, like `newtables`.
"""

import json
import time
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Literal

from alembic import op
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from newtables import LOCK_TIMEOUT, OWNER, Target, checked, run_together

INDEX_LOCK_TIMEOUT = "10min"
VALIDATION_POLICY = "migration_check"


@dataclass(frozen=True)
class ForeignKey:
    name: str
    table: str
    columns: tuple[str, ...]
    parent: str
    parent_columns: tuple[str, ...]
    on_delete: str = "RESTRICT"


def tenant_key(
    table: str, column: str, parent: str, *, on_delete: str = "RESTRICT", name: str | None = None
) -> ForeignKey:
    """(tenant_id, column) -> parent (tenant_id, id), named after the non-tenant column (data LLD 1.1)."""
    return ForeignKey(
        name or f"fk_{table}_{column}", table, ("tenant_id", column), parent, ("tenant_id", "id"), on_delete
    )


class Steps:
    def __init__(self, revision: str, direction: Literal["upgrade", "downgrade"], where: Target) -> None:
        self.revision, self.direction, self.where = revision, direction, where
        self.done: list[tuple[str, int]] = []  # (step, milliseconds), names only (rule M-14)
        self.started = time.monotonic()
        self._lock_timeout(LOCK_TIMEOUT)

    def run(self, label: str, *statements: str) -> None:
        """One step: one statement alone (CONCURRENTLY allows no transaction), or several together."""
        started = time.monotonic()
        try:
            if len(statements) == 1:
                op.execute(statements[0])
            else:
                run_together(statements)
        except IntegrityError as exc:
            # The driver's message carries the row's values in its DETAIL: keep the step and SQLSTATE only.
            sqlstate = getattr(exc.orig, "sqlstate", None)
            raise RuntimeError(
                f"{self.revision} {self.direction} stopped at {label!r} (SQLSTATE {sqlstate}): a row breaks "
                f"the rule this step adds. Correct it and run the {self.direction} again; it resumes."
            ) from None
        self.done.append((label, round((time.monotonic() - started) * 1000)))

    def _lock_timeout(self, value: str) -> None:
        # Session level: SET LOCAL has no effect outside a transaction block.
        op.execute(f"SET lock_timeout = '{value}'")

    def indexes(self) -> dict[str, bool]:
        """Index name -> valid."""
        rows = op.get_bind().execute(
            text(
                "SELECT c.relname, i.indisvalid FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid "
                "JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = :schema"
            ),
            {"schema": self.where.schema},
        )
        return {row.relname: row.indisvalid for row in rows}

    def constraints(self) -> dict[str, bool]:
        """Constraint name -> validated."""
        rows = op.get_bind().execute(
            text(
                "SELECT c.conname, c.convalidated FROM pg_constraint c "
                "JOIN pg_namespace n ON n.oid = c.connamespace WHERE n.nspname = :schema"
            ),
            {"schema": self.where.schema},
        )
        return {row.conname: row.convalidated for row in rows}

    def not_null(self, table: str, column: str) -> bool:
        return bool(
            op.get_bind()
            .execute(
                text(
                    "SELECT a.attnotnull FROM pg_attribute a JOIN pg_class c ON c.oid = a.attrelid "
                    "JOIN pg_namespace n ON n.oid = c.relnamespace "
                    "WHERE n.nspname = :schema AND c.relname = :table AND a.attname = :column"
                ),
                {"schema": self.where.schema, "table": table, "column": column},
            )
            .scalar_one()
        )

    def build_index(self, name: str, table: str, key: str, *, unique: bool = False) -> None:
        """Rule M-4: keep a valid index of this name, drop and rebuild an invalid one."""
        checked(name, table)
        valid = self.indexes().get(name)
        if valid:
            return
        self._lock_timeout(INDEX_LOCK_TIMEOUT)
        if valid is not None:
            self.run(f"dropped invalid {name}", f"DROP INDEX CONCURRENTLY IF EXISTS {name}")
        kind = "UNIQUE INDEX" if unique else "INDEX"
        self.run(f"built {name}", f"CREATE {kind} CONCURRENTLY {name} ON {table} {key}")
        self._lock_timeout(LOCK_TIMEOUT)

    def replace_index(self, name: str, table: str, key: str, *, unique: bool = False) -> None:
        """Give `name` a new definition: the new index is built beside it, then takes its name. A stand-in
        that is there already may come from the other direction of an interrupted run, so it is rebuilt."""
        stand_in = f"{name}_next"
        self.drop_index(stand_in)
        self.build_index(stand_in, table, key, unique=unique)
        self.run(
            f"replaced {name}",
            f"DROP INDEX IF EXISTS {name}",
            f"ALTER INDEX {stand_in} RENAME TO {name}",
        )

    def drop_index(self, name: str) -> None:
        checked(name)
        if name in self.indexes():
            self._lock_timeout(INDEX_LOCK_TIMEOUT)
            self.run(f"dropped {name}", f"DROP INDEX CONCURRENTLY IF EXISTS {name}")
            self._lock_timeout(LOCK_TIMEOUT)

    def add_checks(self, checks: Mapping[str, tuple[str, str]]) -> None:
        """Rule M-5: `{name: (table, "CHECK (...)")}`, added NOT VALID, then validated in a second step."""
        checked(*checks, *(table for table, _ in checks.values()))
        existing = self.constraints()
        self.run_if_any(
            f"added {', '.join(name for name in checks if name not in existing)}",
            [
                f"ALTER TABLE {table} ADD CONSTRAINT {name} {check} NOT VALID"
                for name, (table, check) in checks.items()
                if name not in existing
            ],
        )
        self._validate({name: table for name, (table, _) in checks.items()})

    def replace_checks(self, checks: Mapping[str, tuple[str, str]]) -> None:
        """Give each check a new definition (arguments as in add_checks): the new one is validated beside it,
        then takes its name, so the table is never without the rule. A stand-in that is there already may come
        from the other direction of an interrupted run, so it is added again."""
        stand_ins = {f"{name}_next": check for name, check in checks.items()}
        for name, (table, _) in stand_ins.items():
            self.drop_constraint(table, name)
        self.add_checks(stand_ins)
        self.run(
            f"replaced {', '.join(checks)}",
            *(
                statement
                for name, (table, _) in checks.items()
                for statement in (
                    f"ALTER TABLE {table} DROP CONSTRAINT IF EXISTS {name}",
                    f"ALTER TABLE {table} RENAME CONSTRAINT {name}_next TO {name}",
                )
            ),
        )

    def add_foreign_keys(self, keys: Sequence[ForeignKey]) -> None:
        """Rule M-5 on forced tables. The owner validates a key with a query on both tables, which fails
        closed without a tenant and would miss other tenants' rows with one. For the time of the validation it
        therefore reads them through a SELECT policy of its own, as 0006 does for organisations; no runtime
        role is named in it, FORCE stays on, and a run that stopped drops it when it is run again."""
        for key in keys:
            checked(key.name, key.table, key.parent, *key.columns, *key.parent_columns)
            if key.on_delete not in ("RESTRICT", "CASCADE"):
                raise ValueError(f"unexpected ON DELETE {key.on_delete!r}")
        existing = self.constraints()
        self.run_if_any(
            f"added {', '.join(key.name for key in keys if key.name not in existing)}",
            [
                f"ALTER TABLE {key.table} ADD CONSTRAINT {key.name} FOREIGN KEY ({', '.join(key.columns)}) "
                f"REFERENCES {key.parent} ({', '.join(key.parent_columns)}) "
                f"ON DELETE {key.on_delete} NOT VALID"
                for key in keys
                if key.name not in existing
            ],
        )
        tables = sorted({name for key in keys for name in (key.table, key.parent)})
        drop_policies = [f"DROP POLICY IF EXISTS {VALIDATION_POLICY} ON {table}" for table in tables]
        existing = self.constraints()
        if not all(existing[key.name] for key in keys):
            self.run(
                f"opened {VALIDATION_POLICY}",
                *drop_policies,
                *(
                    f"CREATE POLICY {VALIDATION_POLICY} ON {table} AS PERMISSIVE FOR SELECT TO {OWNER} "
                    "USING (true)"
                    for table in tables
                ),
            )
            self._validate({key.name: key.table for key in keys})
        self.run(f"closed {VALIDATION_POLICY}", *drop_policies)

    def _validate(self, constraints: Mapping[str, str]) -> None:
        existing = self.constraints()
        self.run_if_any(
            f"validated {', '.join(name for name in constraints if not existing[name])}",
            [
                f"ALTER TABLE {table} VALIDATE CONSTRAINT {name}"
                for name, table in constraints.items()
                if not existing[name]
            ],
        )

    def set_not_null(self, table: str, column: str) -> None:
        """Rule M-6: the valid CHECK proves that no row is NULL, so SET NOT NULL skips its scan."""
        checked(table, column)
        check = f"ck_{table}_{column}_not_null"
        if not self.not_null(table, column):
            self.add_checks({check: (table, f"CHECK ({column} IS NOT NULL)")})
            self.run(
                f"set {table}.{column} not null", f"ALTER TABLE {table} ALTER COLUMN {column} SET NOT NULL"
            )
        self.drop_constraint(table, check)

    def drop_constraint(self, table: str, name: str) -> None:
        checked(table, name)
        if name in self.constraints():
            self.run(f"dropped {name}", f"ALTER TABLE {table} DROP CONSTRAINT {name}")

    def run_if_any(self, label: str, statements: Iterable[str]) -> None:
        if found := list(statements):
            self.run(label, *found)

    def report(self) -> None:
        report = {
            "report": "migration_steps", "revision": self.revision, "step": self.direction,
            "schema": self.where.schema, "statements": self.done,
            "elapsed_ms": round((time.monotonic() - self.started) * 1000),
        }  # fmt: skip
        print(json.dumps(report), flush=True)
