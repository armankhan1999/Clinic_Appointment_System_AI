"""Prove that release R0.1's schema rolls back with every Phase 1 row intact (data LLD 4.3, P2-S05-AC5).

    uv run python scripts/rollback_proof.py --schema-set test --confirm clinic_test --out proof.json \\
        [--readyz-url http://127.0.0.1:8000/readyz] [--readyz-wait 600]

On a staging copy of the Phase 1 data, at revision 0003: fingerprint F0, upgrade to 0006, fingerprint F1,
downgrade to 0003, fingerprint F2. It requires F0 = F1 = F2 for every Phase 1 table (row count and ordered
hash of the frozen Phase 1 columns, fingerprint.py), F0 = F2 for appointment_ref_seq and audit_log's
identity sequence (db_move.py), and the same schema objects at F2 as at F0 (relations and their grants and
row security, columns, constraints, indexes, triggers, policies, functions, sequences, types). With
--readyz-url it then waits for the Phase 1 application version, which the operator starts against the
rolled-back schema when the script says so, and requires /readyz to answer 200 within its 5 s budget.

It changes the schema twice and leaves it at 0003, so it refuses ENV=production and needs --confirm with the
tenant schema's name. The report holds revisions, counts, hashes, sequence values, timings, schema object
definitions and the revisions' own JSON reports, never row data; on a failed step or a failed snapshot after
a change it keeps only the first line of the error, never its DETAIL, and still writes the report. Keep the
report with the migration run. Exit status: 0 proved, 1 not proved, 2 refused before any change.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Final

from sqlalchemy import text

from clinic.config import DbTarget, SchemaSet, Settings, get_settings
from clinic.db.session import make_engine

BACKEND_DIR: Final = Path(__file__).resolve().parents[1]
# fingerprint.py lives with the tenant history; pytest and mypy list the folder, a script run does not.
sys.path.insert(0, str(BACKEND_DIR / "migrations" / "tenant"))

from db_move import MoveFingerprint, take_fingerprint  # noqa: E402

from fingerprint import PHASE1_TABLES  # noqa: E402

BASE: Final = "0003"
TARGET: Final = "0006"
READYZ_BUDGET_S: Final = 5.0
_ERROR_LINE: Final = re.compile(r"^[A-Za-z_][\w.]*(Error|Exception)\b")

# One line per schema object, definitions only. Every value is formatted in SQL, so "char" columns arrive as
# text; search_path is pg_catalog for the read, so names inside definitions are schema-qualified.
SCHEMA_OBJECTS: Final = text(
    """
    WITH ns AS (SELECT oid, nspacl FROM pg_namespace WHERE nspname = :schema)
    SELECT format('schema acl %s', coalesce(nspacl::text, '')) FROM ns
    UNION ALL
    SELECT format('default acl %s %s %s', pg_get_userbyid(d.defaclrole), d.defaclobjtype, d.defaclacl::text)
      FROM pg_default_acl d JOIN ns ON ns.oid = d.defaclnamespace
    UNION ALL
    SELECT format('relation %s kind=%s rls=%s force=%s acl=%s', c.relname, c.relkind, c.relrowsecurity,
                  c.relforcerowsecurity, coalesce(c.relacl::text, ''))
      FROM pg_class c JOIN ns ON ns.oid = c.relnamespace WHERE c.relkind IN ('r', 'p', 'v', 'm', 'S', 'f')
    UNION ALL
    SELECT format('column %s.%s %s notnull=%s identity=%s generated=%s default=%s', c.relname, a.attname,
                  format_type(a.atttypid, a.atttypmod), a.attnotnull, a.attidentity, a.attgenerated,
                  coalesce(pg_get_expr(d.adbin, d.adrelid), ''))
      FROM pg_attribute a JOIN pg_class c ON c.oid = a.attrelid JOIN ns ON ns.oid = c.relnamespace
      LEFT JOIN pg_attrdef d ON d.adrelid = a.attrelid AND d.adnum = a.attnum
     WHERE c.relkind IN ('r', 'p', 'v', 'm', 'f') AND a.attnum > 0 AND NOT a.attisdropped
    UNION ALL
    SELECT format('constraint %s.%s %s', c.relname, k.conname, pg_get_constraintdef(k.oid))
      FROM pg_constraint k JOIN pg_class c ON c.oid = k.conrelid JOIN ns ON ns.oid = c.relnamespace
    UNION ALL
    SELECT format('index %s valid=%s', pg_get_indexdef(i.indexrelid), i.indisvalid)
      FROM pg_index i JOIN pg_class c ON c.oid = i.indrelid JOIN ns ON ns.oid = c.relnamespace
    UNION ALL
    SELECT format('trigger %s enabled=%s', pg_get_triggerdef(t.oid), t.tgenabled)
      FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid JOIN ns ON ns.oid = c.relnamespace
     WHERE NOT t.tgisinternal
    UNION ALL
    SELECT format('policy %s.%s cmd=%s permissive=%s roles=%s using=%s check=%s', c.relname, p.polname,
                  p.polcmd, p.polpermissive, p.polroles::regrole[]::text,
                  coalesce(pg_get_expr(p.polqual, p.polrelid), ''),
                  coalesce(pg_get_expr(p.polwithcheck, p.polrelid), ''))
      FROM pg_policy p JOIN pg_class c ON c.oid = p.polrelid JOIN ns ON ns.oid = c.relnamespace
    UNION ALL
    SELECT format('function %s(%s) returns %s security_definer=%s config=%s acl=%s source_md5=%s', p.proname,
                  pg_get_function_identity_arguments(p.oid), pg_get_function_result(p.oid), p.prosecdef,
                  coalesce(p.proconfig::text, ''), coalesce(p.proacl::text, ''), md5(coalesce(p.prosrc, '')))
      FROM pg_proc p JOIN ns ON ns.oid = p.pronamespace
    UNION ALL
    SELECT format('sequence %s type=%s increment=%s min=%s max=%s cycle=%s', c.relname,
                  s.seqtypid::regtype, s.seqincrement, s.seqmin, s.seqmax, s.seqcycle)
      FROM pg_sequence s JOIN pg_class c ON c.oid = s.seqrelid JOIN ns ON ns.oid = c.relnamespace
    UNION ALL
    SELECT format('type %s kind=%s', t.typname, t.typtype)
      FROM pg_type t JOIN ns ON ns.oid = t.typnamespace WHERE t.typtype IN ('e', 'd')
    """
)


class RefusedError(RuntimeError):
    """The proof cannot start; nothing was changed."""


@dataclass(frozen=True)
class Step:
    command: str
    ok: bool
    elapsed_ms: int
    reports: list[dict[str, Any]]
    error: str | None


@dataclass(frozen=True)
class Snapshot:
    fingerprint: MoveFingerprint
    schema_objects: frozenset[str]


async def schema_objects(settings: Settings, schema: str) -> frozenset[str]:
    """The schema's object definitions, read as its owner in one read-only transaction."""
    engine = make_engine(DbTarget.migrator(settings, schema), settings, null_pool=True)
    try:
        async with engine.connect() as connection:
            snapshot = await connection.execution_options(postgresql_readonly=True)
            await snapshot.execute(text("SET LOCAL search_path = pg_catalog"))
            rows = (await snapshot.execute(SCHEMA_OBJECTS, {"schema": schema})).scalars().all()
            await snapshot.rollback()
    finally:
        await engine.dispose()
    return frozenset(rows)


