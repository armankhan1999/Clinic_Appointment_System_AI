"""A tenant's identifier pattern cannot stall redaction for anyone (P6-S03-AC4; security review of 20 Dec).

Patterns are checked when a tenant saves them and again when the redactor loads them: bounded length, no
backreference, lookaround, unbounded or nested quantifier, and a run against adversarial strings that must
finish within a small budget (in a subprocess when saving).
"""

import pytest

from clinic.assistant.guards.pattern_safety import (
    UnsafePatternError,
    check_pattern,
    probe_in_subprocess,
    usable_at_load,
    validate_for_save,
)
from clinic.shared.errors import ValidationProblem

SAFE = (
    r"\bAPL\d{8}\b",
    r"MRN[-/]?\d{6,8}",
    r"\b(?:IP|OP)\d{7}\b",
    r"[A-Z]{2}\d{4}",
    r"UH-\d{4}-\d{6}",
    r"[\]\[]x\d{2}",
)
EVIL = {
    r"(a+)+": "unbounded",
    r"(\d+)*": "unbounded",
    r"(\d{1,5}){1,5}": "nested",
    r"(a|aa){1,10}": "nested",
    r"(?:\d?){1,9}": "nested",
    r"(\d)\1": "backreference",
    r"(\d)(?P=n)": "backreference",
    r"x(?=y)": "lookaround",
    r"(?<!x)y": "lookaround",
    r"\d{0,100}": "bound",
    r"\d{65}": "bound",
    r"\d{3,}": "unbounded",
    r"(?i)apl": "syntax",
    r"(abc": "syntax",
    "a" * 201: "length",
}


@pytest.mark.parametrize("regex", SAFE)
def test_a_plain_hospital_identifier_format_passes(regex: str) -> None:
    check_pattern(regex)


@pytest.mark.parametrize(("regex", "reason"), EVIL.items())
def test_an_evil_pattern_is_refused_with_its_reason(regex: str, reason: str) -> None:
    with pytest.raises(UnsafePatternError) as raised:
        check_pattern(regex)

    assert raised.value.reason == reason


def test_an_evil_pattern_is_rejected_when_saved_with_a_field_problem() -> None:
    with pytest.raises(ValidationProblem) as raised:
        validate_for_save(r"(\w+\s?){1,30}$")

    [error] = raised.value.extensions["errors"]
    assert (error["pointer"], error["code"]) == ("/regex", "unsafe_pattern")
    assert r"\w" not in str(raised.value.extensions)


def test_a_safe_pattern_is_accepted_when_saved() -> None:
    validate_for_save(r"\bAPL\d{8}\b")


def test_the_subprocess_probe_stops_a_pattern_that_backtracks() -> None:
    """The probe runs the pattern apart from the process and kills it after its budget."""
    assert probe_in_subprocess(r"(a|aa)+$") is False
    assert probe_in_subprocess(r"\bAPL\d{8}\b") is True


def test_an_evil_pattern_that_bypassed_save_is_caught_at_load() -> None:
    assert usable_at_load(r"(a|aa)+$") is False
    assert usable_at_load(r"\bAPL\d{8}\b") is True
