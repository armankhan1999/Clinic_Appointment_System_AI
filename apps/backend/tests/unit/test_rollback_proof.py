"""rollback_proof.py's comparison, refusals and error handling (data LLD 4.3, P2-S05-AC5), no database."""

import subprocess
from typing import Any

import pytest
import rollback_proof
from db_move import AUDIT_SEQUENCE, REF_SEQUENCE, MoveFingerprint
from rollback_proof import BASE, TARGET, RefusedError, Snapshot, Step, compare, prove, run_alembic

from fingerprint import PHASE1_TABLES, TableFingerprint

from .test_config import PRODUCTION_MAIL, make_settings

PATIENTS = "relation patients kind=r rls=false force=false acl="
SCHEMA_OBJECTS = frozenset({PATIENTS, "index ux_appt valid=true"})


def snapshot(
    version: str,
    *,
    changed: dict[str, tuple[int, str]] | None = None,
    ref_sequence: int = 170,
    objects: frozenset[str] = SCHEMA_OBJECTS,
) -> Snapshot:
    tables = {name: TableFingerprint(name, 3, f"hash-{name}", "whole") for name in PHASE1_TABLES}
    for name, (rows, row_hash) in (changed or {}).items():
        tables[name] = TableFingerprint(name, rows, row_hash, "whole")
    sequences = {REF_SEQUENCE: ref_sequence, AUDIT_SEQUENCE: 9}
    fingerprint = MoveFingerprint("clinic_test", version, sequences, tables)
    return Snapshot(fingerprint, objects)


def test_equal_fingerprints_and_schema_at_base_target_base_prove_the_rollback() -> None:
    result = compare(snapshot(BASE), snapshot(TARGET), snapshot(BASE))

    assert result["proved"] is True
    assert result["versions"] == [BASE, TARGET, BASE]
    assert result["changed_tables"] == []
    assert all(table["equal"] for table in result["tables"].values())


def test_a_table_that_changed_at_f1_or_f2_is_named_with_its_counts() -> None:
    at_target = snapshot(TARGET, changed={"appointments": (3, "rewritten")})
    after = snapshot(BASE, changed={"patients": (2, "hash-patients")})

    result = compare(snapshot(BASE), at_target, after)

    assert result["proved"] is False
    assert result["changed_tables"] == ["appointments", "patients"]
    assert result["tables"]["patients"]["rows"] == [3, 3, 2]
    hashes = result["tables"]["appointments"]["hashes"]
    assert hashes == ["hash-appointments", "rewritten", "hash-appointments"]


def test_a_sequence_that_moved_is_not_proved() -> None:
    result = compare(snapshot(BASE), snapshot(TARGET), snapshot(BASE, ref_sequence=171))

    assert result["sequences_equal"] is False
    assert result["proved"] is False


def test_schema_objects_missing_or_left_after_the_rollback_are_listed() -> None:
    after = snapshot(BASE, objects=frozenset({PATIENTS, "extra"}))

    result = compare(snapshot(BASE), snapshot(TARGET, objects=frozenset()), after)

    assert result["proved"] is False
    assert result["schema_missing_after_rollback"] == ["index ux_appt valid=true"]
    assert result["schema_left_after_rollback"] == ["extra"]


def test_a_rollback_that_did_not_reach_the_target_is_not_proved() -> None:
    result = compare(snapshot(BASE), snapshot(BASE), snapshot(BASE))

    assert result["versions_ok"] is False
    assert result["proved"] is False


def no_database(*_: Any) -> Snapshot:
    raise AssertionError("refusals happen before the database is read")


