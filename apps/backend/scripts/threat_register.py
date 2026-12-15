"""Check that every threat has an owner, its mapped controls and a test or evidence reference (P7-S04-AC2).

    uv run python scripts/threat_register.py check [--root PATH]

The register is security/threats.toml. The catalogue in section 4 of the Security Architecture page is the
record of threat ids and their controls, so the check fails when the two disagree. It also fails when a cited
file or test is not in the repository, or a planned task is not in the tracker. It does not run the tests.

A threat is verified when it has evidence and no planned task left, partly verified when it has both, and
planned when it has only planned tasks.

Exit codes: 0 clean; 1 violations; 2 a usage error, or a file that cannot be read or parsed.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from collections.abc import Collection, Iterator, Mapping, Sequence
from pathlib import Path
from typing import Final

from vuln_register import RegisterError, Violation, load_toml

REPO_ROOT: Final = Path(__file__).resolve().parents[3]
REGISTER: Final = "security/threats.toml"
CATALOGUE: Final = "phase 2/SlotSense-AI-Phase-2-Security-Architecture.html"
TASKS: Final = "phase 2/source/tracker"
FIELDS: Final = ("owners", "controls", "evidence", "planned")
STATES: Final = ("verified", "partly verified", "planned")
CONTROLS_CELL: Final = 6

_THREAT_ROW: Final = re.compile(r'<tr id="(TH-\d+)">(.*?)</tr>', re.DOTALL)
_CONTROL_LINK: Final = re.compile(r'href="#(CTL-\d+)"')


def read_catalogue(path: Path) -> dict[str, set[str]]:
    """Each threat id in the Security Architecture's section 4 with the controls in its Controls cell."""
    try:
        page = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise RegisterError(f"{path.name}: cannot be read ({type(exc).__name__})") from exc
    rows = {threat: row.split("</td>") for threat, row in _THREAT_ROW.findall(page)}
    if not rows or any(len(cells) <= CONTROLS_CELL for cells in rows.values()):
        raise RegisterError(f"{path.name}: no threat rows found in the expected form")
    return {threat: set(_CONTROL_LINK.findall(cells[CONTROLS_CELL])) for threat, cells in rows.items()}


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


def check_threat(
    entry: Mapping[str, object],
    mapped: Collection[str],
    roles: Collection[str],
    tasks: Collection[str],
    root: Path,
) -> Iterator[tuple[str, str]]:
    """The (field, problem) pairs of one register entry; `mapped` is the catalogue's control list."""
    yield from ((name, "unknown field") for name in entry if name not in FIELDS)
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


def state(entry: Mapping[str, object]) -> str:
    if not entry.get("evidence"):
        return "planned"
    return "partly verified" if entry.get("planned") else "verified"


def check(root: Path) -> tuple[Counter[str], list[Violation]]:
    """How many threats are in each state, and every broken rule."""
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
    states: Counter[str] = Counter()
    for threat, entry in threats.items():
        if threat not in catalogue:
            violations.append(Violation(threat, "id", "not in the catalogue"))
        elif not isinstance(entry, dict):
            violations.append(Violation(threat, "entry", "must be a table"))
        else:
            states[state(entry)] += 1
            problems = check_threat(entry, catalogue[threat], roles, tasks, root)
            violations += [Violation(threat, field, problem) for field, problem in problems]
    return states, violations


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    commands = parser.add_subparsers(dest="command", required=True)
    command = commands.add_parser("check", help="validate the register against the catalogue and the tracker")
    command.add_argument("--root", type=Path, default=REPO_ROOT, help="repository root")
    arguments = parser.parse_args(argv)
    try:
        states, violations = check(arguments.root)
    except RegisterError as exc:
        print(f"threat_register: {exc}", file=sys.stderr)
        return 2
    for violation in violations:
        print(violation)
    counts = ", ".join(f"{states[name]} {name}" for name in STATES)
    total = states.total()
    print(f"check: {Path(REGISTER).name}: {total} threat(s): {counts}; {len(violations)} violation(s)")
    return 1 if violations else 0


if __name__ == "__main__":
    sys.exit(main())
