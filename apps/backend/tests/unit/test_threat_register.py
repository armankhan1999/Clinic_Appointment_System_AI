"""Threat register checks and release gate (P7-S04-T02, P7-S04-T03; P7-S04-AC2, P7-S04-AC3).

Every test builds a small repository in tmp_path, except the last one, which checks the live
security/threats.toml against this repository.
"""

import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from threat_register import CATALOGUE, REGISTER, TASKS, main

CATALOGUE_PAGE = """
<tr><td><a href="#TH-01">TH-01</a> summary row, not a catalogue row</td></tr>
<tr id="TH-01"><td class="id">TH-01</td><td>D</td><td>Flood. See <a href="#CTL-99">CTL-99</a>.</td><td>4</td>
<td>5</td><td>4&times;5 = 20 <span>Critical</span></td>
<td><a href="#CTL-01">CTL-01</a>, <a href="#CTL-02">CTL-02</a></td><td>Low</td><td></td></tr>
<tr id="TH-02"><td class="id">TH-02</td><td>S</td><td>Forged webhook.</td><td>4</td>
<td>4</td><td>4&times;4 = 16 <span>High</span></td>
<td><a href="#CTL-02">CTL-02</a></td><td>2&times;4 = 8</td><td></td></tr>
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


def acceptance(**changes: object) -> Entry:
    record: Entry = {
        "reason": "No hospital uses the feature yet",
        "approver": "Security lead (@sec-lead)",
        "accepted_on": date(2026, 12, 1),
        "expires_on": date(2027, 3, 1),
    }
    record.update(changes)
    return {name: value for name, value in record.items() if value is not None}


def toml(value: object) -> str:
    if isinstance(value, dict):
        return "{ " + ", ".join(f"{name} = {toml(item)}" for name, item in value.items()) + " }"
    return value.isoformat() if isinstance(value, date) else json.dumps(value)


def repository(root: Path, threats: dict[str, Entry], *, extra: str = "") -> Path:
    """A repository with two catalogue threats, two tracker tasks, two test files and this register."""
    lines = ['roles = ["Backend lead", "Security lead"]', extra]
    for threat_id, fields in threats.items():
        lines.append(f"[threats.{threat_id}]")
        lines += [f"{name} = {toml(value)}" for name, value in fields.items()]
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


def gate(
    capsys: pytest.CaptureFixture[str], root: Path, today: str | None = "2026-12-16"
) -> tuple[int, str, str]:
    code = main(["gate", "--root", str(root), *(["--today", today] if today else [])])
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def with_proven_first(root: Path, **changes: object) -> Path:
    """TH-01 has a test for part of its controls; TH-02 (inherent score 16) carries the change under test."""
    first = entry(controls=["CTL-01", "CTL-02"], evidence=[f"{PYTEST_FILE}::test_floods_are_throttled"])
    return repository(root, {"TH-01": first, "TH-02": entry(**changes)})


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


def test_ac3_a_threat_whose_controls_are_only_named_or_planned_blocks_the_release(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, out, _ = gate(capsys, with_proven_first(tmp_path))

    assert code == 1
    assert out == (
        "TH-02 control: none of CTL-02 has evidence yet (planned: P4-S04-T08), "
        "and no risk acceptance is recorded\n"
        "gate: threats.toml on 2026-12-16: 2 threat(s): 0 verified, 1 partly verified, 0 accepted, "
        "1 without a control; release blocked\n"
    )


def test_ac3_a_threat_with_evidence_for_part_of_its_controls_does_not_block(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    proven = [f"{PYTEST_FILE}::test_forged_webhooks_are_refused"]

    code, out, _ = gate(capsys, with_proven_first(tmp_path, evidence=proven, planned=[]))

    assert code == 0
    assert out == (
        "gate: threats.toml on 2026-12-16: 2 threat(s): 1 verified, 1 partly verified, 0 accepted, "
        "0 without a control; release not blocked\n"
    )


@pytest.mark.parametrize(
    "today",
    ["2026-11-30", "2026-12-01", "2027-03-01"],
    ids=["already-the-next-day-in-india", "first-day", "last-day"],
)
def test_ac3_a_current_acceptance_by_the_security_lead_unblocks_the_release(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], today: str
) -> None:
    code, out, _ = gate(capsys, with_proven_first(tmp_path, acceptance=acceptance()), today)

    assert code == 0
    assert "1 accepted, 0 without a control; release not blocked" in out


@pytest.mark.parametrize(
    ("today", "problem"),
    [
        ("2027-03-02", "its risk acceptance expired on 2027-03-01"),
        ("2026-11-29", "its risk acceptance starts in the future"),
    ],
)
def test_ac3_an_acceptance_outside_its_dates_does_not_unblock_the_release(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], today: str, problem: str
) -> None:
    code, out, _ = gate(capsys, with_proven_first(tmp_path, acceptance=acceptance()), today)

    assert code == 1
    assert f"(planned: P4-S04-T08), and {problem}\n" in out
    assert "0 accepted, 1 without a control; release blocked" in out


def test_a_critical_threat_without_a_control_cannot_be_accepted(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Security Architecture 1.3: a score of 20 or more has no acceptance possible."""
    root = repository(
        tmp_path,
        {
            "TH-01": entry(controls=["CTL-01", "CTL-02"], acceptance=acceptance()),
            "TH-02": entry(acceptance=acceptance()),
        },
    )

    code, out, _ = gate(capsys, root)

    assert code == 1
    assert "TH-01 control: none of CTL-01, CTL-02 has evidence yet" in out
    assert "and its inherent score of 20 is Critical, which cannot be accepted" in out
    assert "1 accepted, 1 without a control; release blocked" in out


