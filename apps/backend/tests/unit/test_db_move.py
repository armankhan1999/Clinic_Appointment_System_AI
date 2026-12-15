"""db_move.py's report and comparison (data LLD 4.8 steps M3 and M6), without a database."""

import json
import os
from pathlib import Path

import pytest
from db_move import (
    AUDIT_SEQUENCE,
    REF_SEQUENCE,
    REPORT_FORMAT,
    MoveFingerprint,
    ReportError,
    compare,
    main,
    take_fingerprint,
)

from fingerprint import PHASE1_TABLES, TableFingerprint


def report(
    *,
    alembic_version: str = "0004",
    sequences: dict[str, int | None] | None = None,
    tables: dict[str, TableFingerprint] | None = None,
) -> MoveFingerprint:
    return MoveFingerprint(
        schema="clinic",
        alembic_version=alembic_version,
        sequences=sequences if sequences is not None else {REF_SEQUENCE: 170, AUDIT_SEQUENCE: 1126},
        tables=tables
        if tables is not None
        else {name: TableFingerprint(name, 3, f"hash-{name}", "whole") for name in PHASE1_TABLES},
    )


def with_table(name: str, rows: int, row_hash: str) -> MoveFingerprint:
    base = report()
    tables = dict(base.tables)
    tables[name] = TableFingerprint(name, rows, row_hash, "whole")
    return report(tables=tables)


def test_identical_fingerprints_compare_equal() -> None:
    assert compare(report(), report()) == []


def test_a_changed_hash_or_count_names_the_table_and_its_counts() -> None:
    lines = compare(report(), with_table("appointments", 4, "other"))
    assert lines == ["table appointments: 3 rows -> 4 rows, hash differs"]
    same_count = compare(report(), with_table("doctors", 3, "other"))
    assert same_count == ["table doctors: 3 rows -> 3 rows, hash differs"]


def test_a_moved_sequence_or_version_is_a_difference() -> None:
    moved = report(sequences={REF_SEQUENCE: 171, AUDIT_SEQUENCE: 1126})
    assert compare(report(), moved) == [f"sequence {REF_SEQUENCE}: 170 -> 171"]
    assert compare(report(), report(alembic_version="0005")) == ["alembic version: 0004 -> 0005"]


def test_an_unused_sequence_differs_from_a_used_one() -> None:
    unused = report(sequences={REF_SEQUENCE: None, AUDIT_SEQUENCE: 1126})
    assert compare(unused, report()) == [f"sequence {REF_SEQUENCE}: never used -> 170"]


def test_skipped_tables_are_left_out_of_the_comparison() -> None:
    emptied = with_table("staff_sessions", 0, "empty")
    assert compare(report(), emptied, skip=frozenset({"staff_sessions"})) == []
    assert compare(report(), emptied) == ["table staff_sessions: 3 rows -> 0 rows, hash differs"]


def test_skipping_a_table_that_is_not_a_phase1_table_is_refused() -> None:
    with pytest.raises(ReportError, match="not a Phase 1 table: sessions"):
        compare(report(), report(), skip=frozenset({"sessions"}))


def test_the_report_round_trips_through_json_and_holds_counts_and_hashes_only() -> None:
    original = report()
    document = original.to_json()
    assert set(document) == {"format", "schema", "alembic_version", "sequences", "tables"}
    assert document["format"] == REPORT_FORMAT
    assert document["tables"]["patients"] == {"rows": 3, "hash": "hash-patients", "method": "whole"}
    assert MoveFingerprint.from_json(json.loads(json.dumps(document))) == original


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"format": 99}, "report format 99 is not 1"),
        ({"tables": {}}, "tables differ from the Phase 1 list"),
        ({"schema": "Clinic; drop"}, "unsafe schema name"),
        ({"schema": "clinic\n"}, "unsafe schema name"),
        (
            {"tables": {name: {"rows": 1, "hash": "h", "method": "sampled"} for name in PHASE1_TABLES}},
            "unknown hashing method",
        ),
    ],
)
def test_a_malformed_report_is_refused(change: dict[str, object], message: str) -> None:
    document = report().to_json() | change
    with pytest.raises(ReportError, match=message):
        MoveFingerprint.from_json(document)


async def test_take_fingerprint_refuses_an_unsafe_schema_before_connecting() -> None:
    from .test_config import make_settings

    for schema in ("Clinic", "clinic\n"):
        with pytest.raises(ReportError, match="unsafe schema name"):
            await take_fingerprint(make_settings(), schema)


def write(path: Path, fingerprint: MoveFingerprint) -> Path:
    path.write_text(json.dumps(fingerprint.to_json()), encoding="utf-8")
    return path


def test_compare_command_exits_0_when_equal_and_1_when_not(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    source = write(tmp_path / "source.json", report())
    same = write(tmp_path / "same.json", report())
    other = write(tmp_path / "other.json", with_table("appointments", 4, "other"))

    assert main(["compare", str(source), str(same)]) == 0
    assert "equal" in capsys.readouterr().out
    assert main(["compare", str(source), str(other)]) == 1
    assert "table appointments: 3 rows -> 4 rows, hash differs" in capsys.readouterr().out


def test_compare_command_reports_what_it_skipped(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    source = write(tmp_path / "source.json", report())
    target = write(tmp_path / "target.json", with_table("login_failures", 0, "empty"))

    assert main(["compare", str(source), str(target), "--skip", "login_failures"]) == 0
    assert "not compared: login_failures" in capsys.readouterr().out


def test_an_env_file_is_refused_while_database_variables_are_set(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # Variables from the environment override the file, so the fingerprint would read the wrong database.
    for name in [name for name in os.environ if name.upper().startswith(("DB_", "SUPABASE_PROJECT_REF"))]:
        monkeypatch.delenv(name)
    monkeypatch.setenv("DB_HOST", "somewhere-else")
    env_file = tmp_path / "paris.env"
    env_file.write_text("DB_HOST=paris\n", encoding="utf-8")

    assert main(["fingerprint", "--env-file", str(env_file), "--out", str(tmp_path / "out.json")]) == 2
    assert "db_move: DB_HOST is set in the environment" in capsys.readouterr().err
    assert not (tmp_path / "out.json").exists()