def take_snapshot(settings: Settings, schema: str) -> Snapshot:
    return Snapshot(
        asyncio.run(take_fingerprint(settings, schema)), asyncio.run(schema_objects(settings, schema))
    )


def first_line(exc: BaseException) -> str:
    """The error's type and first line: a database error's DETAIL, on a later line, can hold row values."""
    lines = str(exc).splitlines()
    return f"{type(exc).__name__}: {lines[0] if lines else ''}"[:500]


def snapshot_after(settings: Settings, schema: str, step: str, report: dict[str, Any]) -> Snapshot | None:
    """A snapshot once the schema has changed: a failure is kept in the report, filtered, not raised."""
    try:
        return take_snapshot(settings, schema)
    except Exception as exc:  # the report is the only record of a run that changed the schema
        report["snapshot_error"] = {"after": step, "error": first_line(exc)}
        return None


def compare(s0: Snapshot, s1: Snapshot, s2: Snapshot) -> dict[str, Any]:
    """Per table F0 = F1 = F2; F0 = F2 for sequences and schema objects; versions BASE, TARGET, BASE."""
    f0, f1, f2 = s0.fingerprint, s1.fingerprint, s2.fingerprint
    tables = {}
    for name in PHASE1_TABLES:
        values = [(f.tables[name].row_count, f.tables[name].row_hash) for f in (f0, f1, f2)]
        tables[name] = {
            "rows": [count for count, _ in values],
            "hashes": [digest for _, digest in values],
            "equal": values[0] == values[1] == values[2],
        }
    versions = [f.alembic_version for f in (f0, f1, f2)]
    data_equal = all(table["equal"] for table in tables.values()) and f0.sequences == f2.sequences
    schema_equal = s0.schema_objects == s2.schema_objects
    return {
        "versions": versions,
        "versions_ok": versions == [BASE, TARGET, BASE],
        "sequences": {"f0": f0.sequences, "f1": f1.sequences, "f2": f2.sequences},
        "sequences_equal": f0.sequences == f2.sequences,
        "tables": tables,
        "changed_tables": sorted(name for name, table in tables.items() if not table["equal"]),
        "data_equal": data_equal,
        "schema_objects": [len(s.schema_objects) for s in (s0, s1, s2)],
        "schema_equal": schema_equal,
        "schema_missing_after_rollback": sorted(s0.schema_objects - s2.schema_objects),
        "schema_left_after_rollback": sorted(s2.schema_objects - s0.schema_objects),
        "proved": versions == [BASE, TARGET, BASE] and data_equal and schema_equal,
    }


