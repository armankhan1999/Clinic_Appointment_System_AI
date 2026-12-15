"""Threat register checks (P7-S04-T02, P7-S04-AC2).

Every test builds a small repository in tmp_path, except the last one, which checks the live
security/threats.toml against this repository.
"""

import json
from pathlib import Path

import pytest
from threat_register import CATALOGUE, REGISTER, TASKS, main

CATALOGUE_PAGE = """
<tr><td><a href="#TH-01">TH-01</a> summary row, not a catalogue row</td></tr>
<tr id="TH-01"><td class="id">TH-01</td><td>D</td><td>Flood. See <a href="#CTL-99">CTL-99</a>.</td><td>4</td>
<td>4</td><td>High</td><td><a href="#CTL-01">CTL-01</a>, <a href="#CTL-02">CTL-02</a></td><td>Low</td>
<td></td></tr>
<tr id="TH-02"><td class="id">TH-02</td><td>S</td><td>Forged webhook.</td><td>4</td>
<td>4</td><td>High</td><td><a href="#CTL-02">CTL-02</a></td><td>Low</td><td></td></tr>
"""
PYTHON_TESTS = """
def test_forged_webhooks_are_refused() -> None: ...

async def test_floods_are_throttled() -> None: ...

# def test_commented_out() -> None: ...
"""
WEB_TESTS = """
it("shows markup as text", () => {});
it.skip("is not running", () => {});
"""
PYTEST_FILE = "apps/backend/tests/unit/test_hooks.py"
WEB_FILE = "apps/web/tests/unit/text.test.tsx"

Entry = dict[str, object]


def entry(**changes: object) -> Entry:
    record: Entry = {
        "owners": ["Backend lead"],
        "controls": ["CTL-02"],
        "evidence": [],
        "planned": ["P4-S04-T08"],
    }
    record.update(changes)
    return {name: value for name, value in record.items() if value is not None}


def repository(root: Path, threats: dict[str, Entry], *, extra: str = "") -> Path:
    """A repository with two catalogue threats, two tracker tasks, two test files and this register."""
    lines = ['roles = ["Backend lead", "Security lead"]', extra]
    for threat_id, fields in threats.items():
        lines.append(f"[threats.{threat_id}]")
        lines += [f"{name} = {json.dumps(value)}" for name, value in fields.items()]
    files = {
        REGISTER: "\n".join(lines),
        CATALOGUE: CATALOGUE_PAGE,
        f"{TASKS}/tasks-t1.json": json.dumps({"tasks": [{"id": "P4-S04-T08"}]}),
        f"{TASKS}/tasks-t2.json": json.dumps({"tasks": [{"id": "P1-S04-T04"}]}),
        PYTEST_FILE: PYTHON_TESTS,
        WEB_FILE: WEB_TESTS,
        "docs/drill.md": "Drill record",
        "apps/backend/src/hooks.py": "def verify() -> None: ...",
    }
    for name, content in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    return root


def with_second(root: Path, **changes: object) -> Path:
    """TH-01 is valid; TH-02 carries the change under test."""
    return repository(root, {"TH-01": entry(controls=["CTL-01", "CTL-02"]), "TH-02": entry(**changes)})


def check(capsys: pytest.CaptureFixture[str], root: Path) -> tuple[int, str, str]:
    code = main(["check", "--root", str(root)])
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def test_a_complete_register_passes_and_counts_each_state(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    proven = [f"{PYTEST_FILE}::test_forged_webhooks_are_refused", f"{WEB_FILE}::shows markup as text"]
    root = repository(
        tmp_path,
        {
            "TH-01": entry(
                controls=["CTL-02", "CTL-01"], evidence=[f"{PYTEST_FILE}::test_floods_are_throttled"]
            ),
            "TH-02": entry(evidence=[*proven, "docs/drill.md"], planned=[]),
        },
    )

    code, out, _ = check(capsys, root)

    assert (code, out) == (
        0,
        "check: threats.toml: 2 threat(s): 1 verified, 1 partly verified, 0 planned; 0 violation(s)\n",
    )


def test_a_threat_with_only_a_planned_task_is_counted_as_planned_never_as_verified(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, out, _ = check(capsys, with_second(tmp_path))

    assert code == 0
    assert "0 verified, 0 partly verified, 2 planned" in out


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"owners": []}, "owners: needs at least one"),
        ({"owners": None}, "owners: must be a list of distinct, non-blank strings"),
        ({"owners": [" "]}, "owners: must be a list of distinct, non-blank strings"),
        ({"owners": "Backend lead"}, "owners: must be a list of distinct, non-blank strings"),
        ({"owners": ["TBD"]}, "owners: TBD is not in roles"),
        ({"controls": []}, "controls: needs at least one"),
        ({"controls": None}, "controls: must be a list of distinct, non-blank strings"),
        ({"evidence": [], "planned": []}, "evidence: needs a test or evidence reference, or a planned task"),
    ],
    ids=["no-owner", "owner-missing", "owner-blank", "owner-not-a-list", "owner-unknown", "no-control",
         "control-missing", "no-evidence"],
)  # fmt: skip
def test_ac2_a_threat_without_an_owner_a_control_or_evidence_fails(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], changes: Entry, message: str
) -> None:
    code, out, _ = check(capsys, with_second(tmp_path, **changes))

    assert code == 1
    assert f"TH-02 {message}" in out


