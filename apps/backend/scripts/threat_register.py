"""Check the threat register, and block a release while a threat has no control (P7-S04-AC2, P7-S04-AC3).

    uv run python scripts/threat_register.py check [--root PATH]
    uv run python scripts/threat_register.py gate [--today YYYY-MM-DD] [--root PATH]

check: every threat has an owner, its mapped controls and a test or evidence reference. The register is
security/threats.toml. The catalogue in section 4 of the Security Architecture page is the record of threat
ids and their controls, so the check fails when the two disagree. It also fails when a cited file or test is
not in the repository, or a planned task is not in the tracker. It does not run the tests.

A threat is verified when it has evidence and no planned task left, partly verified when it has both, and
planned when it has only planned tasks.

gate: the release-checklist step. "A control counts only when its test runs in CI or on a schedule and its
evidence is kept" (Security Architecture, section 5), so a control that is only named or planned does not
count, and a planned threat has no control. It blocks the release unless the security lead accepts it in an
acceptance table that has not expired by --today (default: today in UTC; the expiry date itself still
counts). A threat with an inherent score of 20 or more cannot be accepted (Security Architecture 1.3). A
partly verified threat does not block: AC3 is about threats without a control, not about controls still to
come. A register that breaks a check rule blocks the release.

Exit codes: 0 clean; 1 violations, or the release is blocked; 2 a usage error, or a file that cannot be read
or parsed.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from collections.abc import Collection, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, Final

from vuln_register import (
    ACCEPTANCE_CEILING_DAYS,
    RegisterError,
    Violation,
    iso_date,
    load_toml,
    personal_data_kind,
    read_acceptance,
)

REPO_ROOT: Final = Path(__file__).resolve().parents[3]
REGISTER: Final = "security/threats.toml"
CATALOGUE: Final = "phase 2/SlotSense-AI-Phase-2-Security-Architecture.html"
TASKS: Final = "phase 2/source/tracker"
FIELDS: Final = ("owners", "controls", "evidence", "planned")
ACCEPTANCE: Final = "acceptance"
STATES: Final = ("verified", "partly verified", "planned")
INHERENT_CELL: Final = 5
CONTROLS_CELL: Final = 6
# Security Architecture 1.3: the Critical band (20 to 25) has "No acceptance possible".
CRITICAL_SCORE: Final = 20

_THREAT_ROW: Final = re.compile(r'<tr id="(TH-\d+)">(.*?)</tr>', re.DOTALL)
_CONTROL_LINK: Final = re.compile(r'href="#(CTL-\d+)"')
_SCORE: Final = re.compile(r"= (\d+)\b")
_SECURITY_LEAD: Final = re.compile(r"Security lead \(@[A-Za-z0-9-]+\)")


@dataclass(frozen=True)
class CatalogueThreat:
    controls: frozenset[str]
    # Likelihood times impact before our controls. The residual score assumes they are built and tested.
    inherent: int


@dataclass(frozen=True)
class Checked:
    threats: Mapping[str, Any]
    catalogue: Mapping[str, CatalogueThreat]
    violations: Sequence[Violation]


def read_catalogue(path: Path) -> dict[str, CatalogueThreat]:
    """Each threat id in the Security Architecture's section 4 with its controls and its inherent score."""
    try:
        page = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise RegisterError(f"{path.name}: cannot be read ({type(exc).__name__})") from exc
    rows = {threat: row.split("</td>") for threat, row in _THREAT_ROW.findall(page)}
    if not rows or any(len(cells) <= CONTROLS_CELL for cells in rows.values()):
        raise RegisterError(f"{path.name}: no threat rows found in the expected form")
    catalogue: dict[str, CatalogueThreat] = {}
    for threat, cells in rows.items():
        score = _SCORE.search(cells[INHERENT_CELL])
        if score is None:
            raise RegisterError(f"{path.name}: {threat} has no inherent score in the expected form")
        controls = frozenset(_CONTROL_LINK.findall(cells[CONTROLS_CELL]))
        catalogue[threat] = CatalogueThreat(controls, int(score.group(1)))
    return catalogue


