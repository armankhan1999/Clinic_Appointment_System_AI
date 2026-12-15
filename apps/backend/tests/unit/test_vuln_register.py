"""Vulnerability register checks (P7-S08-T02, T03, T04).

Every test writes its own register to tmp_path, except the last two, which check the live
security/vulnerabilities.toml and its template.
"""

import io
import json
import re
import sys
import tomllib
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from vuln_register import (
    ENGINEERING_LEAD,
    REGISTER_PATH,
    OverdueNotice,
    StreamNotifier,
    due_date,
    find_overdue,
    main,
    notify_overdue,
    parse_policy,
    personal_data_kind,
    validate,
)

TEMPLATE_PATH = REGISTER_PATH.with_name("vulnerabilities.template.toml")
FOUND_ON = date(2026, 12, 15)

POLICY = """
[policy]
deadline_days = { critical = 7, high = 30, medium = 90, low = 180 }
max_acceptance_days = 90
severities = ["critical", "high", "medium", "low"]
statuses = ["open", "fixing", "fixed", "verified", "accepted", "false-positive", "duplicate"]
sources = ["ci-dependency", "dast", "review", "advisory"]
"""


class Drop:
    """Marks a field to leave out of a fixture finding."""


DROP = Drop()


class Raw:
    """A value written to the fixture as literal TOML, such as a local date-time."""

    def __init__(self, text: str) -> None:
        self.text = text


def finding(**changes: object) -> dict[str, object]:
    record: dict[str, object] = {
        "id": "VULN-0001",
        "title": "Booking API reschedule skips the branch scope check",
        "source": "review",
        "source_ref": "P2-S05-T05 security review, finding M1",
        "component": "booking",
        "severity": "medium",
        "severity_note": "",
        "unauthenticated": False,
        "personal_data": True,
        "owner": "backend engineer",
        "found_on": FOUND_ON,
        "recorded_on": FOUND_ON,
        "due_on": date(2027, 3, 15),
        "status": "open",
        "fix_ref": "",
        "threats": ["TH-21"],
        "controls": ["CTL-16"],
        "incident": "",
    }
    for key, value in changes.items():
        if isinstance(value, Drop):
            record.pop(key, None)
        else:
            record[key] = value
    return record


def acceptance(
    days: int = 90, accepted_on: date = date(2026, 12, 16), **changes: object
) -> dict[str, object]:
    record: dict[str, object] = {
        "reason": "Reachable only from the operator network, and the gateway rule blocks the pattern",
        "approver": "security lead (@sec-lead)",
        "accepted_on": accepted_on,
        "expires_on": accepted_on + timedelta(days=days),
    }
    for key, value in changes.items():
        if isinstance(value, Drop):
            record.pop(key, None)
        else:
            record[key] = value
    return record


def toml_value(value: object) -> str:
    if isinstance(value, Raw):
        return value.text
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int | float):
        return repr(value)
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, str):
        return json.dumps(value)
    if isinstance(value, list):
        return "[" + ", ".join(toml_value(item) for item in value) + "]"
    if isinstance(value, dict):
        return (
            "{ " + ", ".join(f"{json.dumps(key)} = {toml_value(item)}" for key, item in value.items()) + " }"
        )
    raise TypeError(type(value).__name__)


def write(tmp_path: Path, *findings: dict[str, object], policy: str = POLICY) -> Path:
    blocks = [policy]
    for record in findings:
        lines = [
            "[[finding]]",
            *(f"{json.dumps(key)} = {toml_value(value)}" for key, value in record.items()),
        ]
        blocks.append("\n".join(lines))
    path = tmp_path / "vulnerabilities.toml"
    path.write_text("\n\n".join(blocks) + "\n", encoding="utf-8")
    return path


def suppression(**changes: object) -> dict[str, object]:
    record: dict[str, object] = {
        "tool": "trivy",
        "rule": "CVE-2026-00000",
        "fingerprint": "9f86d081884c7d659a2feaa0c55ad015",
        "reason": "The vulnerable function is never imported; the scanner matches the package name only",
        "approver": "security reviewer (@sec-reviewer)",
        "approved_on": date(2026, 12, 15),
        "expires_on": date(2027, 3, 15),
        "register_id": "VULN-0001",
    }
    for key, value in changes.items():
        if isinstance(value, Drop):
            record.pop(key, None)
        else:
            record[key] = value
    return record