def run_alembic(schema_set: str, *args: str) -> Step:
    """One Alembic command on the tenant history; keeps the revisions' one-line JSON reports."""
    started = time.monotonic()
    completed = subprocess.run(  # noqa: S603  # fixed argv, no shell
        [sys.executable, "-m", "alembic", "--name", "tenant", "-x", f"schema_set={schema_set}", *args],
        cwd=BACKEND_DIR,
        capture_output=True,
        text=True,
        check=False,
    )
    reports = []
    for line in completed.stdout.splitlines():
        if line.startswith("{"):
            document = json.loads(line)
            if isinstance(document, dict) and "report" in document:
                reports.append(document)
    error = None
    if completed.returncode:
        # The exception's first line only: a database error's DETAIL can hold row values (rule M-14).
        lines = [line for line in completed.stderr.splitlines() if _ERROR_LINE.match(line)]
        error = lines[-1][:500] if lines else f"exit status {completed.returncode}"
    elapsed_ms = round((time.monotonic() - started) * 1000)
    return Step(" ".join(args), completed.returncode == 0, elapsed_ms, reports, error)


def wait_for_readyz(url: str, wait_s: float) -> dict[str, Any]:
    """Poll until /readyz answers 200; the answering call must take at most READYZ_BUDGET_S."""
    started = time.monotonic()
    attempts = 0
    last: str | None = None
    while time.monotonic() - started < wait_s:
        attempts += 1
        call_started = time.monotonic()
        try:
            with urllib.request.urlopen(url, timeout=READYZ_BUDGET_S) as response:  # noqa: S310  # checked scheme
                status = response.status
        except urllib.error.HTTPError as exc:
            status, last = exc.code, f"HTTP {exc.code}"
        except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
            status, last = 0, type(exc).__name__
        latency_ms = round((time.monotonic() - call_started) * 1000)
        if status == 200:
            return {
                "url": url, "ok": latency_ms <= READYZ_BUDGET_S * 1000, "status": 200,
                "latency_ms": latency_ms, "attempts": attempts,
                "waited_s": round(time.monotonic() - started, 1),
            }  # fmt: skip
        time.sleep(1)
    return {"url": url, "ok": False, "status": None, "last_error": last, "attempts": attempts}


