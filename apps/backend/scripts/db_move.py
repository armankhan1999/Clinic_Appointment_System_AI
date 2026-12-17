"""Fingerprint a clinic schema before and after a database move and compare the two (data LLD 4.8, M3, M6).

    uv run python scripts/db_move.py fingerprint --env-file ../../.env.paris --out move-source.json
    uv run python scripts/db_move.py fingerprint --out move-target.json         # the repository .env
    uv run python scripts/db_move.py compare move-source.json move-target.json [--skip staff_sessions ...]

The fingerprint holds the section 4.3 row count and ordered SHA-256 of the frozen Phase 1 columns of the 15
Phase 1 tables, the values of appointment_ref_seq and of audit_log's identity sequence, and the schema's
Alembic version. It runs as clinic_migrator, the table owner, under tenant 1's context, which binds the owner
from revision 0009 on, and refuses a cluster that holds another tenant. It is one read-only repeatable-read
transaction, so every table is read at the same instant. Reports and output hold
names, counts, hashes and sequence values only, never row data. compare exits 1 and names each difference
when anything differs; --skip leaves out tables that were deliberately not moved.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, Literal

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from clinic.config import DbTarget, SchemaSet, Settings
from clinic.db.session import make_engine
from clinic.shared.tenancy import TENANT_1_ID
from fingerprint import PHASE1_TABLES, TableFingerprint, fingerprint_tables

REPORT_FORMAT: Final = 1
REF_SEQUENCE: Final = "appointment_ref_seq"
AUDIT_SEQUENCE: Final = "audit_log.id"
DATABASE_VARIABLE_PREFIXES: Final = ("DB_", "SUPABASE_PROJECT_REF")
# Used with fullmatch: `$` with match would accept a trailing newline.
_IDENTIFIER = re.compile(r"[a-z_][a-z0-9_]{0,62}")
_METHODS: Final[tuple[Literal["whole", "ranged"], ...]] = ("whole", "ranged")

_SEQUENCE_VALUES = text(
    "SELECT"
    " (SELECT last_value FROM pg_sequences WHERE schemaname = :schema AND sequencename = :ref_sequence),"
    " (SELECT s.last_value FROM pg_sequences s"
    "   WHERE format('%I.%I', s.schemaname, s.sequencename)"
    "       = pg_get_serial_sequence(format('%I.%I', CAST(:schema AS text), 'audit_log'), 'id'))"
)


class ReportError(ValueError):
    """A fingerprint report, a --skip name or a schema that cannot be used."""


@dataclass(frozen=True)
class MoveFingerprint:
    schema: str
    alembic_version: str
    # Last value handed out; None for a sequence that has never been used.
    sequences: Mapping[str, int | None]
    tables: Mapping[str, TableFingerprint]

    def to_json(self) -> dict[str, Any]:
        return {
            "format": REPORT_FORMAT,
            "schema": self.schema,
            "alembic_version": self.alembic_version,
            "sequences": dict(self.sequences),
            "tables": {
                name: {"rows": table.row_count, "hash": table.row_hash, "method": table.method}
                for name, table in sorted(self.tables.items())
            },
        }

    @classmethod
    def from_json(cls, document: Mapping[str, Any]) -> MoveFingerprint:
        if document.get("format") != REPORT_FORMAT:
            raise ReportError(f"report format {document.get('format')} is not {REPORT_FORMAT}")
        schema = document.get("schema")
        if not isinstance(schema, str) or not _IDENTIFIER.fullmatch(schema):
            raise ReportError("unsafe schema name in the report")
        tables = document.get("tables")
        if not isinstance(tables, dict) or set(tables) != set(PHASE1_TABLES):
            raise ReportError("the report's tables differ from the Phase 1 list")
        sequences = document.get("sequences")
        if not isinstance(sequences, dict) or set(sequences) != {REF_SEQUENCE, AUDIT_SEQUENCE}:
            raise ReportError("the report's sequences differ from the expected two")
        return cls(
            schema=schema,
            alembic_version=str(document.get("alembic_version")),
            sequences={name: None if value is None else int(value) for name, value in sequences.items()},
            tables={name: _table(name, entry) for name, entry in tables.items()},
        )


def _table(name: str, entry: Mapping[str, Any]) -> TableFingerprint:
    method = next((known for known in _METHODS if known == entry.get("method")), None)
    if method is None:
        raise ReportError(f"table {name} has an unknown hashing method")
    return TableFingerprint(name, int(entry["rows"]), str(entry["hash"]), method)


def _sequence_value(value: int | None) -> str:
    return "never used" if value is None else str(value)


def compare(
    source: MoveFingerprint, target: MoveFingerprint, skip: frozenset[str] = frozenset()
) -> list[str]:
    """Each difference between two fingerprints as one line of names and numbers; empty when they agree."""
    unknown = sorted(skip - set(PHASE1_TABLES))
    if unknown:
        raise ReportError(f"not a Phase 1 table: {', '.join(unknown)}")
    lines: list[str] = []
    if source.alembic_version != target.alembic_version:
        lines.append(f"alembic version: {source.alembic_version} -> {target.alembic_version}")
    for name in (REF_SEQUENCE, AUDIT_SEQUENCE):
        before, after = source.sequences.get(name), target.sequences.get(name)
        if before != after:
            lines.append(f"sequence {name}: {_sequence_value(before)} -> {_sequence_value(after)}")
    for name in sorted(set(PHASE1_TABLES) - skip):
        before_table, after_table = source.tables[name], target.tables[name]
        if (before_table.row_count, before_table.row_hash) != (after_table.row_count, after_table.row_hash):
            hashes = "hash differs" if before_table.row_hash != after_table.row_hash else "hash equal"
            counts = f"{before_table.row_count} rows -> {after_table.row_count} rows"
            lines.append(f"table {name}: {counts}, {hashes}")
    return lines


async def _read_as_tenant_1(snapshot: AsyncConnection, schema: str) -> None:
    """Set tenant 1's context for the transaction; refuse if another tenant's rows would go unread."""
    await snapshot.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": str(TENANT_1_ID)})
    if await snapshot.scalar(text("SELECT to_regclass(:name) IS NULL"), {"name": f"{schema}.organisations"}):
        return  # before revision 0004 every row is tenant 1's
    others = await snapshot.scalar(
        text(f'SELECT count(*) FROM "{schema}".organisations WHERE tenant_id <> :t'),  # noqa: S608  # checked identifier
        {"t": TENANT_1_ID},
    )
    if others:
        raise ReportError(f"{schema} holds {others} tenant(s) besides tenant 1; their rows would go unread")


async def take_fingerprint(settings: Settings, schema: str) -> MoveFingerprint:
    """Read the fingerprint of `schema` as its owner, in one read-only repeatable-read transaction."""
    if not _IDENTIFIER.fullmatch(schema):
        raise ReportError("unsafe schema name")
    engine = make_engine(DbTarget.migrator(settings, schema), settings, null_pool=True)
    try:
        async with engine.connect() as connection:
            snapshot = await connection.execution_options(
                isolation_level="REPEATABLE READ", postgresql_readonly=True
            )
            version = (
                await snapshot.execute(
                    text(f'SELECT version_num FROM "{schema}".alembic_version')  # noqa: S608  # checked identifier
                )
            ).scalar_one()
            ref_value, audit_value = (
                await snapshot.execute(_SEQUENCE_VALUES, {"schema": schema, "ref_sequence": REF_SEQUENCE})
            ).one()
            await _read_as_tenant_1(snapshot, schema)
            tables = await snapshot.run_sync(lambda sync: fingerprint_tables(sync, schema))
            await snapshot.rollback()
    finally:
        await engine.dispose()
    return MoveFingerprint(
        schema=schema,
        alembic_version=str(version),
        sequences={REF_SEQUENCE: ref_value, AUDIT_SEQUENCE: audit_value},
        tables=tables,
    )


def _read(path: Path) -> MoveFingerprint:
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ReportError(f"cannot read {path.name}: {exc.__class__.__name__}") from exc
    if not isinstance(document, dict):
        raise ReportError(f"{path.name} is not a fingerprint report")
    return MoveFingerprint.from_json(document)


def _fingerprint_command(arguments: argparse.Namespace) -> int:
    if arguments.env_file:
        # Environment variables override the file's values, so the fingerprint would read another database.
        overriding = sorted(
            name for name in os.environ if name.upper().startswith(DATABASE_VARIABLE_PREFIXES)
        )
        if overriding:
            raise ReportError(
                f"{', '.join(overriding)} is set in the environment; unset it to use --env-file"
            )
    settings = Settings(_env_file=arguments.env_file) if arguments.env_file else Settings()
    schema = SchemaSet.named(settings, arguments.schema_set).tenant_schema
    result = asyncio.run(take_fingerprint(settings, schema))
    arguments.out.write_text(json.dumps(result.to_json(), indent=2) + "\n", encoding="utf-8")
    rows = sum(table.row_count for table in result.tables.values())
    print(
        f"fingerprint: {schema} at {result.alembic_version}, {len(result.tables)} tables, {rows} rows,"
        f" {REF_SEQUENCE} {_sequence_value(result.sequences[REF_SEQUENCE])} -> {arguments.out.name}"
    )
    return 0


def _compare_command(arguments: argparse.Namespace) -> int:
    skip = frozenset(arguments.skip)
    lines = compare(_read(arguments.source), _read(arguments.target), skip)
    if skip:
        print(f"not compared: {', '.join(sorted(skip))}")
    if lines:
        print(f"compare: {len(lines)} difference(s)")
        for line in lines:
            print(f"  {line}")
        return 1
    print(f"compare: equal ({len(PHASE1_TABLES) - len(skip)} tables, 2 sequences, alembic version)")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    commands = parser.add_subparsers(dest="command", required=True)

    take = commands.add_parser("fingerprint", help="fingerprint one database's clinic schema")
    take.add_argument("--env-file", type=Path, help="settings file of that database (default: the repo .env)")
    take.add_argument("--schema-set", choices=("dev", "test"), default="dev")
    take.add_argument("--out", type=Path, required=True)
    take.set_defaults(handler=_fingerprint_command)

    check = commands.add_parser("compare", help="compare two fingerprint reports")
    check.add_argument("source", type=Path)
    check.add_argument("target", type=Path)
    check.add_argument("--skip", action="append", default=[], help="a Phase 1 table left out on purpose")
    check.set_defaults(handler=_compare_command)

    arguments = parser.parse_args(argv)
    try:
        result: int = arguments.handler(arguments)
    except ReportError as exc:
        print(f"db_move: {exc}", file=sys.stderr)
        return 2
    return result


if __name__ == "__main__":
    sys.exit(main())