def write_suppressions(tmp_path: Path, *entries: dict[str, object]) -> Path:
    blocks = []
    for record in entries:
        lines = ["[[suppression]]", *(f"{key} = {toml_value(value)}" for key, value in record.items())]
        blocks.append("\n".join(lines))
    path = tmp_path / "suppressions.toml"
    path.write_text("\n\n".join(blocks) + "\n", encoding="utf-8")
    return path


def run(capsys: pytest.CaptureFixture[str], *argv: str) -> tuple[int, str, str]:
    code = main(list(argv))
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def check(capsys: pytest.CaptureFixture[str], path: Path, today: str = "2026-12-15") -> tuple[int, str]:
    code, out, _ = run(capsys, "check", "--register", str(path), "--today", today)
    return code, out


# P7-S08-AC1: a new finding gets a severity, an owner and the due date for its severity.


@pytest.mark.parametrize(
    ("severity", "due_on"),
    [
        ("critical", date(2026, 12, 22)),
        ("high", date(2027, 1, 14)),
        ("medium", date(2027, 3, 15)),
        ("low", date(2027, 6, 13)),
    ],
)
def test_ac1_new_finding_gets_severity_owner_and_the_due_date_of_its_severity(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], severity: str, due_on: date
) -> None:
    policy, problems = parse_policy(tomllib.loads(POLICY)["policy"])
    assert problems == []
    assert policy is not None
    assert due_date(policy, severity, FOUND_ON) == due_on

    code, out = check(capsys, write(tmp_path, finding(severity=severity, due_on=due_on)))

    assert code == 0
    assert "vulnerabilities.toml: 1 finding(s)" in out
    assert "0 violation(s)" in out


def test_ac1_due_date_that_does_not_follow_the_severity_is_rejected(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, out = check(capsys, write(tmp_path, finding(severity="high", due_on=date(2027, 3, 15))))

    assert code == 1
    assert "VULN-0001 due_on: must be 2027-01-14 (found_on plus 30 days for high)" in out


@pytest.mark.parametrize(
    "field",
    [
        "id",
        "title",
        "source",
        "source_ref",
        "component",
        "severity",
        "unauthenticated",
        "personal_data",
        "owner",
        "found_on",
        "recorded_on",
        "due_on",
        "status",
    ],
)
def test_ac1_finding_without_a_required_field_is_rejected(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], field: str
) -> None:
    code, out = check(capsys, write(tmp_path, finding(**{field: DROP})))

    assert code == 1
    where = "finding 1" if field == "id" else "VULN-0001"
    assert f"{where} {field}: required" in out


@pytest.mark.parametrize("owner", ["", "   ", "<role or GitHub handle>"])
def test_ac1_blank_or_placeholder_owner_is_rejected(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], owner: str
) -> None:
    code, out = check(capsys, write(tmp_path, finding(owner=owner)))

    assert code == 1
    assert "VULN-0001 owner:" in out


# P7-S08-AC2: a finding past its due date notifies its owner and the lead and is in the weekly report.


def overdue_high() -> dict[str, object]:
    return finding(id="VULN-0003", severity="high", due_on=date(2027, 1, 14))


