"""Tenant foreign keys: composite (tenant_id, <column>) keys and root keys to organisations (P2-S04-T03;
data LLD 1.1, 1.2, 4.1 rules M-2, M-3, M-5, M-12, 4.3).

Expand revision for release R0.1, run as clinic_migrator with search_path set to the tenant schema (env.py).
Like 0005, every statement runs on its own outside a transaction under lock_timeout = '3s' (rule M-3), and
every step reads the catalog first, so an interrupted run is simply run again. Until it has finished, its mark
makes env.py refuse every other run (rule M-2, clinic.db.unfinished).

0. Refuse if revision 0005 is incomplete. The mark covers a run that stopped; this reads the schema itself,
   for what leaves no mark: a version stamped by hand, or a dump restored without its comments. 0005 creates
   outbox_due_tenants() last and drops it first, so the function stands for a whole 0005.
1. Refuse, printing counts only, if the new keys would reject a row: a row whose parent belongs to another
   tenant, or a root-table row whose tenant has no organisations row. Nothing has changed at that point.
   The counts run in the revision's own transaction, before its first statement, because organisations is
   read under each tenant's context: set_config(..., true) ends with that transaction, so no statement of
   the revision runs with a tenant context set.
2. For each of the 18 Phase 1 foreign keys (0001_baseline.py), add <name>_t FOREIGN KEY (tenant_id,
   <column>) REFERENCES <parent> (tenant_id, id) with the same ON DELETE, NOT VALID (SHARE ROW EXCLUSIVE on
   both tables, no scan); then VALIDATE it (SHARE UPDATE EXCLUSIVE: reads and writes go on, rule M-5); then,
   in one statement, drop the old key and rename <name>_t to <name>, so the name follows section 1.1 (named
   after the non-tenant column).
3. The root tables get fk_<table>_tenant_id FOREIGN KEY (tenant_id) REFERENCES organisations (tenant_id)
   ON DELETE RESTRICT, added NOT VALID and validated the same way. Root tables: section 4.3's list
   (staff_users, clinic_settings, doctors, patients, clinic_info) and login_failures, whose section 3 spec
   has the key. audit_log keeps having no foreign key (hld-lld.md:312).
   VALIDATE checks the existing rows with one query run as the current role, the owner, and organisations
   is forced (rule M-11), so the tenant policy applies to that query and fails closed with no tenant
   context (seen on PostgreSQL 17). The revision therefore first creates tenant_directory, a SELECT policy
   on organisations for clinic_migrator alone, USING (true) (section 4.5, which planned it for 0007; the
   table holds names and kinds only): the validation query sees every organisations row and FORCE stays
   on. Each VALIDATE then holds SHARE UPDATE EXCLUSIVE on its root table and ROW SHARE on organisations,
   so reads and writes of both go on (rule M-5). CREATE POLICY itself takes ACCESS EXCLUSIVE on
   organisations for the catalog change only, under lock_timeout.

Downgrade (section 4.3): the same steps with <name>_p, the single-column Phase 1 key, then the root keys and
tenant_directory are dropped. Every composite key implies its single-column one, so nothing can refuse and
no row is touched.

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-15
"""

import json
import re
import time
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from alembic import op
from sqlalchemy import Connection, text
from sqlalchemy.exc import IntegrityError

from clinic.db.unfinished import step_by_step

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
PHASE = "expand"

LOCK_TIMEOUT = "3s"
_IDENTIFIER = re.compile(r"[a-z_][a-z0-9_]{0,62}")


@dataclass(frozen=True)
class ForeignKey:
    name: str
    table: str
    column: str
    parent: str
    on_delete: str  # as written in 0001_baseline.py