@pytest.mark.parametrize(
    ("reference", "problem"),
    [
        ("apps/backend/tests/unit/test_gone.py::test_x", "is not a file in this repository"),
        ("docs", "is not a file in this repository"),
        ("../outside.md", "is not a file in this repository"),
        (f"{PYTEST_FILE}::test_deleted", "names a test that does not exist"),
        (f"{PYTEST_FILE}::test_floods", "names a test that does not exist"),
        (f"{PYTEST_FILE}::test_commented_out", "names a test that does not exist"),
        (f"{PYTEST_FILE}::", "names a test that does not exist"),
        (f"{WEB_FILE}::is not running", "names a test that does not exist"),
        ("apps/backend/src/hooks.py::verify", "names a test outside a tests folder"),
    ],
)
def test_evidence_that_does_not_exist_fails(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], reference: str, problem: str
) -> None:
    root = with_second(tmp_path / "repository", evidence=[reference])
    (tmp_path / "outside.md").write_text("not ours", encoding="utf-8")

    code, out, _ = check(capsys, root)

    assert code == 1
    assert f"TH-02 evidence: {reference} {problem}" in out


def test_a_planned_task_that_is_not_in_the_tracker_fails(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, out, _ = check(capsys, with_second(tmp_path, planned=["P1-S04-T04", "P4-S04-T99"]))

    assert code == 1
    assert "TH-02 planned: P4-S04-T99 is not a task in the tracker" in out
    assert "P1-S04-T04" not in out


def test_a_catalogue_threat_missing_from_the_register_fails(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, out, _ = check(capsys, repository(tmp_path, {"TH-02": entry()}))

    assert code == 1
    assert "TH-01 id: in the catalogue but not in the register" in out


def test_a_register_threat_missing_from_the_catalogue_fails(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    threats = {"TH-01": entry(controls=["CTL-01", "CTL-02"]), "TH-02": entry(), "TH-03": entry()}

    code, out, _ = check(capsys, repository(tmp_path, threats))

    assert code == 1
    assert "TH-03 id: not in the catalogue" in out


def test_controls_that_differ_from_the_catalogue_fail(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, out, _ = check(capsys, with_second(tmp_path, controls=["CTL-01"]))

    assert code == 1
    assert "TH-02 controls: the catalogue maps CTL-02" in out


def test_an_unknown_field_or_table_fails(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    threats = {"TH-01": entry(controls=["CTL-01", "CTL-02"]), "TH-02": entry(status="verified")}

    code, out, _ = check(capsys, repository(tmp_path, threats, extra="[policy]"))

    assert code == 1
    assert "TH-02 status: unknown field" in out
    assert "register policy: unknown table" in out


def test_an_entry_that_is_not_a_table_fails(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    root = with_second(tmp_path)
    register = root / REGISTER
    register.write_text('roles = []\nthreats = { TH-01 = 1, TH-02 = "planned" }', encoding="utf-8")

    code, out, _ = check(capsys, root)

    assert code == 1
    assert "TH-01 entry: must be a table" in out
    assert "0 threat(s)" in out


@pytest.mark.parametrize(
    ("broken", "content", "message"),
    [
        (REGISTER, None, "threats.toml: file not found"),
        (REGISTER, "[threats.TH-01]\n[threats.TH-01]", "threats.toml: not valid TOML"),
        (REGISTER, "threats = []", "threats.toml: needs a roles list and a [threats.TH-nn] table"),
        (CATALOGUE, None, "SlotSense-AI-Phase-2-Security-Architecture.html: cannot be read"),
        (CATALOGUE, "<p>moved</p>", "SlotSense-AI-Phase-2-Security-Architecture.html: no threat rows found"),
        (f"{TASKS}/tasks-t1.json", "{", "tasks-t1.json: not the tracker's task list"),
    ],
)
def test_a_source_that_cannot_be_read_exits_2(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], broken: str, content: str | None, message: str
) -> None:
    root = with_second(tmp_path)
    if content is None:
        (root / broken).unlink()
    else:
        (root / broken).write_text(content, encoding="utf-8")

    code, out, err = check(capsys, root)

    assert (code, out) == (2, "")
    assert message in err


def test_a_tracker_without_task_files_exits_2(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    root = with_second(tmp_path)
    for path in (root / TASKS).iterdir():
        path.unlink()

    code, _, err = check(capsys, root)

    assert code == 2
    assert "no task files" in err


def test_a_command_is_required(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as raised:
        main([])

    assert raised.value.code == 2
    capsys.readouterr()


def test_the_live_register_passes(capsys: pytest.CaptureFixture[str]) -> None:
    """P7-S04-AC2 on this repository: CI fails when a threat, a control list or a cited test moves."""
    code = main(["check"])

    assert code == 0, capsys.readouterr().out