def prove(
    settings: Settings, schema_set: str, confirm: str, readyz_url: str | None, wait_s: float
) -> dict[str, Any]:
    if settings.env == "production":
        raise RefusedError("ENV=production: the proof downgrades the schema; run it on a staging copy")
    schema = SchemaSet.named(settings, schema_set).tenant_schema
    if confirm != schema:
        raise RefusedError(f"--confirm must name the tenant schema of the {schema_set} set, {schema}")
    if readyz_url and not readyz_url.startswith(("http://", "https://")):
        raise RefusedError("--readyz-url must be an http(s) URL")
    s0 = take_snapshot(settings, schema)
    if s0.fingerprint.alembic_version != BASE:
        raise RefusedError(f"{schema} is at {s0.fingerprint.alembic_version}; the proof starts at {BASE}")
    report: dict[str, Any] = {
        "report": "rollback_proof", "schema": schema, "base": BASE, "target": TARGET,
        "rows": sum(table.row_count for table in s0.fingerprint.tables.values()), "proved": False,
    }  # fmt: skip

    steps = [run_alembic(schema_set, "upgrade", TARGET)]
    s1 = snapshot_after(settings, schema, "upgrade", report) if steps[-1].ok else None
    if s1 is not None:
        steps.append(run_alembic(schema_set, "downgrade", BASE))
    s2 = snapshot_after(settings, schema, "downgrade", report) if s1 is not None and steps[-1].ok else None
    report["steps"] = [asdict(step) for step in steps]
    if s1 is None or s2 is None:
        return report

    report["comparison"] = compare(s0, s1, s2)
    proved = bool(report["comparison"]["proved"])
    if readyz_url:
        print(f"{schema} is back at {BASE}: start the Phase 1 application against it now.", flush=True)
        report["readyz"] = wait_for_readyz(readyz_url, wait_s)
        proved = proved and report["readyz"]["ok"]
    report["proved"] = proved
    return report


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--schema-set", choices=("dev", "test"), required=True)
    parser.add_argument("--confirm", required=True, help="the tenant schema's name, to show it is meant")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--readyz-url")
    parser.add_argument("--readyz-wait", type=float, default=600.0, help="seconds to wait for the app")
    arguments = parser.parse_args(argv)
    try:
        report = prove(
            get_settings(),
            arguments.schema_set,
            arguments.confirm,
            arguments.readyz_url,
            arguments.readyz_wait,
        )
    except RefusedError as exc:
        print(f"rollback_proof: refused: {exc}", file=sys.stderr)
        return 2
    arguments.out.write_text(json.dumps(report, indent=1) + "\n", encoding="utf-8")
    comparison = report.get("comparison", {})
    failed = [step["command"] for step in report["steps"] if not step["ok"]]
    print(
        f"rollback_proof: {'proved' if report['proved'] else 'NOT proved'}; {report['schema']}, "
        f"{report['rows']} rows, failed steps {failed}, versions {comparison.get('versions')}, "
        f"changed tables {comparison.get('changed_tables')}, schema equal {comparison.get('schema_equal')}, "
        f"readyz {report.get('readyz', {}).get('ok')} -> {arguments.out.name}"
    )
    return 0 if report["proved"] else 1


if __name__ == "__main__":
    sys.exit(main())
