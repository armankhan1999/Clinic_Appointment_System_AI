"""Row counts and ordered SHA-256 hashes of the Phase 1 tables (data LLD 4.3).

Shared by tenant revision 0004 (fingerprint before and after, refuse on any difference), the rollback
proof around revisions 0004-0006 (scripts/rollback_proof.py: F0, F1, F2; 0005 and 0006 change keys only,
so they take no fingerprint themselves), the Paris-to-Mumbai move script (data LLD 4.8, P1-S08-AC2) and the
move of a tenant to a dedicated cluster (data LLD 2.7). Importable as `fingerprint`: alembic.ini prepends
this folder for the tenant history, and pytest and mypy list it in pyproject.toml.

- The column lists are frozen copies of Phase 1 (0001_baseline.py, 0003_login_failures.py), so a column
  added by a later revision never changes a hash. They include each primary key and updated_at.
- Session settings that change the text form of a value are fixed for the call (transaction-local) and
  restored afterwards, so two clusters hash the same rows to the same value.
- Above RANGE_THRESHOLD_ROWS rows a table is hashed in ranges of RANGE_SIZE keys and the range hashes are
  hashed again, so no single aggregate grows without bound.
- Results hold counts and hashes only, never a row value; SQL text holds only quoted identifiers from the
  frozen list and a checked schema name.

Runs inside the caller's transaction on a synchronous SQLAlchemy connection (Alembic's op.get_bind(), or
AsyncConnection.run_sync).
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Final, Literal, TypedDict

from sqlalchemy import Connection, text

# Used with fullmatch: `$` with match would accept a trailing newline.
_IDENTIFIER: Final = re.compile(r"[a-z_][a-z0-9_]{0,62}")

RANGE_THRESHOLD_ROWS: Final = 1_000_000
RANGE_SIZE: Final = 100_000

# Every setting that changes the text form of a Phase 1 column type (timestamptz, date, time, interval,
# bytea). Phase 1 has no floating-point, money or interval columns; IntervalStyle is fixed as the LLD says.
FIXED_SETTINGS: Final = (
    ("TimeZone", "UTC"),
    ("DateStyle", "ISO, YMD"),
    ("IntervalStyle", "postgres"),
    ("bytea_output", "hex"),
)


@dataclass(frozen=True)
class TableSpec:
    key: str
    columns: tuple[str, ...]


@dataclass(frozen=True)
class TableFingerprint:
    table: str
    row_count: int
    row_hash: str
    method: Literal["whole", "ranged"]


PHASE1_TABLES: Final[Mapping[str, TableSpec]] = {
    "staff_users": TableSpec("id", (
        "id", "username", "display_name", "password_hash", "role", "active", "failed_attempts",
        "first_failed_at", "locked_until", "last_login_at", "created_at", "updated_at",
    )),
    "staff_sessions": TableSpec("id", (
        "id", "staff_user_id", "token_hash", "created_at", "expires_at", "last_seen_at", "revoked_at",
    )),
    "clinic_settings": TableSpec("id", (
        "id", "clinic_name", "phone", "address", "staff_hours_text", "timezone", "emergency_number",
        "emergency_phrases", "cutoff_minutes", "booking_window_days", "max_upcoming_per_patient",
        "max_per_doctor_per_day", "morning_end", "afternoon_end", "updated_by", "updated_at",
    )),
    "doctors": TableSpec("id", ("id", "name", "specialty", "active", "created_at", "updated_at")),
    "doctor_schedules": TableSpec("id", (
        "id", "doctor_id", "weekday", "start_time", "end_time", "slot_minutes", "created_at", "updated_at",
    )),
    "doctor_leaves": TableSpec("id", ("id", "doctor_id", "leave_date", "reason", "created_by", "created_at")),
    "patients": TableSpec("id", (
        "id", "telegram_user_id", "phone", "full_name", "consent_at", "consent_source", "registered_via",
        "created_at", "updated_at", "deleted_at",
    )),
    "appointments": TableSpec("id", (
        "id", "ref", "patient_id", "doctor_id", "start_time", "end_time", "status", "source",
        "rescheduled_from", "cancelled_at", "cancelled_by_kind", "cancel_reason", "patient_confirmed_at",
        "staff_attention_reason", "staff_attention_at", "created_by_staff_id", "attendance_marked_by",
        "attendance_marked_at", "created_at", "updated_at",
    )),
    "reminders": TableSpec("id", (
        "id", "appointment_id", "type", "status", "attempts", "last_error", "claimed_at", "sent_at",
        "created_at",
    )),
    "notifications": TableSpec("id", (
        "id", "appointment_id", "patient_id", "kind", "reason", "status", "attempts", "next_attempt_at",
        "last_error", "created_at", "sent_at",
    )),
    "handoff_tickets": TableSpec("id", (
        "id", "patient_id", "reason", "status", "created_at", "resolved_by", "resolved_at",
    )),
    "emergency_alerts": TableSpec("id", (
        "id", "patient_id", "telegram_user_id", "created_at", "acknowledged_by", "acknowledged_at",
    )),
    "clinic_info": TableSpec("id", (
        "id", "topic", "aliases", "answer", "updated_by", "created_at", "updated_at",
    )),
    "audit_log": TableSpec("id", (
        "id", "ts", "actor_type", "actor_id", "patient_id", "action", "args_json", "result", "latency_ms",
        "request_id",
    )),
    "login_failures": TableSpec("username_hash", (
        "username_hash", "failed_attempts", "first_failed_at", "locked_until", "updated_at",
    )),
}  # fmt: skip


def _quoted(name: str) -> str:
    if not _IDENTIFIER.fullmatch(name):
        raise ValueError(f"unsafe identifier {name!r}")
    return f'"{name}"'


def _row_and_source(schema: str, table: str, spec: TableSpec) -> tuple[str, str, str]:
    row = "ROW(" + ", ".join(_quoted(column) for column in spec.columns) + ")::text"
    return row, _quoted(spec.key), f"{_quoted(schema)}.{_quoted(table)}"


def whole_table_sql(schema: str, table: str, spec: TableSpec) -> str:
    row, key, source = _row_and_source(schema, table, spec)
    return (
        "SELECT count(*) AS row_count, "  # noqa: S608  # identifiers checked and quoted; no values
        f"encode(sha256(convert_to(coalesce(string_agg({row}, E'\\n' ORDER BY {key}), ''), 'UTF8')), 'hex') "
        f"AS row_hash FROM {source}"
    )


def ranged_table_sql(schema: str, table: str, spec: TableSpec) -> str:
    row, key, source = _row_and_source(schema, table, spec)
    numbered = (
        f"SELECT {row} AS row_text, {key} AS sort_key, "  # noqa: S608  # identifiers checked and quoted
        f"(row_number() OVER (ORDER BY {key}) - 1) / :range_size AS range_no FROM {source}"
    )
    ranges = (
        "SELECT range_no, count(*) AS n, "  # noqa: S608  # built from the checked query above
        "sha256(convert_to(string_agg(row_text, E'\\n' ORDER BY sort_key), 'UTF8')) AS range_hash "
        f"FROM ({numbered}) AS numbered GROUP BY range_no"
    )
    return (
        "SELECT coalesce(sum(n), 0)::bigint AS row_count, "  # noqa: S608  # built from the checked query
        "encode(sha256(coalesce(string_agg(range_hash, ''::bytea ORDER BY range_no), ''::bytea)), 'hex') "
        f"AS row_hash FROM ({ranges}) AS ranges"
    )


def _set(conn: Connection, values: Mapping[str, str]) -> None:
    names = list(values)
    calls = ", ".join(f"set_config(:n{i}, :v{i}, true)" for i in range(len(names)))
    params = {f"n{i}": name for i, name in enumerate(names)} | {
        f"v{i}": values[name] for i, name in enumerate(names)
    }
    conn.execute(text(f"SELECT {calls}"), params)


def _current(conn: Connection) -> dict[str, str]:
    names = [name for name, _ in FIXED_SETTINGS]
    calls = ", ".join(f"current_setting(:n{i})" for i in range(len(names)))
    row = conn.execute(text(f"SELECT {calls}"), {f"n{i}": name for i, name in enumerate(names)}).one()
    return dict(zip(names, (str(value) for value in row), strict=True))


def _fingerprint(
    conn: Connection, schema: str, table: str, spec: TableSpec, range_threshold: int, range_size: int
) -> TableFingerprint:
    source = f"{_quoted(schema)}.{_quoted(table)}"
    count = conn.execute(text(f"SELECT count(*) FROM {source}")).scalar_one()  # noqa: S608  # quoted names
    if count >= range_threshold:
        row = conn.execute(text(ranged_table_sql(schema, table, spec)), {"range_size": range_size}).one()
        return TableFingerprint(table, int(row.row_count), str(row.row_hash), "ranged")
    row = conn.execute(text(whole_table_sql(schema, table, spec))).one()
    return TableFingerprint(table, int(row.row_count), str(row.row_hash), "whole")


def fingerprint_tables(
    conn: Connection,
    schema: str,
    tables: Mapping[str, TableSpec] = PHASE1_TABLES,
    *,
    range_threshold: int = RANGE_THRESHOLD_ROWS,
    range_size: int = RANGE_SIZE,
) -> dict[str, TableFingerprint]:
    """Fingerprint each table in `schema`. Reads every row, so run it as the table owner or with the tenant
    context set: under FORCE row-level security a role sees only the rows its policies allow."""
    if range_size < 1 or range_threshold < 1:
        raise ValueError("range_size and range_threshold must be positive")
    original = _current(conn)
    _set(conn, dict(FIXED_SETTINGS))
    result = {
        table: _fingerprint(conn, schema, table, spec, range_threshold, range_size)
        for table, spec in tables.items()
    }
    _set(conn, original)
    return result


def differences(before: Mapping[str, TableFingerprint], after: Mapping[str, TableFingerprint]) -> list[str]:
    """Tables whose count or hash differ, or that exist on one side only, in name order."""
    names = set(before) | set(after)
    return sorted(
        name
        for name in names
        if name not in before
        or name not in after
        or (before[name].row_count, before[name].row_hash) != (after[name].row_count, after[name].row_hash)
    )


def other_tenant_sql(schema: str, table: str) -> str:
    return (
        "SELECT count(*) FILTER (WHERE tenant_id IS DISTINCT FROM CAST(:tenant_id AS uuid)) "  # noqa: S608
        f"FROM {_quoted(schema)}.{_quoted(table)}"  # identifiers checked and quoted; the tenant is bound
    )


def other_tenant_rows(conn: Connection, schema: str, tenant_id: str, tables: Iterable[str]) -> dict[str, int]:
    """Rows per table whose tenant_id is not `tenant_id` (a NULL counts). Like fingerprint_tables, it reads
    every row, so it means something only for a role that sees them all: the owner before FORCE (revision
    0009)."""
    return {
        table: int(conn.execute(text(other_tenant_sql(schema, table)), {"tenant_id": tenant_id}).scalar_one())
        for table in tables
    }


class TableCheck(TypedDict):
    table: str
    rows_before: int | None
    rows_after: int | None
    hash_before: str | None
    hash_after: str | None
    other_tenant_rows: int | None


class VerificationReport(TypedDict):
    report: Literal["phase1_fingerprint"]
    revision: str
    step: Literal["upgrade", "downgrade"]
    schema: str
    ok: bool
    changed_tables: list[str]
    other_tenant_tables: list[str]
    check_ms: int
    tables: list[TableCheck]


def verification_report(
    revision: str,
    step: Literal["upgrade", "downgrade"],
    schema: str,
    before: Mapping[str, TableFingerprint],
    after: Mapping[str, TableFingerprint],
    other_tenants: Mapping[str, int],
    check_ms: int,
) -> VerificationReport:
    """The before/after comparison a revision prints as one JSON line (data LLD 4.3): counts, hashes and
    other-tenant counts only, never a row value (rule M-14). `ok` is false when any table's count or hash
    changed, or any row reads another tenant."""
    changed = differences(before, after)
    foreign = sorted(name for name, count in other_tenants.items() if count)
    tables: list[TableCheck] = [
        {
            "table": name,
            "rows_before": before[name].row_count if name in before else None,
            "rows_after": after[name].row_count if name in after else None,
            "hash_before": before[name].row_hash if name in before else None,
            "hash_after": after[name].row_hash if name in after else None,
            "other_tenant_rows": other_tenants.get(name),
        }
        for name in sorted(set(before) | set(after))
    ]
    return {
        "report": "phase1_fingerprint",
        "revision": revision,
        "step": step,
        "schema": schema,
        "ok": not changed and not foreign,
        "changed_tables": changed,
        "other_tenant_tables": foreign,
        "check_ms": check_ms,
        "tables": tables,
    }