def read_task_ids(folder: Path) -> set[str]:
    files = sorted(folder.glob("tasks-t*.json"))
    if not files:
        raise RegisterError(f"{folder.name}: no task files")
    ids: set[str] = set()
    for path in files:
        try:
            ids |= {task["id"] for task in json.loads(path.read_text(encoding="utf-8"))["tasks"]}
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise RegisterError(f"{path.name}: not the tracker's task list ({type(exc).__name__})") from exc
    return ids


def evidence_problem(root: Path, reference: str) -> str | None:
    """Why `path` or `path::test name` does not point at something in the repository, or None."""
    name, separator, test = reference.partition("::")
    path = (root / name).resolve()
    if not path.is_relative_to(root.resolve()) or not path.is_file():
        return "is not a file in this repository"
    if not separator:
        return None
    if "tests" not in Path(name).parts:
        return "names a test outside a tests folder"
    quoted = re.escape(test)
    pattern = (
        rf"^\s*(?:async )?def {quoted}\("
        if path.suffix == ".py"
        else rf"""\b(?:it|test)\(\s*(["'`]){quoted}\1"""
    )
    found = re.search(pattern, path.read_text(encoding="utf-8"), re.MULTILINE)
    return None if test and found else "names a test that does not exist"


def _strings(value: object) -> list[str] | None:
    if not isinstance(value, list) or not all(isinstance(item, str) and item.strip() for item in value):
        return None
    return value if len(set(value)) == len(value) else None


def check_acceptance(raw: object) -> Iterator[tuple[str, str]]:
    """The rules that do not depend on today's date, so that the check does not start failing overnight."""
    if not isinstance(raw, dict):
        yield ACCEPTANCE, "must be a table"
        return
    _, violations = read_acceptance(raw, ACCEPTANCE, ACCEPTANCE_CEILING_DAYS)
    yield from ((violation.field, violation.problem) for violation in violations)
    texts = {name: raw[name] for name in ("reason", "approver") if isinstance(raw.get(name), str)}
    if "approver" in texts and not _SECURITY_LEAD.fullmatch(texts["approver"]):
        yield f"{ACCEPTANCE}.approver", 'must be the security lead, as "Security lead (@github-handle)"'
    for name, text in texts.items():
        if kind := personal_data_kind(text):
            yield f"{ACCEPTANCE}.{name}", f"holds {kind}"


def check_threat(
    entry: Mapping[str, object],
    mapped: Collection[str],
    roles: Collection[str],
    tasks: Collection[str],
    root: Path,
) -> Iterator[tuple[str, str]]:
    """The (field, problem) pairs of one register entry; `mapped` is the catalogue's control list."""
    yield from ((name, "unknown field") for name in entry if name not in (*FIELDS, ACCEPTANCE))
    lists = {name: _strings(entry.get(name)) for name in FIELDS}
    yield from (
        (name, "must be a list of distinct, non-blank strings")
        for name, value in lists.items()
        if value is None
    )
    owners, controls, evidence, planned = (lists[name] for name in FIELDS)
    if owners == []:
        yield "owners", "needs at least one"
    yield from (("owners", f"{owner} is not in roles") for owner in owners or () if owner not in roles)
    if controls == []:
        yield "controls", "needs at least one"
    elif controls and set(controls) != set(mapped):
        yield "controls", f"the catalogue maps {', '.join(sorted(mapped)) or 'none'}"
    if evidence == [] and planned == []:
        yield "evidence", "needs a test or evidence reference, or a planned task"
    for reference in evidence or ():
        if problem := evidence_problem(root, reference):
            yield "evidence", f"{reference} {problem}"
    yield from (
        ("planned", f"{task} is not a task in the tracker") for task in planned or () if task not in tasks
    )
    if ACCEPTANCE in entry:
        yield from check_acceptance(entry[ACCEPTANCE])


def state(entry: Mapping[str, object]) -> str:
    if not entry.get("evidence"):
        return "planned"
    return "partly verified" if entry.get("planned") else "verified"