def test_ac2_finding_past_due_is_listed_and_notifies_its_owner_and_the_lead(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = write(tmp_path, overdue_high(), finding(id="VULN-0004"))

    code, out, _ = run(capsys, "overdue", "--register", str(path), "--today", "2027-01-20")

    assert code == 1
    assert "VULN-0003 high: open, owner backend engineer, due 2027-01-14, 6 day(s) overdue" in out
    assert (
        "notice to backend engineer and engineering lead: VULN-0003 (high) "
        '"Booking API reschedule skips the branch scope check" is 6 day(s) overdue (due 2027-01-14)'
    ) in out
    assert "VULN-0004" not in out
    assert "overdue: 1 finding(s) past due on 2027-01-20" in out


def test_ac2_finding_due_today_is_not_overdue(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = write(tmp_path, overdue_high())

    code, out, _ = run(capsys, "overdue", "--register", str(path), "--today", "2027-01-14")

    assert code == 0
    assert "overdue: 0 finding(s) past due on 2027-01-14" in out
    assert "notice to" not in out


@pytest.mark.parametrize(
    "changes",
    [
        {"status": "fixed", "fix_ref": "pull request 42", "fixed_on": date(2027, 1, 10)},
        {
            "status": "verified",
            "fix_ref": "pull request 42",
            "fixed_on": date(2027, 1, 10),
            "verified_on": date(2027, 1, 12),
        },
        {"status": "false-positive", "severity_note": "suppressed: the scanner matched a test fixture"},
        {"status": "duplicate"},
        {"status": "accepted", "acceptance": acceptance(days=90, accepted_on=date(2027, 1, 10))},
    ],
)
def test_ac2_closed_and_accepted_findings_are_not_overdue(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], changes: dict[str, object]
) -> None:
    path = write(tmp_path, finding(severity="high", due_on=date(2027, 1, 14), **changes))

    code, out, _ = run(capsys, "overdue", "--register", str(path), "--today", "2027-02-01")

    assert code == 0
    assert "overdue: 0 finding(s)" in out


def test_ac2_expired_acceptance_makes_the_finding_overdue_from_its_expiry(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = write(tmp_path, finding(status="accepted", acceptance=acceptance(days=30)))

    code, out, _ = run(capsys, "overdue", "--register", str(path), "--today", "2027-01-20")

    assert code == 1
    assert (
        "VULN-0001 medium: accepted (expired), owner backend engineer, due 2027-01-15, 5 day(s) overdue"
        in out
    )


def test_ac2_reopened_finding_gets_its_original_due_date_back(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An acceptance left in place must not keep extending the deadline of a finding that is open again."""
    path = write(tmp_path, finding(status="open", acceptance=acceptance(accepted_on=date(2027, 3, 1))))

    code, out, _ = run(capsys, "overdue", "--register", str(path), "--today", "2027-03-20")

    assert code == 1
    assert "VULN-0001 medium: open, owner backend engineer, due 2027-03-15, 5 day(s) overdue" in out


def test_ac2_notices_can_be_written_to_a_file(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = write(tmp_path, overdue_high())
    notices = tmp_path / "notices.txt"

    code, out, _ = run(
        capsys, "overdue", "--register", str(path), "--today", "2027-01-20", "--notices", str(notices)
    )

    assert code == 1
    assert "notice to" not in out
    assert "notices: notices.txt" in out
    written = notices.read_text(encoding="utf-8")
    assert written.startswith("notice to backend engineer and engineering lead: VULN-0003 (high)")
    assert written.count("\n") == 1


def test_ac2_notifier_port_gets_one_notice_per_overdue_finding(tmp_path: Path) -> None:
    class RecordingNotifier:
        def __init__(self) -> None:
            self.notices: list[OverdueNotice] = []

        def notify(self, notice: OverdueNotice) -> None:
            self.notices.append(notice)

    path = write(
        tmp_path, overdue_high(), finding(id="VULN-0004", severity="critical", due_on=date(2026, 12, 22))
    )
    with path.open("rb") as handle:
        result = validate(tomllib.load(handle))
    assert result.violations == ()
    notifier = RecordingNotifier()

    sent = notify_overdue(find_overdue(result.findings, date(2027, 1, 20)), notifier)

    assert sent == 2
    assert [(n.finding_id, n.owner, n.lead, n.days_overdue) for n in notifier.notices] == [
        ("VULN-0004", "backend engineer", ENGINEERING_LEAD, 29),
        ("VULN-0003", "backend engineer", ENGINEERING_LEAD, 6),
    ]
    assert notifier.notices[1].title == "Booking API reschedule skips the branch scope check"


def test_ac2_local_notifier_keeps_each_notice_on_one_line() -> None:
    stream = io.StringIO()
    notice = OverdueNotice(
        finding_id="VULN-0009",
        title="First line\n::error::second line\x1b[31m",
        severity="low",
        owner="frontend engineer",
        lead=ENGINEERING_LEAD,
        due_on=date(2027, 1, 1),
        days_overdue=3,
    )

    StreamNotifier(stream).notify(notice)

    text = stream.getvalue()
    assert text.count("\n") == 1
    assert "\x1b" not in text
    assert '"First line ::error::second line[31m"' in text


def test_ac2_overdue_finding_appears_in_the_weekly_report(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = write(tmp_path, overdue_high(), finding(id="VULN-0004", severity="low", due_on=date(2027, 6, 13)))

    code, out, _ = run(capsys, "report", "--register", str(path), "--today", "2027-01-20")

    assert code == 1
    assert out.startswith("# Vulnerability register: weekly report, 2027-01-20\n")
    overdue = out.split("## Overdue", 1)[1].split("##", 1)[0]
    assert "| ID | Severity | Title | Owner | Status | Due | Days overdue |" in overdue
    assert (
        "| VULN-0003 | high | Booking API reschedule skips the branch scope check | backend engineer | open "
        "| 2027-01-14 | 6 |"
    ) in overdue
    assert "VULN-0004" not in overdue
    not_due = out.split("## Open, not yet due", 1)[1].split("##", 1)[0]
    assert "| VULN-0004 | low |" in not_due
    assert "| 2027-06-13 | 144 |" in not_due
    assert "| high | 1 | 0 | 0 |" in out


def test_ac2_weekly_report_with_nothing_overdue_exits_zero_and_can_go_to_a_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = write(tmp_path, finding(status="accepted", acceptance=acceptance(days=60)))
    report = tmp_path / "weekly.md"

    code, out, _ = run(
        capsys, "report", "--register", str(path), "--today", "2027-01-20", "--out", str(report)
    )

    assert code == 0
    assert out == ""
    text = report.read_text(encoding="utf-8")
    assert "No finding is past its due date." in text
    accepted = text.split("## Accepted risks", 1)[1]
    assert "| VULN-0001 | medium |" in accepted
    assert "| 2027-02-14 | 25 |" in accepted


def test_ac2_weekly_report_escapes_markdown_in_titles(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = write(
        tmp_path,
        finding(
            id="VULN-0003", title="Console | export <script> & co", severity="high", due_on=date(2027, 1, 14)
        ),
    )

    _, out, _ = run(capsys, "report", "--register", str(path), "--today", "2027-01-20")

    assert "| Console \\| export &lt;script&gt; &amp; co |" in out
    assert "<script>" not in out


@pytest.mark.parametrize("command", ["overdue", "report"])
def test_ac2_titles_outside_the_console_code_page_are_written_as_utf8(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, command: str
) -> None:
    title = "Export \u2192 \u0938\u0941\u0930\u0915\u094d\u0937\u093e"
    path = write(tmp_path, finding(title=title, severity="high", due_on=date(2027, 1, 14)))
    raw = io.BytesIO()
    console = io.TextIOWrapper(raw, encoding="cp1252")
    monkeypatch.setattr(sys, "stdout", console)

    code = main([command, "--register", str(path), "--today", "2027-01-20"])

    console.flush()
    assert code == 1
    assert title in raw.getvalue().decode("utf-8")


# P7-S08-AC3: a risk acceptance has a reason, an approver and an expiry of at most 90 days.


def test_ac3_complete_acceptance_of_90_days_is_accepted(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, out = check(capsys, write(tmp_path, finding(status="accepted", acceptance=acceptance(days=90))))

    assert code == 0, out


@pytest.mark.parametrize("field", ["reason", "approver", "accepted_on", "expires_on"])
def test_ac3_acceptance_missing_a_field_is_rejected(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], field: str
) -> None:
    incomplete = acceptance()
    del incomplete[field]
    record = finding(status="accepted", acceptance=incomplete)

    code, out = check(capsys, write(tmp_path, record))

    assert code == 1
    assert f"VULN-0001 acceptance.{field}: required" in out


@pytest.mark.parametrize("days", [91, 120])
def test_ac3_acceptance_longer_than_90_days_is_rejected(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], days: int
) -> None:
    code, out = check(capsys, write(tmp_path, finding(status="accepted", acceptance=acceptance(days=days))))

    assert code == 1
    assert f"VULN-0001 acceptance.expires_on: must be at most 90 days after accepted_on (is {days})" in out


@pytest.mark.parametrize("days", [0, -5])
def test_ac3_acceptance_that_ends_before_it_starts_is_rejected(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], days: int
) -> None:
    code, out = check(capsys, write(tmp_path, finding(status="accepted", acceptance=acceptance(days=days))))

    assert code == 1
    assert "VULN-0001 acceptance.expires_on: must be after accepted_on" in out


@pytest.mark.parametrize("reason", ["", "  ", "<why the risk is tolerable and what limits it>"])
def test_ac3_blank_or_placeholder_reason_is_rejected(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], reason: str
) -> None:
    record = finding(status="accepted", acceptance=acceptance(reason=reason))

    code, out = check(capsys, write(tmp_path, record))

    assert code == 1
    assert "VULN-0001 acceptance.reason:" in out


def test_ac3_accepted_status_without_an_acceptance_is_rejected(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, out = check(capsys, write(tmp_path, finding(status="accepted")))

    assert code == 1
    assert "VULN-0001 acceptance: required when status is accepted" in out


def test_ac3_expired_acceptance_is_reported(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = write(tmp_path, finding(status="accepted", acceptance=acceptance(days=30)))

    assert check(capsys, path, today="2027-01-15")[0] == 0
    code, out = check(capsys, path, today="2027-01-16")

    assert code == 1
    assert "VULN-0001 acceptance.expires_on: expired on 2027-01-15" in out


@pytest.mark.parametrize("field", ["found_on", "recorded_on", "fixed_on", "verified_on"])
def test_dates_in_the_future_are_rejected(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], field: str
) -> None:
    """A mistyped year would otherwise move the deadline, and nothing would report it."""
    dates = {"found_on": FOUND_ON, "recorded_on": FOUND_ON, "fixed_on": FOUND_ON, "verified_on": FOUND_ON}
    record = finding(**(dates | {field: date(2027, 12, 15)}))

    code, out = check(capsys, write(tmp_path, record), today="2026-12-15")

    assert code == 1
    assert f"VULN-0001 {field}: must not be in the future" in out


def test_ac3_acceptance_dated_in_the_future_is_rejected(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Otherwise an acceptance recorded today could run for more than 90 days from now."""
    record = finding(status="accepted", acceptance=acceptance(accepted_on=date(2027, 2, 1)))

    code, out = check(capsys, write(tmp_path, record), today="2026-12-20")

    assert code == 1
    assert "VULN-0001 acceptance.accepted_on: must not be in the future" in out


@pytest.mark.parametrize("command", ["overdue", "report"])
def test_a_future_date_stops_the_overdue_list_and_the_report(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], command: str
) -> None:
    record = finding(found_on=date(2027, 12, 15), recorded_on=date(2027, 12, 15), due_on=date(2028, 3, 14))

    code, out, err = run(capsys, command, "--register", str(write(tmp_path, record)), "--today", "2026-12-15")

    assert (code, out) == (1, "")
    assert "VULN-0001 found_on: must not be in the future" in err


def test_a_date_one_day_ahead_of_utc_is_allowed(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """India is ahead of UTC, so a finding recorded there after midnight carries tomorrow's UTC date."""
    assert check(capsys, write(tmp_path, finding()), today="2026-12-14")[0] == 0
    assert check(capsys, write(tmp_path, finding()), today="2026-12-13")[0] == 1


def test_ac3_unknown_field_in_an_acceptance_is_rejected(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    record = finding(status="accepted", acceptance=acceptance(approved_by="security lead"))

    code, out = check(capsys, write(tmp_path, record))

    assert code == 1
    assert "VULN-0001 acceptance.approved_by: unknown field" in out


@pytest.mark.parametrize("days", ["0", "-7", "366", "7.0", "true"])
def test_policy_deadlines_must_be_whole_days_within_a_year(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], days: str
) -> None:
    policy = POLICY.replace("critical = 7", f"critical = {days}")

    code, out = check(capsys, write(tmp_path, finding(), policy=policy))

    assert code == 1
    assert "policy deadline_days: must give a whole number of days from 1 to 365 for each of critical" in out


@pytest.mark.parametrize("max_days", ["120", "0", "true", '"90"'])
def test_ac3_policy_cannot_allow_acceptances_beyond_90_days(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], max_days: str
) -> None:
    policy = POLICY.replace("max_acceptance_days = 90", f"max_acceptance_days = {max_days}")

    code, out = check(capsys, write(tmp_path, finding(), policy=policy))

    assert code == 1
    assert "policy max_acceptance_days: must be a whole number from 1 to 90" in out


def test_ac3_valid_suppression_passes(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = write(tmp_path, finding())
    write_suppressions(
        tmp_path, suppression(), suppression(fingerprint=DROP, path="apps/web/tests/fixtures/key")
    )

    code, out = check(capsys, path)

    assert code == 0, out
    assert "suppressions.toml: 2 suppression(s)" in out


@pytest.mark.parametrize(
    "field", ["tool", "rule", "reason", "approver", "approved_on", "expires_on", "register_id"]
)
def test_ac3_suppression_missing_a_field_is_rejected(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], field: str
) -> None:
    path = write(tmp_path, finding())
    write_suppressions(tmp_path, suppression(**{field: DROP}))

    code, out = check(capsys, path)

    assert code == 1
    assert f"suppression 1 {field}: required" in out


def test_ac3_suppression_needs_a_fingerprint_or_a_path(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = write(tmp_path, finding())
    write_suppressions(tmp_path, suppression(fingerprint=DROP))

    code, out = check(capsys, path)

    assert code == 1
    assert "suppression 1 fingerprint: required, or a path" in out


def test_ac3_suppression_longer_than_90_days_is_rejected(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = write(tmp_path, finding())
    write_suppressions(tmp_path, suppression(expires_on=date(2027, 4, 14)))

    code, out = check(capsys, path)

    assert code == 1
    assert "suppression 1 expires_on: must be at most 90 days after approved_on (is 120)" in out


def test_ac3_expired_suppression_is_reported(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = write(tmp_path, finding())
    write_suppressions(tmp_path, suppression())

    code, out = check(capsys, path, today="2027-03-16")

    assert code == 1
    assert "suppression 1 expires_on: expired on 2027-03-15" in out


def test_ac3_suppression_approved_in_the_future_is_rejected(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = write(tmp_path, finding())
    write_suppressions(tmp_path, suppression(approved_on=date(2027, 2, 1), expires_on=date(2027, 4, 30)))

    code, out = check(capsys, path)

    assert code == 1
    assert "suppression 1 approved_on: must not be in the future" in out


def test_ac3_suppression_must_name_a_finding_in_the_register(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = write(tmp_path, finding())
    write_suppressions(tmp_path, suppression(register_id="VULN-0002"), suppression(register_id="0001"))

    code, out = check(capsys, path)

    assert code == 1
    assert "suppression 1 register_id: VULN-0002 is not in the register" in out
    assert "suppression 2 register_id: must be in the form VULN-nnnn" in out


def test_explicit_suppressions_file_that_does_not_exist_is_a_usage_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = write(tmp_path, finding())

    code, _, err = run(
        capsys,
        "check",
        "--register",
        str(path),
        "--today",
        "2026-12-15",
        "--suppressions",
        str(tmp_path / "x.toml"),
    )

    assert code == 2
    assert "x.toml: file not found" in err


# The other register rules.


def test_ids_must_be_unique_and_well_formed(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = write(tmp_path, finding(), finding(), finding(id="VULN-12"), finding(id="vuln-0005"))

    code, out = check(capsys, path)

    assert code == 1
    assert "VULN-0001 id: used by more than one finding (findings 1, 2)" in out
    assert "finding 3 id: required, in the form VULN-nnnn" in out
    assert "finding 4 id: required, in the form VULN-nnnn" in out
    assert "VULN-12" not in out


@pytest.mark.parametrize(
    ("field", "value", "allowed"),
    [
        ("severity", "urgent", "critical, high, medium, low"),
        ("status", "closed", "open, fixing, fixed, verified, accepted, false-positive, duplicate"),
        ("source", "scanner", "ci-dependency, dast, review, advisory"),
        ("source_severity", "severe", "critical, high, medium, low"),
    ],
)
def test_enums_must_come_from_the_policy_lists(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], field: str, value: str, allowed: str
) -> None:
    code, out = check(capsys, write(tmp_path, finding(**{field: value})))

    assert code == 1
    assert f"VULN-0001 {field}: must be one of {allowed}" in out
    assert value not in out


def test_recorded_on_before_found_on_is_rejected(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code, out = check(capsys, write(tmp_path, finding(recorded_on=date(2026, 12, 14))))

    assert code == 1
    assert "VULN-0001 recorded_on: must not be before found_on" in out


@pytest.mark.parametrize(
    ("changes", "source_severity"),
    [
        ({"source_severity": "high"}, "high"),
        ({"cvss_score": 9.8, "cvss_vector": "CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H"}, "critical"),
        ({"cvss_score": 3.1}, "low"),
        ({"cvss_score": 0.0}, "none"),
    ],
)
def test_severity_note_is_required_when_severity_differs_from_the_source(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], changes: dict[str, object], source_severity: str
) -> None:
    code, out = check(capsys, write(tmp_path, finding(**changes)))

    assert code == 1
    assert (
        f"VULN-0001 severity_note: required when severity differs from the source's ({source_severity})"
        in out
    )

    path = write(
        tmp_path, finding(severity_note="lowered: the endpoint is behind the operator VPN", **changes)
    )
    assert check(capsys, path)[0] == 0


@pytest.mark.parametrize("changes", [{"source_severity": "medium"}, {"cvss_score": 4.0}, {"cvss_score": 6.9}])
def test_severity_note_is_optional_when_severity_matches_the_source(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], changes: dict[str, object]
) -> None:
    code, out = check(capsys, write(tmp_path, finding(**changes)))

    assert code == 0, out


@pytest.mark.parametrize(
    ("changes", "field", "secret"),
    [
        ({"title": "Reset link sent to someone@example.com"}, "title", "someone@example.com"),
        ({"owner": "+91 98765 43210"}, "owner", "98765 43210"),
        ({"source_ref": "ticket raised by 098765-43210"}, "source_ref", "098765-43210"),
        ({"owner": "9876543210"}, "owner", "9876543210"),
        ({"component": "booking (call 919876543210)"}, "component", "919876543210"),
        ({"threats": ["TH-21", "someone@example.com"]}, "threats", "someone@example.com"),
        (
            {"status": "accepted", "acceptance": acceptance(reason="Agreed on a call with +1 202-555-0123")},
            "acceptance.reason",
            "202-555-0123",
        ),
    ],
)
def test_fields_must_not_hold_email_addresses_or_phone_numbers(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], changes: dict[str, object], field: str, secret: str
) -> None:
    code, out = check(capsys, write(tmp_path, finding(**changes)))

    assert code == 1
    assert f"VULN-0001 {field}: holds " in out
    assert secret not in out


@pytest.mark.parametrize(
    "text",
    [
        "trivy:CVE-2017-1000117:9f86d081884c7d659a2feaa0c55ad015",
        "GHSA-9287-6543-2987",
        "SSRF to 169.254.169.254 from the import worker",
        "commit 9876543210abcdef0123",
        "GitHub Actions run 12791234567, finding 3",
        "epoch 1734220800",
        "2026-12-15 to 2027-01-14",
        "lodash@4.17.21 prototype pollution",
        "security lead (@sec-lead)",
        "version 1.2.3",
    ],
)
def test_identifiers_are_not_mistaken_for_personal_data(text: str) -> None:
    assert personal_data_kind(text) is None


@pytest.mark.parametrize(
    ("text", "kind"),
    [
        ("someone@example.com", "an email address"),
        ("SOMEONE.ELSE+tag@mail.example.co.in", "an email address"),
        ("+91 98765 43210", "a phone-number-like value"),
        ("(022) 2345 6789", "a phone-number-like value"),
        ("ring 98765-43210.", "a phone-number-like value"),
        ("९८७६५४३२१०", "a phone-number-like value"),
    ],
)
def test_personal_data_is_recognised(text: str, kind: str) -> None:
    assert personal_data_kind(text) == kind


def test_unknown_fields_are_rejected_without_echoing_odd_names(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = write(tmp_path, finding(severity_level="high", **{"someone@example.com": "x"}))

    code, out = check(capsys, path)

    assert code == 1
    assert "VULN-0001 severity_level: unknown field" in out
    assert "VULN-0001 (unnamed field): unknown field" in out
    assert "someone@example.com" not in out


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"found_on": Raw("2026-12-15T10:00:00")}, "found_on: must be a date (YYYY-MM-DD)"),
        ({"found_on": datetime(2026, 12, 15, 10, 0, tzinfo=UTC)}, "found_on: must be a date (YYYY-MM-DD)"),
        ({"found_on": "2026-12-15"}, "found_on: must be a date (YYYY-MM-DD)"),
        ({"unauthenticated": "no"}, "unauthenticated: must be true or false"),
        ({"cvss_score": True}, "cvss_score: must be a number from 0.0 to 10.0"),
        ({"cvss_score": 10.5}, "cvss_score: must be a number from 0.0 to 10.0"),
        ({"threats": "TH-21"}, "threats: must be a list of IDs like TH-21"),
        ({"controls": ["CTL-1x"]}, "controls: must be a list of IDs like CTL-16"),
        ({"title": "First line\nsecond line"}, "title: must be one line without control characters"),
        ({"acceptance": "yes"}, "acceptance: must be a table"),
    ],
)
def test_field_types_are_checked(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], changes: dict[str, object], message: str
) -> None:
    code, out = check(capsys, write(tmp_path, finding(**changes)))

    assert code == 1
    assert f"VULN-0001 {message}" in out


@pytest.mark.parametrize(
    ("status", "missing"),
    [("fixed", "fix_ref"), ("fixed", "fixed_on"), ("verified", "verified_on")],
)
def test_fixed_findings_name_the_fix_and_its_dates(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], status: str, missing: str
) -> None:
    fields: dict[str, object] = {
        "fix_ref": "pull request 42",
        "fixed_on": date(2027, 1, 10),
        "verified_on": date(2027, 1, 12),
    }
    fields[missing] = DROP if missing != "fix_ref" else ""

    code, out = check(capsys, write(tmp_path, finding(status=status, **fields)))

    assert code == 1
    assert f"VULN-0001 {missing}: required when status is {status}" in out


