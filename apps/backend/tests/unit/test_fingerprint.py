"""The fingerprint helper's frozen table list and SQL building (data LLD 4.3); behaviour on Postgres is in
tests/integration/test_fingerprint.py."""

import json

import pytest

from fingerprint import (
    PHASE1_TABLES,
    TableFingerprint,
    differences,
    other_tenant_sql,
    ranged_table_sql,
    verification_report,
    whole_table_sql,
)

PHASE1_TABLE_NAMES = {
    "clinic_settings", "staff_users", "staff_sessions", "doctors", "doctor_schedules", "doctor_leaves",
    "patients", "appointments", "reminders", "notifications", "handoff_tickets", "emergency_alerts",
    "clinic_info", "audit_log", "login_failures",
}  # fmt: skip


def test_the_frozen_list_covers_the_fifteen_phase1_tables() -> None:
    assert set(PHASE1_TABLES) == PHASE1_TABLE_NAMES


def test_every_table_is_ordered_by_its_primary_key_and_hashes_it() -> None:
    keys = {name: spec.key for name, spec in PHASE1_TABLES.items()}
    assert keys == dict.fromkeys(PHASE1_TABLE_NAMES - {"login_failures"}, "id") | {
        "login_failures": "username_hash"
    }
    for spec in PHASE1_TABLES.values():
        assert spec.key in spec.columns


def test_appointments_hash_every_phase1_column_in_baseline_order() -> None:
    assert PHASE1_TABLES["appointments"].columns == (
        "id", "ref", "patient_id", "doctor_id", "start_time", "end_time", "status", "source",
        "rescheduled_from", "cancelled_at", "cancelled_by_kind", "cancel_reason", "patient_confirmed_at",
        "staff_attention_reason", "staff_attention_at", "created_by_staff_id", "attendance_marked_by",
        "attendance_marked_at", "created_at", "updated_at",
    )  # fmt: skip


def test_sql_quotes_every_identifier_and_binds_no_values() -> None:
    sql = whole_table_sql("clinic_test", "reminders", PHASE1_TABLES["reminders"])
    assert 'FROM "clinic_test"."reminders"' in sql
    assert 'ROW("id", "appointment_id", "type",' in sql
    assert 'ORDER BY "id"' in sql
    ranged = ranged_table_sql("clinic_test", "reminders", PHASE1_TABLES["reminders"])
    assert ":range_size" in ranged
    assert 'FROM "clinic_test"."reminders"' in ranged


@pytest.mark.parametrize("schema", ["Clinic", "clinic; drop table x", 'clinic"', "", "1clinic", "clinic\n"])
def test_unsafe_schema_names_are_refused(schema: str) -> None:
    with pytest.raises(ValueError, match="unsafe identifier"):
        whole_table_sql(schema, "reminders", PHASE1_TABLES["reminders"])


def test_differences_names_every_table_whose_count_or_hash_changed() -> None:
    before = {
        "a": TableFingerprint("a", 1, "aa", "whole"),
        "b": TableFingerprint("b", 2, "bb", "whole"),
        "c": TableFingerprint("c", 3, "cc", "whole"),
    }
    after = {
        "a": TableFingerprint("a", 1, "aa", "whole"),
        "b": TableFingerprint("b", 2, "b2", "whole"),
        "c": TableFingerprint("c", 4, "cc", "whole"),
        "d": TableFingerprint("d", 0, "dd", "whole"),
    }
    assert differences(before, after) == ["b", "c", "d"]
    assert differences(before, before) == []


def _fingerprints(**tables: tuple[int, str]) -> dict[str, TableFingerprint]:
    return {
        name: TableFingerprint(name, count, row_hash, "whole") for name, (count, row_hash) in tables.items()
    }


def test_the_report_is_ok_only_when_nothing_changed_and_every_row_is_tenant_1() -> None:
    before = _fingerprints(a=(1, "aa"), b=(2, "bb"))
    report = verification_report("0004", "upgrade", "clinic_test", before, before, {"a": 0, "b": 0}, 12)
    assert report["ok"] is True
    assert (report["changed_tables"], report["other_tenant_tables"]) == ([], [])
    assert report["tables"] == [
        {"table": "a", "rows_before": 1, "rows_after": 1, "hash_before": "aa", "hash_after": "aa",
         "other_tenant_rows": 0},
        {"table": "b", "rows_before": 2, "rows_after": 2, "hash_before": "bb", "hash_after": "bb",
         "other_tenant_rows": 0},
    ]  # fmt: skip


def test_a_changed_hash_a_changed_count_or_another_tenant_fails_the_report() -> None:
    before = _fingerprints(a=(1, "aa"), b=(2, "bb"), c=(3, "cc"))
    after = _fingerprints(a=(1, "a2"), b=(3, "bb"), c=(3, "cc"))
    report = verification_report("0004", "upgrade", "clinic_test", before, after, {"a": 0, "b": 0, "c": 1}, 5)
    assert report["ok"] is False
    assert report["changed_tables"] == ["a", "b"]
    assert report["other_tenant_tables"] == ["c"]


def test_a_table_missing_on_one_side_fails_the_report() -> None:
    before = _fingerprints(a=(1, "aa"), b=(2, "bb"))
    after = _fingerprints(a=(1, "aa"))
    report = verification_report("0004", "downgrade", "clinic_test", before, after, {}, 1)
    assert report["ok"] is False
    assert report["changed_tables"] == ["b"]
    assert report["tables"][1] == {
        "table": "b", "rows_before": 2, "rows_after": None, "hash_before": "bb", "hash_after": None,
        "other_tenant_rows": None,
    }  # fmt: skip


def test_the_report_serialises_to_one_json_line_of_counts_and_hashes() -> None:
    before = _fingerprints(appointments=(3, "ab" * 32))
    line = json.dumps(
        verification_report("0004", "upgrade", "clinic", before, before, {"appointments": 0}, 7)
    )
    assert "\n" not in line
    assert set(json.loads(line)) == {
        "report", "revision", "step", "schema", "ok", "changed_tables", "other_tenant_tables", "check_ms",
        "tables",
    }  # fmt: skip


def test_the_tenant_check_binds_the_tenant_and_quotes_the_table() -> None:
    sql = other_tenant_sql("clinic_test", "audit_log")
    assert sql == (
        "SELECT count(*) FILTER (WHERE tenant_id IS DISTINCT FROM CAST(:tenant_id AS uuid)) "
        'FROM "clinic_test"."audit_log"'
    )
    for table in ("audit_log; select 1", "audit_log\n"):
        with pytest.raises(ValueError, match="unsafe identifier"):
            other_tenant_sql("clinic_test", table)