# 0001_baseline.py:78-79, :108, :137-138, :152-153, :212-219, :246-247, :266-269, :290-292, :306-308, :325.
PHASE1_FOREIGN_KEYS = (
    ForeignKey(
        "fk_staff_sessions_staff_user_id", "staff_sessions", "staff_user_id", "staff_users", "CASCADE"
    ),
    ForeignKey("fk_clinic_settings_updated_by", "clinic_settings", "updated_by", "staff_users", "NO ACTION"),
    ForeignKey("fk_doctor_schedules_doctor_id", "doctor_schedules", "doctor_id", "doctors", "RESTRICT"),
    ForeignKey("fk_doctor_leaves_doctor_id", "doctor_leaves", "doctor_id", "doctors", "RESTRICT"),
    ForeignKey("fk_doctor_leaves_created_by", "doctor_leaves", "created_by", "staff_users", "NO ACTION"),
    ForeignKey("fk_appointments_patient_id", "appointments", "patient_id", "patients", "RESTRICT"),
    ForeignKey("fk_appointments_doctor_id", "appointments", "doctor_id", "doctors", "RESTRICT"),
    ForeignKey(
        "fk_appointments_rescheduled_from", "appointments", "rescheduled_from", "appointments", "NO ACTION"
    ),
    ForeignKey(
        "fk_appointments_created_by_staff_id",
        "appointments",
        "created_by_staff_id",
        "staff_users",
        "NO ACTION",
    ),
    ForeignKey(
        "fk_appointments_attendance_marked_by",
        "appointments",
        "attendance_marked_by",
        "staff_users",
        "NO ACTION",
    ),
    ForeignKey("fk_reminders_appointment_id", "reminders", "appointment_id", "appointments", "RESTRICT"),
    ForeignKey(
        "fk_notifications_appointment_id", "notifications", "appointment_id", "appointments", "RESTRICT"
    ),
    ForeignKey("fk_notifications_patient_id", "notifications", "patient_id", "patients", "RESTRICT"),
    ForeignKey("fk_handoff_tickets_patient_id", "handoff_tickets", "patient_id", "patients", "RESTRICT"),
    ForeignKey(
        "fk_handoff_tickets_resolved_by", "handoff_tickets", "resolved_by", "staff_users", "NO ACTION"
    ),
    ForeignKey("fk_emergency_alerts_patient_id", "emergency_alerts", "patient_id", "patients", "RESTRICT"),
    ForeignKey(
        "fk_emergency_alerts_acknowledged_by",
        "emergency_alerts",
        "acknowledged_by",
        "staff_users",
        "NO ACTION",
    ),
    ForeignKey("fk_clinic_info_updated_by", "clinic_info", "updated_by", "staff_users", "NO ACTION"),
)
ROOT_TABLES = ("staff_users", "clinic_settings", "doctors", "patients", "clinic_info", "login_failures")
# The owner's read of every organisations row, for the root keys' validation (step 3).
DIRECTORY_POLICY = "tenant_directory"
# Stand-in suffixes: _t has the tenant shape, _p the Phase 1 shape.
TENANT_SUFFIX, PHASE1_SUFFIX = "_t", "_p"


def _schema() -> str:
    config = op.get_context().config
    if config is None:
        raise RuntimeError("run migrations through the Alembic command line (env.py sets the target)")
    schema: str = config.attributes["schema"]
    names = [schema, "organisations", DIRECTORY_POLICY, *ROOT_TABLES]
    for key in PHASE1_FOREIGN_KEYS:
        names += [key.name + TENANT_SUFFIX, key.name + PHASE1_SUFFIX, key.table, key.column, key.parent]
    for name in names:
        if not _IDENTIFIER.fullmatch(name):
            raise ValueError(f"unsafe identifier {name!r}")
    return schema


@dataclass(frozen=True)
class KeyState:
    columns: tuple[str, ...]
    valid: bool


