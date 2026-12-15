"""Tenant keys: (tenant_id, id) keys, tenant_id NOT NULL and per-tenant natural keys (P2-S04-T02;
data LLD 1.2, 2.8, 4.1 rules M-2, M-3, M-4, M-6, M-10, M-12, 4.3, 4.4).

Expand revision for release R0.1, run as clinic_migrator with search_path set to the tenant schema (env.py).
All of it runs outside a transaction (rule M-4), one statement at a time, so no lock lives longer than the
statement that took it. Each step reads the catalog first, so a run interrupted anywhere is simply run again;
the version is stamped only after the last step (rule M-2).

1. Refuse, printing counts, if a Phase 1 row has no tenant_id (none can: 0004's constant default).
2. Under lock_timeout = '10min', build CONCURRENTLY (rule M-4; a valid index of the name is kept, an invalid
   one dropped and rebuilt): uq_<table>_tenant_id_id (tenant_id, id) on the 14 Phase 1 tables with an id
   (login_failures is keyed by username_hash, section 3.3); the per-tenant keys of section 4.4; and stand-ins
   for the two keys whose names code maps (rule M-10, services/booking.py and services/admin.py).
3. Under lock_timeout = '3s' (rule M-3), metadata-only statements:
   - attach each uq_<table>_tenant_id_id as a UNIQUE constraint (USING INDEX);
   - tenant_id NOT NULL by the CHECK route (rule M-6): CHECK NOT VALID, VALIDATE (SHARE UPDATE EXCLUSIVE),
     SET NOT NULL, which skips its scan because the CHECK proves it, and drop the CHECK;
   - swap each stand-in in under the Phase 1 name in one statement, so the name never disappears:
     ux_appt_doctor_start_booked (tenant_id, doctor_id, start_time) WHERE status = 'booked' by two index
     renames (SHARE UPDATE EXCLUSIVE), uq_clinic_info_topic (tenant_id, topic) by DROP and ADD CONSTRAINT
     ... USING INDEX;
   - drop the global keys: uq_patients_phone, uq_patients_telegram_user_id and uq_appointments_ref
     (constraints), ux_staff_users_username_lower and the old double-booking index (CONCURRENTLY).

Downgrade (section 4.3): refuses, printing counts only, while two tenants share a value of a Phase 1 global
key, because the global key cannot be rebuilt over them (rule M-12); no flag overrides that. Otherwise the
same steps in reverse: global keys rebuilt concurrently and attached, both names swapped back to the Phase 1
shape, per-tenant keys dropped, NOT NULL dropped, the (tenant_id, id) constraints dropped. No row is written,
so the Phase 1 fingerprints cannot change (scripts/rollback_proof.py checks it per table).

Revision ID: 0005
Revises: 0004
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

from fingerprint import PHASE1_TABLES

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
PHASE = "expand"

LOCK_TIMEOUT = "3s"
INDEX_LOCK_TIMEOUT = "10min"
_IDENTIFIER = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")

# Data LLD 4.3: (tenant_id, id) on each Phase 1 table with an id: the target of 0006's composite foreign keys.
KEYED_TABLES = tuple(table for table in PHASE1_TABLES if table != "login_failures")
# Section 4.4: (name, table, key) of the per-tenant keys, and of the Phase 1 global keys they replace
# (0001_baseline.py:66, :168-169, :203).
TENANT_KEYS = (
    ("ux_patients_tenant_phone", "patients", "(tenant_id, phone) WHERE phone IS NOT NULL"),
    (
        "ux_patients_tenant_telegram",
        "patients",
        "(tenant_id, telegram_user_id) WHERE telegram_user_id IS NOT NULL",
    ),
    ("ux_appointments_tenant_ref", "appointments", "(tenant_id, ref)"),
    ("ux_staff_users_tenant_username", "staff_users", "(tenant_id, lower(username))"),
)
GLOBAL_CONSTRAINTS = (
    ("uq_patients_phone", "patients", "(phone)"),
    ("uq_patients_telegram_user_id", "patients", "(telegram_user_id)"),
    ("uq_appointments_ref", "appointments", "(ref)"),
)
GLOBAL_INDEXES = (("ux_staff_users_username_lower", "staff_users", "(lower(username))"),)
# Counted before the downgrade: a value two tenants hold blocks the global key (rule M-12). The double-booking
# key needs no count: ex_appt_no_overlap (0001_baseline.py:221-223), global in every revision, already allows
# one booked appointment per doctor and time across all tenants.
SHARED_VALUES = {
    "patients.phone": "SELECT phone FROM patients WHERE phone IS NOT NULL GROUP BY phone",
    "patients.telegram_user_id": (
        "SELECT telegram_user_id FROM patients WHERE telegram_user_id IS NOT NULL GROUP BY telegram_user_id"
    ),
    "appointments.ref": "SELECT ref FROM appointments GROUP BY ref",
    "staff_users.lower(username)": "SELECT lower(username) FROM staff_users GROUP BY lower(username)",
    "clinic_info.topic": "SELECT topic FROM clinic_info GROUP BY topic",
}


@dataclass(frozen=True)
class SwappedKey:
    """A key that keeps its Phase 1 name, because code turns that name into a conflict (rule M-10)."""

    name: str
    table: str
    is_constraint: bool
    tenant_shape: str
    phase1_shape: str


SWAPPED_KEYS = (
    SwappedKey(
        "ux_appt_doctor_start_booked", "appointments", False,
        "(tenant_id, doctor_id, start_time) WHERE status = 'booked'",
        "(doctor_id, start_time) WHERE status = 'booked'",
    ),
    SwappedKey("uq_clinic_info_topic", "clinic_info", True, "(tenant_id, topic)", "(topic)"),
)  # fmt: skip
# Stand-in suffixes: _t has the tenant shape, _p the Phase 1 shape.
TENANT_SUFFIX, PHASE1_SUFFIX = "_t", "_p"


@dataclass(frozen=True)
class IndexState:
    valid: bool
    leading_column: str | None  # None for an expression


def _check_names(schema: str) -> None:
    names = [schema, *PHASE1_TABLES]
    names += [name for name, _, _ in (*TENANT_KEYS, *GLOBAL_CONSTRAINTS, *GLOBAL_INDEXES)]
    names += [key.name + suffix for key in SWAPPED_KEYS for suffix in (TENANT_SUFFIX, PHASE1_SUFFIX)]
    for name in names:
        if not _IDENTIFIER.match(name):
            raise ValueError(f"unsafe identifier {name!r}")


def _schema() -> str:
    config = op.get_context().config
    if config is None:
        raise RuntimeError("run migrations through the Alembic command line (env.py sets the target)")
    schema: str = config.attributes["schema"]
    _check_names(schema)
    return schema


class _Run:
    """One run of the revision: catalog reads, the statements it issued and a report of names only (M-14)."""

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

    def lock_timeout(self, value: str) -> None:
        # Session level: SET LOCAL has no effect outside a transaction block.
        op.execute(f"SET lock_timeout = '{value}'")

    def indexes(self) -> dict[str, IndexState]:
        rows = self.bind.execute(
            text(
                "SELECT c.relname, i.indisvalid, a.attname FROM pg_index i "
                "JOIN pg_class c ON c.oid = i.indexrelid JOIN pg_namespace n ON n.oid = c.relnamespace "
                "LEFT JOIN pg_attribute a ON a.attrelid = i.indrelid AND a.attnum = i.indkey[0] "
                "WHERE n.nspname = :schema"
            ),
            {"schema": self.schema},
        )
        return {row.relname: IndexState(row.indisvalid, row.attname) for row in rows}

    def constraints(self) -> dict[str, bool]:
        """Constraint name -> validated."""
        rows = self.bind.execute(
            text(
                "SELECT c.conname, c.convalidated FROM pg_constraint c "
                "JOIN pg_namespace n ON n.oid = c.connamespace WHERE n.nspname = :schema"
            ),
            {"schema": self.schema},
        )
        return {row.conname: row.convalidated for row in rows}

    def tenant_id_nullable(self) -> dict[str, bool]:
        rows = self.bind.execute(
            text(
                "SELECT c.relname, NOT a.attnotnull AS nullable FROM pg_attribute a "
                "JOIN pg_class c ON c.oid = a.attrelid JOIN pg_namespace n ON n.oid = c.relnamespace "
                "WHERE n.nspname = :schema AND a.attname = 'tenant_id' AND NOT a.attisdropped "
                "AND c.relname = ANY(:tables)"
            ),
            {"schema": self.schema, "tables": list(PHASE1_TABLES)},
        )
        return {row.relname: row.nullable for row in rows}

    def build_index(self, name: str, table: str, key: str) -> None:
        """Rule M-4: keep a valid index of this name, drop and rebuild an invalid one."""
        state = self.indexes().get(name)
        if state is not None and state.valid:
            return
        if state is not None:
            self.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {name}", f"dropped invalid {name}")
        self.execute(f"CREATE UNIQUE INDEX CONCURRENTLY {name} ON {table} {key}", f"built {name}")

    def drop_index(self, name: str) -> None:
        if name in self.indexes():
            self.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {name}", f"dropped {name}")

    def swap(self, key: SwappedKey, *, to_tenant: bool) -> None:
        """Build the stand-in, then put it under the key's name in one statement; drop what it replaced."""
        new, old = (TENANT_SUFFIX, PHASE1_SUFFIX) if to_tenant else (PHASE1_SUFFIX, TENANT_SUFFIX)
        stand_in, replaced = key.name + new, key.name + old
        current = self.indexes().get(key.name)
        if current is None or (current.leading_column == "tenant_id") != to_tenant:
            self.lock_timeout(INDEX_LOCK_TIMEOUT)
            self.build_index(stand_in, key.table, key.tenant_shape if to_tenant else key.phase1_shape)
            self.lock_timeout(LOCK_TIMEOUT)
            if key.is_constraint:
                self.execute(
                    f"ALTER TABLE {key.table} DROP CONSTRAINT IF EXISTS {key.name}, "
                    f"ADD CONSTRAINT {key.name} UNIQUE USING INDEX {stand_in}",
                    f"swapped {key.name}",
                )
            else:
                rename_current = (
                    f"ALTER INDEX {key.name} RENAME TO {replaced}; " if current is not None else ""
                )
                self.execute(
                    f"DO $$ BEGIN {rename_current}ALTER INDEX {stand_in} RENAME TO {key.name}; END $$",
                    f"swapped {key.name}",
                )
        # The index swapped out, or a stand-in an interrupted run in the other direction left behind.
        self.lock_timeout(INDEX_LOCK_TIMEOUT)
        for leftover in (stand_in, replaced):
            self.drop_index(leftover)
        self.lock_timeout(LOCK_TIMEOUT)

    def report(self) -> None:
        elapsed_ms = round((time.monotonic() - self.started) * 1000)
        report = {
            "report": "tenant_keys", "revision": revision, "step": self.step, "schema": self.schema,
            "statements": self.done, "elapsed_ms": elapsed_ms,
        }  # fmt: skip
        print(json.dumps(report), flush=True)


