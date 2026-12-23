"""The bytes the audit chain hashes (E02-S09-AC1; data LLD 5.7): RFC 8785's number and ordering rules, and
one canonical form for every audit_log column, so the sealer, the export and the auditor's verifier agree."""

import hashlib
import struct
import uuid
from datetime import UTC, datetime, timedelta, timezone
from typing import Any

import pytest

from clinic.compliance.app.audit_chain import GENESIS, canonical_row, row_hash
from clinic.compliance.domain.jcs import JsonValue, NotCanonical, canonical, number
from clinic.db.models import AuditLog


def double(bits: str) -> float:
    value: float = struct.unpack(">d", bytes.fromhex(bits))[0]
    return value


# RFC 8785 Appendix B: IEEE 754 bit patterns and their canonical text.
@pytest.mark.parametrize(
    ("bits", "expected"),
    [
        ("0000000000000000", "0"),
        ("8000000000000000", "0"),
        ("0000000000000001", "5e-324"),
        ("7fefffffffffffff", "1.7976931348623157e+308"),
        ("4340000000000000", "9007199254740992"),
        ("c340000000000000", "-9007199254740992"),
        ("4430000000000000", "295147905179352830000"),
        ("44b52d02c7e14af5", "9.999999999999997e+22"),
        ("44b52d02c7e14af6", "1e+23"),
        ("444b1ae4d6e2ef50", "1e+21"),
        ("3eb0c6f7a0b5ed8d", "0.000001"),
        ("41b3de4355555553", "333333333.3333332"),
        ("41b3de4355555554", "333333333.33333325"),
    ],
)
def test_numbers_take_the_ecmascript_form(bits: str, expected: str) -> None:
    assert number(double(bits)) == expected


def test_small_and_whole_numbers() -> None:
    assert [number(v) for v in (1e-7, 4.5, 0.002, 1e-27, 100, -1.5, 1e21, 1e20)] == [
        "1e-7", "4.5", "0.002", "1e-27", "100", "-1.5", "1e+21", "100000000000000000000",
    ]  # fmt: skip


def test_keys_sort_by_utf16_code_units_and_strings_escape_as_json_stringify() -> None:
    # U+1F600 is a surrogate pair (D83D DE00), which sorts before U+FB33 although its code point is higher.
    document: dict[str, JsonValue] = {
        "\ufb33": 1,
        "\U0001f600": 2,
        "b": [True, None, 'a\u000f\n"\\é'],
        "a": {"z": 0, "y": -0.0},
    }
    assert canonical(document).decode() == (
        '{"a":{"y":0,"z":0},"b":[true,null,"a\\u000f\\n\\"\\\\é"],"\U0001f600":2,"\ufb33":1}'
    )


@pytest.mark.parametrize("value", [float("nan"), float("inf"), {1: "x"}, b"raw", 10**400])
def test_what_json_cannot_carry_is_refused(value: Any) -> None:
    with pytest.raises(NotCanonical):
        canonical(value)


ROW: dict[str, Any] = {
    "id": 2**60,
    "tenant_id": uuid.UUID("00000000-0000-7000-8000-000000000001"),
    "ts": datetime(2027, 1, 5, 9, 30, 1, 25, tzinfo=timezone(timedelta(hours=5, minutes=30))),
    "actor_type": "staff",
    "actor_id": "staff:42",
    "patient_id": None,
    "action": "privacy.contacts_changed",
    "args_json": {"roles": ["dpo"], "n": 2**60},
    "result": "ok",
    "latency_ms": 12,
    "request_id": None,
    "entity_type": "privacy_contacts",
    "entity_id": "t-1",
    "branch_id": None,
    "before_hash": bytes.fromhex("00ff"),
    "after_hash": None,
    "ip": "203.0.113.7/32",
    "user_agent": "test",
}


def test_every_audit_log_column_is_in_the_canonical_row_in_its_fixed_form() -> None:
    assert set(ROW) == {column.name for column in AuditLog.__table__.columns}
    text = canonical_row(ROW, 7).decode()
    assert text.startswith('{"action":"privacy.contacts_changed","actor_id":"staff:42","actor_type":"staff",')
    # bigint as a decimal string, the time in UTC with microseconds, bytea as hex, a large JSON number as a
    # double, chain_seq beside the columns.
    for part in (
        '"id":"1152921504606846976"',
        '"ts":"2027-01-05T04:00:01.000025Z"',
        '"before_hash":"00ff"',
        '"after_hash":null',
        '"args_json":{"n":1152921504606847000,"roles":["dpo"]}',
        '"chain_seq":"7"',
        '"latency_ms":12',
        '"tenant_id":"00000000-0000-7000-8000-000000000001"',
    ):
        assert part in text


def test_each_hash_covers_the_previous_one() -> None:
    first = row_hash(GENESIS, ROW, 1)
    assert first == hashlib.sha256(bytes(32) + canonical_row(ROW, 1)).digest()
    assert row_hash(first, ROW, 2) != row_hash(GENESIS, ROW, 2)
    assert row_hash(GENESIS, {**ROW, "result": "ko"}, 1) != first
    assert row_hash(GENESIS, ROW, 1) == first
    assert ROW["ts"].astimezone(UTC).hour == 4