class _Run:
    """One run of the revision: catalog reads, timed statements and a report of names only (rule M-14)."""

    def __init__(self, step: Literal["upgrade", "downgrade"], schema: str) -> None:
        self.step, self.schema = step, schema
        # (what, milliseconds): each statement commits on its own, so its wall time bounds how long it held
        # its lock (round trip included).
        self.done: list[tuple[str, int]] = []
        self.started = time.monotonic()

    @property
    def bind(self) -> Connection:
        return op.get_bind()

    def execute(self, statement: str, label: str) -> None:
        started = time.monotonic()
        try:
            op.execute(statement)
        except IntegrityError as exc:
            # The counts are the detector (rule M-14). A row written after them can still break a key here,
            # and the driver's message carries its values in the DETAIL: keep the step and the SQLSTATE only.
            sqlstate = getattr(exc.orig, "sqlstate", None)
            raise RuntimeError(
                f"{revision} {self.step} stopped at {label!r} (SQLSTATE {sqlstate}): a row written after its "
                f"checks breaks a key. Run the {self.step} again; it counts such rows and resumes."
            ) from None
        self.done.append((label, round((time.monotonic() - started) * 1000)))

    def foreign_keys(self) -> dict[str, KeyState]:
        rows = self.bind.execute(
            text(
                "SELECT c.conname, c.convalidated, ARRAY(SELECT a.attname::text FROM unnest(c.conkey) "
                "WITH ORDINALITY AS k(attnum, position) JOIN pg_attribute a ON a.attrelid = c.conrelid "
                "AND a.attnum = k.attnum ORDER BY k.position) AS columns "
                "FROM pg_constraint c JOIN pg_namespace n ON n.oid = c.connamespace "
                "WHERE n.nspname = :schema AND c.contype = 'f'"
            ),
            {"schema": self.schema},
        )
        return {row.conname: KeyState(tuple(row.columns), row.convalidated) for row in rows}

    def has_directory_policy(self) -> bool:
        return bool(
            self.bind.execute(
                text(
                    "SELECT count(*) FROM pg_policy p JOIN pg_class c ON c.oid = p.polrelid "
                    "JOIN pg_namespace n ON n.oid = c.relnamespace "
                    "WHERE n.nspname = :schema AND c.relname = 'organisations' AND p.polname = :policy"
                ),
                {"schema": self.schema, "policy": DIRECTORY_POLICY},
            ).scalar_one()
        )

    def replace(self, key: ForeignKey, *, to_tenant: bool) -> None:
        """Add the stand-in NOT VALID, validate it, then drop the old key and rename in one statement."""
        columns = ("tenant_id", key.column) if to_tenant else (key.column,)
        stand_in = key.name + (TENANT_SUFFIX if to_tenant else PHASE1_SUFFIX)
        state = self.foreign_keys()
        current = state.get(key.name)
        if current is None or current.columns != columns:
            if stand_in not in state:
                parent_columns = "tenant_id, id" if to_tenant else "id"
                self.execute(
                    f"ALTER TABLE {key.table} ADD CONSTRAINT {stand_in} FOREIGN KEY ({', '.join(columns)}) "
                    f"REFERENCES {key.parent} ({parent_columns}) ON DELETE {key.on_delete} NOT VALID",
                    f"added {stand_in}",
                )
            if not state.get(stand_in, KeyState((), False)).valid:
                self.execute(
                    f"ALTER TABLE {key.table} VALIDATE CONSTRAINT {stand_in}", f"validated {stand_in}"
                )
            self.execute(
                f"DO $$ BEGIN ALTER TABLE {key.table} DROP CONSTRAINT IF EXISTS {key.name}; "
                f"ALTER TABLE {key.table} RENAME CONSTRAINT {stand_in} TO {key.name}; END $$",
                f"swapped {key.name}",
            )
        # A stand-in an interrupted run in the other direction left behind.
        for leftover in (key.name + TENANT_SUFFIX, key.name + PHASE1_SUFFIX):
            if leftover in self.foreign_keys():
                self.execute(f"ALTER TABLE {key.table} DROP CONSTRAINT {leftover}", f"dropped {leftover}")

    def report(self) -> None:
        elapsed_ms = round((time.monotonic() - self.started) * 1000)
        report = {
            "report": "tenant_fks", "revision": revision, "step": self.step, "schema": self.schema,
            "statements": self.done, "elapsed_ms": elapsed_ms,
        }  # fmt: skip
        print(json.dumps(report), flush=True)


def _tenants_without_organisation(run: _Run) -> set[str]:
    """organisations is forced (rule M-13), so each tenant is looked up under its own context, set for the
    revision's transaction only: the caller runs this before step_by_step(), which ends it."""
    roots = " UNION ".join(f"SELECT tenant_id FROM {table}" for table in ROOT_TABLES)  # noqa: S608  # constants
    tenants = [str(tenant) for tenant in run.bind.execute(text(roots)).scalars()]
    missing = set()
    for tenant in tenants:
        found = run.bind.execute(
            text(
                "SELECT set_config('app.tenant_id', :tenant, true), "
                "EXISTS (SELECT 1 FROM organisations WHERE tenant_id = CAST(:tenant AS uuid))"
            ),
            {"tenant": tenant},
        ).one()[1]
        if not found:
            missing.add(tenant)
    return missing