def _refuse_missing_tenant(run: _Run) -> None:
    counts = " UNION ALL ".join(
        f"SELECT '{table}' AS table_name, count(*) FILTER (WHERE tenant_id IS NULL) AS missing FROM {table}"  # noqa: S608
        for table in PHASE1_TABLES
    )
    missing = {row.table_name: row.missing for row in run.bind.execute(text(counts)) if row.missing}
    if missing:
        raise RuntimeError(f"0005 upgrade refused: rows without tenant_id {missing}; nothing was changed.")


def _set_tenant_id_not_null(run: _Run) -> None:
    """Rule M-6, each statement its own short transaction."""
    nullable = [table for table, is_nullable in run.tenant_id_nullable().items() if is_nullable]
    checks = {table: f"ck_{table}_tenant_id_not_null" for table in PHASE1_TABLES}
    existing = run.constraints()
    for table in nullable:
        if checks[table] not in existing:
            run.execute(
                f"ALTER TABLE {table} ADD CONSTRAINT {checks[table]} CHECK (tenant_id IS NOT NULL) NOT VALID",
                f"added {checks[table]}",
            )
    existing = run.constraints()
    for table in nullable:
        if not existing[checks[table]]:
            run.execute(
                f"ALTER TABLE {table} VALIDATE CONSTRAINT {checks[table]}", f"validated {checks[table]}"
            )
    for table in nullable:
        run.execute(
            f"ALTER TABLE {table} ALTER COLUMN tenant_id SET NOT NULL", f"set {table}.tenant_id not null"
        )
    existing = run.constraints()
    for table in PHASE1_TABLES:
        if checks[table] in existing:
            run.execute(f"ALTER TABLE {table} DROP CONSTRAINT {checks[table]}", f"dropped {checks[table]}")


