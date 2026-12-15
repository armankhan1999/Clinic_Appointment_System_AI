"""Rules of the platform schema lint (P2-S01-AC5, CTL-42); the run against Postgres is in
tests/integration/test_platform_schema_lint.py."""

import re
from pathlib import Path

import pytest

from lint_platform_schema import (
    ALLOWLIST_PATH,
    Allowlist,
    AllowlistError,
    lint,
    load_allowlist,
    patient_data_kind,
)


def allowlist(tmp_path: Path, body: str) -> Allowlist:
    path = tmp_path / "allowlist.toml"
    path.write_text(body, encoding="utf-8")
    return load_allowlist(path)


BASE = """
[tables]
tenants = ["id", "slug", "legal_name"]

[reviewed]
"tenants.legal_name" = "registered name of the hospital company, not a person"
"""


@pytest.mark.parametrize(
    ("column", "kind"),
    [
        ("phone", "phone number"), ("mobile_number", "phone number"), ("msisdn", "phone number"),
        ("full_name", "name"), ("patient_name", "name"), ("surname", "name"), ("legal_name", "name"),
        ("dob", "date of birth"), ("date_of_birth", "date of birth"), ("birth_date", "date of birth"),
        ("email", "email address"), ("address_line", "postal address"), ("pincode", "postal address"),
        ("aadhaar_number", "government identity number"), ("abha_id", "government identity number"),
        ("patient_id", "patient reference"),
    ],
)  # fmt: skip
def test_patient_data_names_are_recognised(column: str, kind: str) -> None:
    assert patient_data_kind(column) == kind


@pytest.mark.parametrize(
    "column",
    [
        "id",
        "slug",
        "tenant_id",
        "usage_count",
        "telephony_cost_micros",
        "nameserver_ref",
        "status",
        "page_size",
    ],
)
def test_ordinary_platform_columns_are_not_flagged(column: str) -> None:
    assert patient_data_kind(column) is None


def test_the_real_schema_shape_passes(tmp_path: Path) -> None:
    assert lint({"tenants": ["id", "slug", "legal_name"]}, allowlist(tmp_path, BASE)) == []


def test_a_planted_phone_column_fails_twice(tmp_path: Path) -> None:
    findings = lint({"tenants": ["id", "slug", "legal_name", "phone"]}, allowlist(tmp_path, BASE))
    assert findings == [
        "tenants.phone: not in the column allow-list",
        "tenants.phone: looks like patient data (phone number) and has no reviewed reason",
    ]


def test_an_allow_listed_patient_column_still_needs_a_reviewed_reason(tmp_path: Path) -> None:
    body = BASE.replace('"legal_name"]', '"legal_name", "date_of_birth"]')
    findings = lint({"tenants": ["id", "slug", "legal_name", "date_of_birth"]}, allowlist(tmp_path, body))
    assert findings == [
        "tenants.date_of_birth: looks like patient data (date of birth) and has no reviewed reason"
    ]


def test_unknown_tables_and_stale_entries_fail(tmp_path: Path) -> None:
    findings = lint({"tenants": ["id", "slug"], "patients": ["id"]}, allowlist(tmp_path, BASE))
    assert findings == [
        "patients.id: not in the column allow-list",
        "tenants.legal_name: in the allow-list but not in the schema (run the migrations, or remove it)",
    ]


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ("[tables]\ntenants = 'id'\n", "list of column names"),
        ('[tables]\ntenants = ["id"]\n[reviewed]\n"tenants.id" = ""\n', "needs a reason"),
        ('[tables]\ntenants = ["id"]\n[reviewed]\n"tenants.slug" = "x"\n', "not in [tables]"),
        ('[tables]\n"Tenants" = ["id"]\n', "unsafe identifier"),
        ("[columns]\n", "[tables]"),
    ],
)
def test_a_malformed_allowlist_is_rejected(tmp_path: Path, body: str, message: str) -> None:
    with pytest.raises(AllowlistError, match=re.escape(message)):
        allowlist(tmp_path, body)


def test_the_committed_allowlist_loads() -> None:
    loaded = load_allowlist(ALLOWLIST_PATH)
    assert "tenants" in loaded.tables
    assert all(reason.strip() for reason in loaded.reviewed.values())
