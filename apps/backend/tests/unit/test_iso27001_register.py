"""The live ISO/IEC 27001:2022 Annex A register, security/iso27001-register.toml (P7-S07-T01, P7-S07-AC1)."""

import json
import tomllib
from typing import Any

import pytest
from threat_register import REGISTER, REPO_ROOT, TASKS, evidence_problem, read_task_ids

# Annex A has 37 organisational, 8 people, 14 physical and 34 technological controls.
ANNEX_A = {
    f"{theme}.{number}"
    for theme, size in {5: 37, 6: 8, 7: 14, 8: 34}.items()
    for number in range(1, size + 1)
}
APPLICABLE_FIELDS = {"title", "applicable", "owner", "implementation", "ctls", "evidence", "planned"}
EXCLUDED_FIELDS = {"title", "applicable", "justification"}

CONTROLS: dict[str, dict[str, Any]] = tomllib.loads(
    (REPO_ROOT / "security/iso27001-register.toml").read_text(encoding="utf-8")
)["controls"]
APPLICABLE = {number: control for number, control in CONTROLS.items() if control.get("applicable") is True}


def test_every_annex_a_control_is_listed_once_and_nothing_else() -> None:
    assert set(CONTROLS) == ANNEX_A
    assert len({control["title"] for control in CONTROLS.values()}) == len(ANNEX_A)


@pytest.mark.parametrize("number", sorted(CONTROLS))
def test_ac1_a_control_is_described_in_full_or_its_exclusion_is_justified(number: str) -> None:
    control = CONTROLS[number]
    required = APPLICABLE_FIELDS if number in APPLICABLE else EXCLUDED_FIELDS
    optional = {"gap"} if number in APPLICABLE else set()
    assert required <= set(control) <= required | optional
    assert isinstance(control["applicable"], bool)
    for name in {"title", "owner", "implementation", "gap", "justification"} & set(control):
        assert isinstance(control[name], str), name
        assert control[name].strip(), name
    for name in {"ctls", "evidence", "planned"} & set(control):
        assert isinstance(control[name], list), name


@pytest.mark.parametrize("number", sorted(APPLICABLE))
def test_ac1_an_applicable_control_has_an_evidence_source_or_says_what_is_missing(number: str) -> None:
    control = APPLICABLE[number]
    assert control["evidence"] or control["planned"] or control.get("gap")
    assert control["ctls"] or control.get("gap")


def test_owners_are_roles_of_the_threat_register() -> None:
    roles = tomllib.loads((REPO_ROOT / REGISTER).read_text(encoding="utf-8"))["roles"]
    assert {control["owner"] for control in APPLICABLE.values()} <= set(roles)


def test_every_reference_points_at_something_that_exists() -> None:
    catalogue = json.loads((REPO_ROOT / "phase 2/source/security/controls.json").read_text(encoding="utf-8"))
    known = {"ctls": {control["id"] for control in catalogue}, "planned": read_task_ids(REPO_ROOT / TASKS)}
    problems = [
        f"{number} {field}: {reference}"
        for number, control in APPLICABLE.items()
        for field, ids in known.items()
        for reference in control[field]
        if reference not in ids
    ]
    problems += [
        f"{number} evidence: {reference} {problem}"
        for number, control in APPLICABLE.items()
        for reference in control["evidence"]
        if (problem := evidence_problem(REPO_ROOT, reference))
    ]
    assert problems == []