def upgrade() -> None:
    run = _Run("upgrade", _schema())
    with op.get_context().autocommit_block():
        _refuse_missing_tenant(run)

        run.lock_timeout(INDEX_LOCK_TIMEOUT)
        for table in KEYED_TABLES:
            run.build_index(f"uq_{table}_tenant_id_id", table, "(tenant_id, id)")
        for name, table, key in TENANT_KEYS:
            run.build_index(name, table, key)

        run.lock_timeout(LOCK_TIMEOUT)
        existing = run.constraints()
        for table in KEYED_TABLES:
            name = f"uq_{table}_tenant_id_id"
            if name not in existing:
                run.execute(
                    f"ALTER TABLE {table} ADD CONSTRAINT {name} UNIQUE USING INDEX {name}", f"attached {name}"
                )
        _set_tenant_id_not_null(run)
        for swapped in SWAPPED_KEYS:
            run.swap(swapped, to_tenant=True)

        existing = run.constraints()
        for name, table, _ in GLOBAL_CONSTRAINTS:
            if name in existing:
                run.execute(f"ALTER TABLE {table} DROP CONSTRAINT {name}", f"dropped {name}")
        run.lock_timeout(INDEX_LOCK_TIMEOUT)
        for name, _, _ in GLOBAL_INDEXES:
            run.drop_index(name)
        run.lock_timeout(LOCK_TIMEOUT)
    run.report()