@pytest.mark.parametrize(
    ("env", "confirm", "readyz", "message"),
    [
        ("production", "clinic_test", None, "ENV=production"),
        ("test", "clinic", None, "--confirm must name the tenant schema of the test set, clinic_test"),
        ("test", "clinic_test", "file:///etc/passwd", "--readyz-url must be an http"),
    ],
)
def test_the_proof_refuses_before_reading_anything(
    monkeypatch: pytest.MonkeyPatch, env: str, confirm: str, readyz: str | None, message: str
) -> None:
    monkeypatch.setattr(rollback_proof, "take_snapshot", no_database)

    with pytest.raises(RefusedError, match=message):
        prove(
            make_settings(env=env, **(PRODUCTION_MAIL if env == "production" else {})),
            "test",
            confirm,
            readyz,
            1.0,
        )


def test_the_proof_refuses_a_schema_that_is_not_at_the_base_revision(monkeypatch: pytest.MonkeyPatch) -> None:
    def no_alembic(*_: str) -> Step:
        raise AssertionError("nothing may change when the schema is not at the base revision")

    monkeypatch.setattr(rollback_proof, "take_snapshot", lambda *_: snapshot(TARGET))
    monkeypatch.setattr(rollback_proof, "run_alembic", no_alembic)

    with pytest.raises(RefusedError, match=f"clinic_test is at {TARGET}; the proof starts at {BASE}"):
        prove(make_settings(), "test", "clinic_test", None, 1.0)


def test_a_failed_upgrade_stops_the_proof_without_a_downgrade(monkeypatch: pytest.MonkeyPatch) -> None:
    snapshots = [snapshot(BASE)]
    commands: list[tuple[str, ...]] = []

    def failing_alembic(_: str, *args: str) -> Step:
        commands.append(args)
        return Step(" ".join(args), False, 5, [], "RuntimeError: 0006 upgrade refused")

    monkeypatch.setattr(rollback_proof, "take_snapshot", lambda *_: snapshots.pop())
    monkeypatch.setattr(rollback_proof, "run_alembic", failing_alembic)

    report = prove(make_settings(), "test", "clinic_test", None, 1.0)

    assert commands == [("upgrade", TARGET)]
    assert report["proved"] is False
    assert "comparison" not in report
    assert report["steps"][0]["error"] == "RuntimeError: 0006 upgrade refused"


def test_a_failed_step_keeps_the_error_line_and_never_its_detail(monkeypatch: pytest.MonkeyPatch) -> None:
    stderr = "\n".join(
        [
            "Traceback (most recent call last):",
            'sqlalchemy.exc.IntegrityError: duplicate key value violates unique constraint "uq_patients"',
            "DETAIL:  Key (phone)=(+919800000000) already exists.",
        ]
    )
    stdout = '{"report": "tenant_fks", "statements": 2}\nnot a report\n{"other": 1}\n'

    def fake_run(argv: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(argv, 1, stdout=stdout, stderr=stderr)

    monkeypatch.setattr(subprocess, "run", fake_run)

    step = run_alembic("test", "upgrade", TARGET)

    assert step.ok is False
    assert step.error is not None
    assert step.error.startswith("sqlalchemy.exc.IntegrityError: duplicate key value")
    assert "+919800000000" not in step.error
    assert step.reports == [{"report": "tenant_fks", "statements": 2}]


def test_a_failed_snapshot_after_the_upgrade_is_reported_without_its_detail(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []

    def snapshots(*_: Any) -> Snapshot:
        calls.append("snapshot")
        if len(calls) == 1:
            return snapshot(BASE)
        raise RuntimeError("could not read patients\nDETAIL:  Key (phone)=(+919800000000) is duplicated.")

    def alembic(_: str, *args: str) -> Step:
        return Step(" ".join(args), True, 5, [], None)

    monkeypatch.setattr(rollback_proof, "take_snapshot", snapshots)
    monkeypatch.setattr(rollback_proof, "run_alembic", alembic)

    report = prove(make_settings(), "test", "clinic_test", None, 1.0)

    assert report["proved"] is False
    assert "comparison" not in report
    assert report["snapshot_error"] == {"after": "upgrade", "error": "RuntimeError: could not read patients"}
    assert "+919800000000" not in str(report)
    assert [step["command"] for step in report["steps"]] == [f"upgrade {TARGET}"]