def test_the_gate_uses_todays_date_in_utc_by_default(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    today = datetime.now(UTC).date()
    month = timedelta(days=30)
    current = acceptance(accepted_on=today - month, expires_on=today + month)
    expired = acceptance(accepted_on=today - 2 * month, expires_on=today - month)

    assert gate(capsys, with_proven_first(tmp_path / "current", acceptance=current), None)[0] == 0
    assert gate(capsys, with_proven_first(tmp_path / "expired", acceptance=expired), None)[0] == 1


def test_a_register_that_breaks_a_rule_blocks_the_release(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Every threat names evidence, but one cites a test that is gone, so the register proves nothing."""
    root = with_proven_first(tmp_path, evidence=[f"{PYTEST_FILE}::test_deleted"])

    code, out, _ = gate(capsys, root)

    assert code == 1
    assert f"TH-02 evidence: {PYTEST_FILE}::test_deleted names a test that does not exist" in out
    assert out.endswith("gate: threats.toml: 1 violation(s); fix the register first; release blocked\n")


@pytest.mark.parametrize(
    ("value", "message"),
    [
        ("yes", "acceptance: must be a table"),
        (acceptance(reason=None), "acceptance.reason: required"),
        (acceptance(reason=" "), "acceptance.reason: required, must not be blank"),
        (acceptance(reason="<why>"), "acceptance.reason: still holds the template placeholder"),
        (acceptance(reason="Agreed with a@b.example"), "acceptance.reason: holds an email address"),
        (acceptance(approver=None), "acceptance.approver: required"),
        (acceptance(approver="Security lead"), "acceptance.approver: must be the security lead"),
        (acceptance(approver="Security lead (@)"), "acceptance.approver: must be the security lead"),
        (acceptance(approver="Backend lead (@dev)"), "acceptance.approver: must be the security lead"),
        (acceptance(approver="Not the Security lead (@x)"), "acceptance.approver: must be the security lead"),
        (acceptance(approver="Security lead (@x) is away"), "acceptance.approver: must be the security lead"),
        (acceptance(expires_on=None), "acceptance.expires_on: required"),
        (acceptance(expires_on="2027-03-01"), "acceptance.expires_on: must be a date (YYYY-MM-DD)"),
        (acceptance(expires_on=date(2026, 12, 1)), "acceptance.expires_on: must be after accepted_on"),
        (acceptance(expires_on=date(2027, 3, 2)), "acceptance.expires_on: must be at most 90 days after"),
        (acceptance(note="x"), "acceptance.note: unknown field"),
    ],
)
def test_an_incomplete_or_over_long_acceptance_fails_the_check_and_the_gate(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], value: object, message: str
) -> None:
    root = with_proven_first(tmp_path, acceptance=value)

    code, out, _ = check(capsys, root)
    gate_code, gate_out, _ = gate(capsys, root)

    assert (code, gate_code) == (1, 1)
    assert f"TH-02 {message}" in out
    assert f"TH-02 {message}" in gate_out


def test_a_complete_acceptance_passes_the_check_whatever_its_dates(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The check runs in every backend build, so only the gate looks at today's date."""
    old = acceptance(accepted_on=date(2020, 1, 1), expires_on=date(2020, 3, 31))

    code, out, _ = check(capsys, with_proven_first(tmp_path, acceptance=old))

    assert code == 0, out


@pytest.mark.parametrize("today", ["20261216", "2026-02-30", "tomorrow"])
def test_a_date_that_is_not_a_calendar_date_exits_2(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], today: str
) -> None:
    with pytest.raises(SystemExit) as raised:
        gate(capsys, with_proven_first(tmp_path), today)

    assert raised.value.code == 2
    capsys.readouterr()


@pytest.mark.parametrize("command", ["check", "gate"])
@pytest.mark.parametrize(
    ("broken", "content", "message"),
    [
        (REGISTER, None, "threats.toml: file not found"),
        (REGISTER, "[threats.TH-01]\n[threats.TH-01]", "threats.toml: not valid TOML"),
        (REGISTER, "threats = []", "threats.toml: needs a roles list and a [threats.TH-nn] table"),
        (CATALOGUE, None, "SlotSense-AI-Phase-2-Security-Architecture.html: cannot be read"),
        (CATALOGUE, "<p>moved</p>", "SlotSense-AI-Phase-2-Security-Architecture.html: no threat rows found"),
        (
            CATALOGUE,
            CATALOGUE_PAGE.replace("4&times;4 = 16", "High"),
            "SlotSense-AI-Phase-2-Security-Architecture.html: TH-02 has no inherent score",
        ),
        (f"{TASKS}/tasks-t1.json", "{", "tasks-t1.json: not the tracker's task list"),
    ],
)
def test_a_source_that_cannot_be_read_exits_2(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    command: str,
    broken: str,
    content: str | None,
    message: str,
) -> None:
    root = with_second(tmp_path)
    if content is None:
        (root / broken).unlink()
    else:
        (root / broken).write_text(content, encoding="utf-8")

    code, out, err = (check if command == "check" else gate)(capsys, root)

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
