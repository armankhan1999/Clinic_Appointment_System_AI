"""Check the platform schema against its column allow-list: no patient data outside the tenant schema.

    uv run python scripts/lint_platform_schema.py --schema-set dev     # after the platform migrations
    uv run python scripts/lint_platform_schema.py --schema-set test

P2-S01-AC5 and control CTL-42: the platform schema lives on the shared cluster for every tenant and must
hold no patient data (names, phone numbers, dates of birth and other identifiers). Fails (exit 1) when a
platform table or view has a column that migrations/platform/column_allowlist.toml does not list, when a
column whose name looks like patient data has no reviewed reason in that file, or when the file lists a
column the schema does not have. Prints table and column names only. Runs as clinic_migrator.
"""

from __future__ import annotations

import argparse
import asyncio
import re
import sys
import tomllib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from clinic.config import DbTarget, SchemaSet, get_settings
from clinic.db.session import make_engine

ALLOWLIST_PATH = Path(__file__).resolve().parents[1] / "migrations" / "platform" / "column_allowlist.toml"
_IDENTIFIER = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")

# Column-name words that mean patient (or other personal) data, checked word by word ("_"-separated) in
# this order. A match is allowed only with a reviewed reason in the allow-list.
PATIENT_DATA_WORDS: tuple[tuple[str, frozenset[str]], ...] = (
    ("name", frozenset({"name", "names", "fullname", "firstname", "lastname", "surname", "forename"})),
    ("phone number", frozenset({"phone", "phones", "mobile", "msisdn", "telephone", "tel", "cellphone"})),
    ("date of birth", frozenset({"dob", "birth", "birthdate", "birthday", "age"})),
    ("email address", frozenset({"email", "emails", "mail"})),
    ("postal address", frozenset({"address", "addresses", "pincode", "postcode", "zipcode", "zip"})),
    ("government identity number", frozenset({"aadhaar", "aadhar", "abha", "pan", "passport", "voter"})),
    ("patient reference", frozenset({"patient", "patients"})),
)


class AllowlistError(ValueError):
    """The allow-list file is malformed."""


@dataclass(frozen=True)
class Allowlist:
    tables: Mapping[str, frozenset[str]]
    # "table.column" -> why the column is not patient data
    reviewed: Mapping[str, str]


def _identifier(name: object) -> str:
    if not isinstance(name, str) or not _IDENTIFIER.match(name):
        raise AllowlistError(f"unsafe identifier {name!r}")
    return name


def load_allowlist(path: Path) -> Allowlist:
    with path.open("rb") as handle:
        document = tomllib.load(handle)
    raw_tables = document.get("tables")
    if not isinstance(raw_tables, dict):
        raise AllowlistError(f"{path.name} must have a [tables] section")
    tables: dict[str, frozenset[str]] = {}
    for table, columns in raw_tables.items():
        if not isinstance(columns, list):
            raise AllowlistError(f"tables.{table} must be a list of column names")
        tables[_identifier(table)] = frozenset(_identifier(column) for column in columns)
    reviewed: dict[str, str] = {}
    for key, reason in document.get("reviewed", {}).items():
        table, _, column = key.partition(".")
        if not isinstance(reason, str) or not reason.strip():
            raise AllowlistError(f"reviewed.{key} needs a reason")
        if column not in tables.get(table, frozenset()):
            raise AllowlistError(f"reviewed.{key} is not in [tables]")
        reviewed[key] = reason
    return Allowlist(tables, reviewed)


def patient_data_kind(column: str) -> str | None:
    words = set(column.split("_"))
    for kind, markers in PATIENT_DATA_WORDS:
        if words & markers:
            return kind
    return None


def lint(columns: Mapping[str, Sequence[str]], allowlist: Allowlist) -> list[str]:
    """Findings for the schema's columns (table -> column names), in table and column order."""
    in_schema = {(table, column) for table, names in columns.items() for column in names}
    listed = {(table, column) for table, names in allowlist.tables.items() for column in names}
    findings: list[str] = []
    for table, column in sorted(in_schema | listed):
        where = f"{table}.{column}"
        if (table, column) not in in_schema:
            findings.append(
                f"{where}: in the allow-list but not in the schema (run the migrations, or remove it)"
            )
            continue
        if (table, column) not in listed:
            findings.append(f"{where}: not in the column allow-list")
        kind = patient_data_kind(column)
        if kind is not None and where not in allowlist.reviewed:
            findings.append(f"{where}: looks like patient data ({kind}) and has no reviewed reason")
    return findings


async def fetch_columns(conn: AsyncConnection, schema: str) -> dict[str, list[str]]:
    """Columns of every table, view and materialized view in `schema` (a partition counts as its parent)."""
    rows = await conn.execute(
        text(
            "select c.relname, a.attname from pg_class c "
            "join pg_namespace n on n.oid = c.relnamespace "
            "join pg_attribute a on a.attrelid = c.oid "
            "where n.nspname = :schema and c.relkind in ('r', 'p', 'v', 'm', 'f') and not c.relispartition "
            "and c.relname <> 'alembic_version' and a.attnum > 0 and not a.attisdropped "
            "order by c.relname, a.attnum"
        ),
        {"schema": schema},
    )
    columns: dict[str, list[str]] = {}
    for table, column in rows:
        columns.setdefault(table, []).append(column)
    return columns


async def _main(schema_set_name: str, allowlist_path: Path) -> int:
    try:
        allowlist = load_allowlist(allowlist_path)
    except (AllowlistError, tomllib.TOMLDecodeError) as exc:
        print(f"allow-list error: {exc}", file=sys.stderr)
        return 2
    settings = get_settings()
    schema = SchemaSet.named(settings, schema_set_name).platform_schema
    engine = make_engine(DbTarget.migrator(settings, schema), settings, null_pool=True)
    try:
        async with engine.connect() as conn:
            columns = await fetch_columns(conn, schema)
    finally:
        await engine.dispose()
    findings = lint(columns, allowlist)
    for finding in findings:
        print(f"{schema}.{finding}", file=sys.stderr)
    count = sum(len(names) for names in columns.values())
    print(f"platform schema lint: {schema}: {len(columns)} tables, {count} columns, {len(findings)} findings")
    return 1 if findings else 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--schema-set", choices=("dev", "test"), default="dev")
    parser.add_argument("--allowlist", type=Path, default=ALLOWLIST_PATH)
    args = parser.parse_args()
    sys.exit(asyncio.run(_main(args.schema_set, args.allowlist)))
