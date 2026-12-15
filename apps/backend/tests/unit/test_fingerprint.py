"""The fingerprint helper's frozen table list and SQL building (data LLD 4.3); behaviour on Postgres is in
tests/integration/test_fingerprint.py."""

import pytest

from fingerprint import (
    PHASE1_TABLES,
    TableFingerprint,
    differences,
    ranged_table_sql,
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


@pytest.mark.parametrize("schema", ["Clinic", "clinic; drop table x", 'clinic"', "", "1clinic"])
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