def _refuse_shared_values(run: _Run) -> None:
    """Rule M-12: within a tenant the per-tenant key forbids a repeat, so a repeated value is two tenants'."""
    shared: dict[str, int] = {}
    for key, query in SHARED_VALUES.items():
        repeated = f"SELECT count(*) FROM ({query} HAVING count(*) > 1) AS shared"  # noqa: S608  # constants
        if count := run.bind.execute(text(repeated)).scalar_one():
            shared[key] = count
    if shared:
        raise RuntimeError(
            f"0005 downgrade refused: values shared by two or more tenants {shared}. The Phase 1 global keys "
            "cannot be rebuilt over them (data LLD 4.1 rule M-12); nothing was changed."
        )


def downgrade() -> None:
    run = _Run("downgrade", _schema())
    with op.get_context().autocommit_block():
        _refuse_shared_values(run)

        run.lock_timeout(INDEX_LOCK_TIMEOUT)
        for name, table, key in (*GLOBAL_CONSTRAINTS, *GLOBAL_INDEXES):
            run.build_index(name, table, key)
        run.lock_timeout(LOCK_TIMEOUT)
        existing = run.constraints()
        for name, table, _ in GLOBAL_CONSTRAINTS:
            if name not in existing:
                run.execute(
                    f"ALTER TABLE {table} ADD CONSTRAINT {name} UNIQUE USING INDEX {name}", f"attached {name}"
                )
        for swapped in SWAPPED_KEYS:
            run.swap(swapped, to_tenant=False)

        run.lock_timeout(INDEX_LOCK_TIMEOUT)
        for name, _, _ in TENANT_KEYS:
            run.drop_index(name)
        run.lock_timeout(LOCK_TIMEOUT)
        for table, is_nullable in run.tenant_id_nullable().items():
            if not is_nullable:
                run.execute(
                    f"ALTER TABLE {table} ALTER COLUMN tenant_id DROP NOT NULL", f"dropped {table} not null"
                )
        existing = run.constraints()
        for table in KEYED_TABLES:
            name = f"uq_{table}_tenant_id_id"
            if name in existing:
                run.execute(f"ALTER TABLE {table} DROP CONSTRAINT {name}", f"dropped {name}")
    run.report()