def check(root: Path) -> Checked:
    """The register, the catalogue and every broken rule."""
    document = load_toml(root / REGISTER)
    threats, roles = document.get("threats"), _strings(document.get("roles"))
    if not isinstance(threats, dict) or roles is None:
        raise RegisterError(f"{Path(REGISTER).name}: needs a roles list and a [threats.TH-nn] table")
    catalogue = read_catalogue(root / CATALOGUE)
    tasks = read_task_ids(root / TASKS)
    violations = [
        Violation("register", name, "unknown table") for name in document if name not in ("roles", "threats")
    ]
    violations += [
        Violation(threat, "id", "in the catalogue but not in the register")
        for threat in catalogue
        if threat not in threats
    ]
    for threat, entry in threats.items():
        if threat not in catalogue:
            violations.append(Violation(threat, "id", "not in the catalogue"))
        elif not isinstance(entry, dict):
            violations.append(Violation(threat, "entry", "must be a table"))
        else:
            problems = check_threat(entry, catalogue[threat].controls, roles, tasks, root)
            violations += [Violation(threat, field, problem) for field, problem in problems]
    return Checked(threats, catalogue, violations)


def acceptance_gap(acceptance: Mapping[str, date] | None, inherent: int, today: date) -> str | None:
    """Why a threat without a control blocks the release on this day, or None while it is accepted."""
    if inherent >= CRITICAL_SCORE:
        return f"its inherent score of {inherent} is Critical, which cannot be accepted"
    if acceptance is None:
        return "no risk acceptance is recorded"
    # India is ahead of UTC, so an acceptance signed there after midnight is already dated tomorrow.
    if acceptance["accepted_on"] > today + timedelta(days=1):
        return "its risk acceptance starts in the future"
    if today > acceptance["expires_on"]:
        return f"its risk acceptance expired on {acceptance['expires_on']}"
    return None


def release_blockers(checked: Checked, today: date) -> list[Violation]:
    """P7-S04-AC3. Only for a register without violations, whose fields can be read as they are."""
    blockers: list[Violation] = []
    for threat, entry in checked.threats.items():
        if state(entry) != "planned":
            continue
        gap = acceptance_gap(entry.get(ACCEPTANCE), checked.catalogue[threat].inherent, today)
        if gap:
            controls, planned = ", ".join(entry["controls"]), ", ".join(entry["planned"])
            problem = f"none of {controls} has evidence yet (planned: {planned}), and {gap}"
            blockers.append(Violation(threat, "control", problem))
    return blockers


def _check_command(arguments: argparse.Namespace) -> int:
    checked = check(arguments.root)
    for violation in checked.violations:
        print(violation)
    states = Counter(
        state(entry)
        for threat, entry in checked.threats.items()
        if threat in checked.catalogue and isinstance(entry, dict)
    )
    counts = ", ".join(f"{states[name]} {name}" for name in STATES)
    print(
        f"check: {Path(REGISTER).name}: {states.total()} threat(s): {counts}; "
        f"{len(checked.violations)} violation(s)"
    )
    return 1 if checked.violations else 0


def _gate_command(arguments: argparse.Namespace) -> int:
    today: date = arguments.today or datetime.now(UTC).date()
    checked = check(arguments.root)
    name = Path(REGISTER).name
    if checked.violations:
        for violation in checked.violations:
            print(violation)
        print(
            f"gate: {name}: {len(checked.violations)} violation(s); fix the register first; release blocked"
        )
        return 1
    blockers = release_blockers(checked, today)
    for blocker in blockers:
        print(blocker)
    states = Counter(state(entry) for entry in checked.threats.values())
    print(
        f"gate: {name} on {today}: {states.total()} threat(s): {states['verified']} verified, "
        f"{states['partly verified']} partly verified, {states['planned'] - len(blockers)} accepted, "
        f"{len(blockers)} without a control; release {'blocked' if blockers else 'not blocked'}"
    )
    return 1 if blockers else 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    commands = parser.add_subparsers(dest="command", required=True)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--root", type=Path, default=REPO_ROOT, help="repository root")
    command = commands.add_parser(
        "check", parents=[common], help="validate the register against the catalogue and the tracker"
    )
    command.set_defaults(handler=_check_command)
    command = commands.add_parser(
        "gate", parents=[common], help="block the release while a threat has no control and no acceptance"
    )
    command.add_argument("--today", type=iso_date, help="YYYY-MM-DD (default: today's date in UTC)")
    command.set_defaults(handler=_gate_command)
    arguments = parser.parse_args(argv)
    try:
        code: int = arguments.handler(arguments)
    except RegisterError as exc:
        print(f"threat_register: {exc}", file=sys.stderr)
        return 2
    return code


if __name__ == "__main__":
    sys.exit(main())