def _refuse_incomplete_tenant_keys(run: _Run) -> None:
    """Step 0: 0005's relay function is its last upgrade step and its first downgrade step."""
    marker = f"{run.schema}.outbox_due_tenants(timestamp with time zone, integer)"
    if run.bind.execute(text("SELECT to_regprocedure(:marker)"), {"marker": marker}).scalar_one() is None:
        raise RuntimeError(
            "0006 upgrade refused: revision 0005 is incomplete: its last step, outbox_due_tenants(), is "
            "missing although the version says 0005 (data LLD 4.1 rule M-2). Nothing was changed. Run "
            "`downgrade 0004`, then upgrade again."
        )


def _refuse_rejected_rows(run: _Run) -> None:
    """Rule M-12: count, by key, the rows the new keys would reject; values never leave the database."""
    counts = [
        f"SELECT '{key.name}' AS key, count(*) AS rejected FROM {key.table} c JOIN {key.parent} p "  # noqa: S608
        f"ON p.id = c.{key.column} WHERE p.tenant_id <> c.tenant_id"
        for key in PHASE1_FOREIGN_KEYS
    ]
    rejected = {
        row.key: row.rejected for row in run.bind.execute(text(" UNION ALL ".join(counts))) if row.rejected
    }
    missing = sorted(_tenants_without_organisation(run))
    if missing:
        for table in ROOT_TABLES:
            orphans = run.bind.execute(
                text(f"SELECT count(*) FROM {table} WHERE tenant_id = ANY(CAST(:missing AS uuid[]))"),  # noqa: S608
                {"missing": missing},
            ).scalar_one()
            if orphans:
                rejected[f"fk_{table}_tenant_id"] = orphans
    if rejected:
        raise RuntimeError(
            f"0006 upgrade refused: rows the tenant keys would reject {rejected} (a parent in another "
            "tenant, or a tenant without an organisations row; data LLD 4.1 rule M-12). Nothing was changed."
        )


def upgrade() -> None:
    run = _Run("upgrade", _schema())
    _refuse_incomplete_tenant_keys(run)
    _refuse_rejected_rows(run)  # in the revision's transaction, which the block below commits (step 1)
    with step_by_step(op.get_context(), run.schema, "upgrade", "0005", revision):
        op.execute(f"SET lock_timeout = '{LOCK_TIMEOUT}'")  # session level: no transaction block here
        if not run.has_directory_policy():
            run.execute(
                f"CREATE POLICY {DIRECTORY_POLICY} ON organisations AS PERMISSIVE FOR SELECT "
                "TO clinic_migrator USING (true)",
                f"created {DIRECTORY_POLICY}",
            )
        for key in PHASE1_FOREIGN_KEYS:
            run.replace(key, to_tenant=True)
        state = run.foreign_keys()
        for table in ROOT_TABLES:
            name = f"fk_{table}_tenant_id"
            if name not in state:
                run.execute(
                    f"ALTER TABLE {table} ADD CONSTRAINT {name} FOREIGN KEY (tenant_id) "
                    "REFERENCES organisations (tenant_id) ON DELETE RESTRICT NOT VALID",
                    f"added {name}",
                )
            if not state.get(name, KeyState((), False)).valid:
                run.execute(f"ALTER TABLE {table} VALIDATE CONSTRAINT {name}", f"validated {name}")
    run.report()


def downgrade() -> None:
    run = _Run("downgrade", _schema())
    with step_by_step(op.get_context(), run.schema, "downgrade", revision, "0005"):
        op.execute(f"SET lock_timeout = '{LOCK_TIMEOUT}'")
        for key in PHASE1_FOREIGN_KEYS:
            run.replace(key, to_tenant=False)
        state = run.foreign_keys()
        for table in ROOT_TABLES:
            name = f"fk_{table}_tenant_id"
            if name in state:
                run.execute(f"ALTER TABLE {table} DROP CONSTRAINT {name}", f"dropped {name}")
        if run.has_directory_policy():
            run.execute(f"DROP POLICY {DIRECTORY_POLICY} ON organisations", f"dropped {DIRECTORY_POLICY}")
    run.report()