def test_unknown_table_in_the_register_is_rejected(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = write(tmp_path, finding(), policy=POLICY + '\n[owners]\nlead = "x"\n')

    code, out = check(capsys, path)

    assert code == 1
    assert "register owners: unknown table" in out


# Exit codes CI can gate on: 0 clean, 1 violations or overdue findings, 2 usage or parse errors.


def test_invalid_toml_is_a_parse_error(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = tmp_path / "vulnerabilities.toml"
    path.write_text('[[finding]]\nid = "VULN-0001\n', encoding="utf-8")

    code, out, err = run(capsys, "check", "--register", str(path), "--today", "2026-12-15")

    assert code == 2
    assert out == ""
    assert "vulnerabilities.toml: not valid TOML" in err


def test_missing_register_is_a_usage_error(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code, _, err = run(capsys, "overdue", "--register", str(tmp_path / "none.toml"), "--today", "2026-12-15")

    assert code == 2
    assert "none.toml: file not found" in err


@pytest.mark.parametrize(
    "argv", [["check", "--today", "15/12/2026"], ["check", "--today", "2026-02-30"], ["list"]]
)
def test_bad_arguments_exit_2(argv: list[str], capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as raised:
        main(argv)

    assert raised.value.code == 2
    capsys.readouterr()


@pytest.mark.parametrize("command", ["overdue", "report"])
def test_invalid_register_blocks_overdue_and_report(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], command: str
) -> None:
    path = write(tmp_path, finding(id="VULN-0003", severity="high", due_on=date(2027, 1, 14), owner=DROP))

    code, out, err = run(capsys, command, "--register", str(path), "--today", "2027-01-20")

    assert code == 1
    assert out == ""
    assert "VULN-0003 owner: required" in err
    assert "fix the register first" in err


# The live register and its template.


def test_live_register_passes_check(capsys: pytest.CaptureFixture[str]) -> None:
    """Runs on today's UTC date, so an acceptance or suppression that expires fails CI until someone acts."""
    code, out, _ = run(capsys, "check", "--today", datetime.now(UTC).date().isoformat())

    assert code == 0, out


def test_live_register_policy_matches_the_template() -> None:
    with REGISTER_PATH.open("rb") as live, TEMPLATE_PATH.open("rb") as template:
        assert tomllib.load(live)["policy"] == tomllib.load(template)["policy"]


def test_ac3_template_example_breaks_no_rule_once_its_placeholders_are_filled() -> None:
    """Uncomments the template's finding and risk acceptance, so the template and the check cannot drift."""
    lines = TEMPLATE_PATH.read_text(encoding="utf-8").splitlines()
    example = [line.removeprefix("# ") for line in lines if re.match(r"# (\[|[a-z_]+ = )", line)]
    policy = [line for line in lines if not line.startswith("#")]
    document = tomllib.loads("\n".join([*policy, *example]))
    assert set(document["finding"][0]["acceptance"]) == {"reason", "approver", "accepted_on", "expires_on"}

    result = validate(document)

    assert result.count == 1
    assert {violation.problem for violation in result.violations} == {"still holds the template placeholder"}
    assert {"acceptance.reason", "acceptance.approver"} <= {
        violation.field for violation in result.violations
    }
