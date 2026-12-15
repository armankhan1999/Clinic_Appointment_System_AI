"""Check the vulnerability register, list overdue findings and write the weekly report (P7-S08).

    uv run python scripts/vuln_register.py check [--suppressions PATH]
    uv run python scripts/vuln_register.py overdue [--notices PATH]
    uv run python scripts/vuln_register.py report [--out PATH]

Every command takes --register PATH (default security/vulnerabilities.toml) and --today YYYY-MM-DD (default
today's date in UTC).

check validates the register against its [policy] block, and the suppressions.toml next to it when there is
one (P7-S08-AC1, P7-S08-AC3, P7-S01-AC4). overdue lists open findings past their due date and gives each one's
owner and the engineering lead a notice through the Notifier port; the local adapter writes the notices to
stdout or a file and sends nothing. report writes the weekly Markdown report (P7-S08-AC2).

Exit codes: 0 clean; 1 violations or overdue findings; 2 a usage error, or a file that cannot be read, parsed
or written. A violation names the finding and the field, never the field's value.
"""

from __future__ import annotations

import argparse
import io
import re
import sys
import tomllib
import unicodedata
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, Final, Protocol, TextIO, TypeGuard

REGISTER_PATH: Final = Path(__file__).resolve().parents[3] / "security" / "vulnerabilities.toml"
SUPPRESSIONS_NAME: Final = "suppressions.toml"
ENGINEERING_LEAD: Final = "engineering lead"
# P7-S08-AC3 and P7-S01-AC4: the policy block may shorten this limit, never extend it.
ACCEPTANCE_CEILING_DAYS: Final = 90
LONGEST_DEADLINE_DAYS: Final = 365
SEVERITIES: Final = ("critical", "high", "medium", "low")
# The statuses this script knows how to treat; the policy may list these and no others.
KNOWN_STATUSES: Final = ("open", "fixing", "fixed", "verified", "accepted", "false-positive", "duplicate")
UNRESOLVED: Final = frozenset({"open", "fixing"})

_FINDING_ID = re.compile(r"VULN-[0-9]{4}")
_THREAT_ID = re.compile(r"TH-[0-9]{2,}")
_CONTROL_ID = re.compile(r"CTL-[0-9]{2,}")
# Field and list-value names that are safe to print; anything else is never echoed.
_NAME = re.compile(r"[a-z][a-z0-9_-]{0,39}")
_ISO_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
# Digits grouped by spaces, hyphens or parentheses, and not part of a longer word or hash.
_DIGIT_RUN = re.compile(r"(?<![\w+])\+?\(?\d[\d\s()-]*\d(?!\w)")


_FUTURE = "must not be in the future"


class RegisterError(Exception):
    """A file cannot be read, parsed or written (exit code 2)."""


@dataclass(frozen=True)
class Violation:
    where: str
    field: str
    problem: str

    def __str__(self) -> str:
        return f"{self.where} {self.field}: {self.problem}"


@dataclass(frozen=True)
class Policy:
    deadline_days: Mapping[str, int]
    max_acceptance_days: int
    statuses: tuple[str, ...]
    sources: tuple[str, ...]


@dataclass(frozen=True)
class Finding:
    finding_id: str
    title: str
    severity: str
    owner: str
    status: str
    due_on: date
    acceptance_expires_on: date | None


@dataclass(frozen=True)
class Validation:
    policy: Policy | None
    # Only the findings that pass every rule; finding_ids and count cover the whole file.
    findings: tuple[Finding, ...]
    finding_ids: frozenset[str]
    count: int
    violations: tuple[Violation, ...]


@dataclass(frozen=True)
class Overdue:
    finding: Finding
    due_on: date
    days: int


@dataclass(frozen=True)
class OverdueNotice:
    finding_id: str
    title: str
    severity: str
    owner: str
    lead: str
    due_on: date
    days_overdue: int


class Notifier(Protocol):
    """Where overdue notices go. Delivery (email or chat) is an adapter built with the scheduled workflow."""

    def notify(self, notice: OverdueNotice) -> None: ...


class StreamNotifier:
    """Local adapter: writes each notice as one line of text and sends nothing."""

    def __init__(self, stream: TextIO) -> None:
        self._stream = stream

    def notify(self, notice: OverdueNotice) -> None:
        self._stream.write(
            f"notice to {_one_line(notice.owner)} and {_one_line(notice.lead)}: {notice.finding_id} "
            f'({notice.severity}) "{_one_line(notice.title)}" is {notice.days_overdue} day(s) overdue '
            f"(due {notice.due_on})\n"
        )


def _one_line(text: str) -> str:
    """Collapse whitespace and drop control characters, so a value cannot start a line of a CI log."""
    return "".join(char for char in " ".join(text.split()) if char.isprintable())


def _is_int(value: object) -> TypeGuard[int]:
    return isinstance(value, int) and not isinstance(value, bool)


def _field_name(key: str) -> str:
    return key if _NAME.fullmatch(key) else "(unnamed field)"


class _Fields:
    """Typed reads of one TOML table. A bad value is recorded as a violation and read as None."""

    def __init__(self, raw: Mapping[str, object], where: str, prefix: str = "") -> None:
        self._raw = raw
        self._where = where
        self._prefix = prefix
        self._known: set[str] = set()
        self.violations: list[Violation] = []

    def flag(self, name: str, problem: str) -> None:
        self.violations.append(Violation(self._where, self._prefix + name, problem))

    def flag_unknown(self) -> None:
        """Call after the last read: a field nobody asked for is a typo or does not belong."""
        for key in self._raw:
            if key not in self._known:
                self.flag(_field_name(key), "unknown field")

    def get(self, name: str, *, required: bool = False) -> object:
        self._known.add(name)
        value = self._raw.get(name)
        if value is None and required:
            self.flag(name, "required")
        return value

    def text(self, name: str, *, required: bool = True, one_line: bool = False) -> str:
        """The stripped text, or "" when it is missing, blank or not allowed."""
        value = self.get(name, required=required)
        if value is None:
            return ""
        if not isinstance(value, str):
            self.flag(name, "must be a string")
            return ""
        stripped = value.strip()
        if required and not stripped:
            self.flag(name, "required, must not be blank")
        elif stripped.startswith("<") and stripped.endswith(">"):
            self.flag(name, "still holds the template placeholder")
        elif one_line and not value.isprintable():
            self.flag(name, "must be one line without control characters")
        else:
            return stripped
        return ""

    def choice(self, name: str, allowed: Sequence[str], *, required: bool = True) -> str | None:
        value = self.get(name, required=required)
        if value is None:
            return None
        if isinstance(value, str) and value in allowed:
            return value
        self.flag(name, f"must be one of {', '.join(allowed)}")
        return None

    def boolean(self, name: str) -> None:
        value = self.get(name, required=True)
        if value is not None and not isinstance(value, bool):
            self.flag(name, "must be true or false")

    def day(self, name: str, *, required: bool = True) -> date | None:
        value = self.get(name, required=required)
        if value is None:
            return None
        # datetime is a subclass of date, and TOML has both.
        if isinstance(value, date) and not isinstance(value, datetime):
            return value
        self.flag(name, "must be a date (YYYY-MM-DD)")
        return None

    def period_end(self, start_name: str, end_name: str, max_days: int) -> date | None:
        """The end date, when the period is complete and at most max_days long."""
        start, end = self.day(start_name), self.day(end_name)
        if start is None or end is None:
            return None
        days = (end - start).days
        if days <= 0:
            self.flag(end_name, f"must be after {start_name}")
        elif days > max_days:
            self.flag(end_name, f"must be at most {max_days} days after {start_name} (is {days})")
        else:
            return end
        return None

    def score(self, name: str) -> float | None:
        value = self.get(name)
        if value is None:
            return None
        if isinstance(value, int | float) and not isinstance(value, bool) and 0.0 <= value <= 10.0:
            return float(value)
        self.flag(name, "must be a number from 0.0 to 10.0")
        return None

    def ids(self, name: str, pattern: re.Pattern[str], example: str) -> None:
        value = self.get(name)
        if value is None:
            return
        if not isinstance(value, list) or not all(isinstance(i, str) and pattern.fullmatch(i) for i in value):
            self.flag(name, f"must be a list of IDs like {example}")

    def flag_personal_data(self) -> None:
        for name, text in _texts(self._raw):
            kind = personal_data_kind(text)
            if kind is not None:
                self.flag(name, f"holds {kind}; record a role, or link to the private report instead")


def _texts(table: Mapping[str, object], prefix: str = "") -> Iterator[tuple[str, str]]:
    """Every string in a table with its field name, nested tables and lists included."""
    for key, value in table.items():
        name = prefix + _field_name(key)
        for item in value if isinstance(value, list) else [value]:
            if isinstance(item, str):
                yield name, item
            elif isinstance(item, dict):
                yield from _texts(item, name + ".")


def personal_data_kind(text: str) -> str | None:
    """Name the kind of personal data the text seems to hold, or None."""
    if _EMAIL.search(text):
        return "an email address"
    if any(_phone_like(match.group()) for match in _DIGIT_RUN.finditer(text)):
        return "a phone-number-like value"
    return None


def _phone_like(run: str) -> bool:
    """International form ("+" and 8 to 15 digits), or an Indian number with or without its 0 or 91 prefix.

    Narrow on purpose: scan run numbers, CVE IDs and timestamps are long digit runs that belong here.
    """
    digits = "".join(str(unicodedata.decimal(char)) for char in run if char.isdecimal())
    if run.startswith("+"):
        return 8 <= len(digits) <= 15
    return re.fullmatch(r"[6-9][0-9]{9}|0[0-9]{10}|91[6-9][0-9]{9}", digits) is not None


def _cvss_severity(score: float) -> str:
    """CVSS v3.1 specification, section 5: the qualitative severity rating scale."""
    for lowest, severity in ((9.0, "critical"), (7.0, "high"), (4.0, "medium"), (0.1, "low")):
        if score >= lowest:
            return severity
    return "none"


def _names(value: object) -> tuple[str, ...] | None:
    if not isinstance(value, list) or not all(isinstance(i, str) and _NAME.fullmatch(i) for i in value):
        return None
    return tuple(value) or None


def parse_policy(raw: object) -> tuple[Policy | None, list[Violation]]:
    """Read the [policy] block. One that loosens AC3, or that this script cannot apply, is a violation."""
    if not isinstance(raw, dict):
        return None, [Violation("register", "policy", "required; copy the block from the template")]
    fields = _Fields(raw, "policy")
    if fields.get("severities") != list(SEVERITIES):
        fields.flag("severities", f"must be {', '.join(SEVERITIES)}, in that order")
    deadlines = fields.get("deadline_days")
    if not (
        isinstance(deadlines, dict)
        and set(deadlines) == set(SEVERITIES)
        and all(_is_int(days) and 1 <= days <= LONGEST_DEADLINE_DAYS for days in deadlines.values())
    ):
        fields.flag(
            "deadline_days",
            f"must give a whole number of days from 1 to {LONGEST_DEADLINE_DAYS} "
            f"for each of {', '.join(SEVERITIES)}",
        )
        deadlines = None
    max_days = fields.get("max_acceptance_days")
    if not (_is_int(max_days) and 1 <= max_days <= ACCEPTANCE_CEILING_DAYS):
        fields.flag("max_acceptance_days", f"must be a whole number from 1 to {ACCEPTANCE_CEILING_DAYS}")
    statuses = _names(fields.get("statuses"))
    if statuses is None or not set(statuses) <= set(KNOWN_STATUSES):
        fields.flag("statuses", f"must be a list drawn from {', '.join(KNOWN_STATUSES)}")
    sources = _names(fields.get("sources"))
    if sources is None:
        fields.flag("sources", "must be a list of lower-case names")
    fields.flag_unknown()
    if fields.violations or deadlines is None or not _is_int(max_days) or statuses is None or sources is None:
        return None, fields.violations
    return Policy(deadlines, max_days, statuses, sources), []


def due_date(policy: Policy, severity: str, found_on: date) -> date:
    """The fix deadline of P7-S08-AC1: the severity's calendar days, counted from found_on."""
    return found_on + timedelta(days=policy.deadline_days[severity])


def _read_acceptance(
    raw: Mapping[str, object], where: str, max_days: int
) -> tuple[date | None, list[Violation]]:
    """P7-S08-AC3: a reason, an approver and an expiry of at most max_days. Returns the expiry."""
    fields = _Fields(raw, where, prefix="acceptance.")
    fields.text("reason")
    fields.text("approver", one_line=True)
    expires_on = fields.period_end("accepted_on", "expires_on", max_days)
    fields.flag_unknown()
    return expires_on, fields.violations


def _read_finding(position: int, raw: object, policy: Policy) -> tuple[Finding | None, list[Violation]]:
    finding_id = _finding_id(raw)
    where = finding_id or f"finding {position}"
    if not isinstance(raw, dict):
        return None, [Violation(where, "finding", "must be a table")]
    fields = _Fields(raw, where)
    fields.get("id")
    if finding_id is None:
        fields.flag("id", "required, in the form VULN-nnnn")
    title = fields.text("title", one_line=True)
    fields.choice("source", policy.sources)
    fields.text("source_ref")
    fields.text("component")
    severity = fields.choice("severity", SEVERITIES)
    source_severity = fields.choice("source_severity", SEVERITIES, required=False)
    score = fields.score("cvss_score")
    fields.text("cvss_vector", required=False)
    note = fields.text("severity_note", required=False)
    fields.boolean("unauthenticated")
    fields.boolean("personal_data")
    owner = fields.text("owner", one_line=True)
    found_on = fields.day("found_on")
    recorded_on = fields.day("recorded_on")
    due_on = fields.day("due_on")
    status = fields.choice("status", policy.statuses)
    fix_ref = fields.text("fix_ref", required=False)
    fixed_on = fields.day("fixed_on", required=False)
    verified_on = fields.day("verified_on", required=False)
    fields.ids("threats", _THREAT_ID, "TH-21")
    fields.ids("controls", _CONTROL_ID, "CTL-16")
    fields.text("incident", required=False)

    if found_on and recorded_on and recorded_on < found_on:
        fields.flag("recorded_on", "must not be before found_on")
    if found_on and severity and due_on and due_on != (expected := due_date(policy, severity, found_on)):
        days = policy.deadline_days[severity]
        fields.flag("due_on", f"must be {expected} (found_on plus {days} days for {severity})")
    if source_severity is None and score is not None:
        source_severity = _cvss_severity(score)
    if severity and source_severity and source_severity != severity and not note:
        fields.flag("severity_note", f"required when severity differs from the source's ({source_severity})")
    when_fixed = {"fix_ref": fix_ref, "fixed_on": fixed_on} if status in ("fixed", "verified") else {}
    if status == "verified":
        when_fixed["verified_on"] = verified_on
    for name, value in when_fixed.items():
        if not value:
            fields.flag(name, f"required when status is {status}")

    expires_on: date | None = None
    acceptance = fields.get("acceptance")
    if isinstance(acceptance, dict):
        expires_on, problems = _read_acceptance(acceptance, where, policy.max_acceptance_days)
        fields.violations.extend(problems)
    elif acceptance is not None:
        fields.flag("acceptance", "must be a table")
    elif status == "accepted":
        fields.flag("acceptance", "required when status is accepted")
    fields.flag_unknown()
    fields.flag_personal_data()

    if fields.violations or finding_id is None or severity is None or status is None or due_on is None:
        return None, fields.violations
    return Finding(finding_id, title, severity, owner, status, due_on, expires_on), []


def _finding_id(raw: object) -> str | None:
    value = raw.get("id") if isinstance(raw, dict) else None
    return value if isinstance(value, str) and _FINDING_ID.fullmatch(value) else None


def _tables(document: Mapping[str, object], name: str, where: str) -> tuple[list[object], list[Violation]]:
    value = document.get(name, [])
    if isinstance(value, list):
        return value, []
    return [], [Violation(where, name, f"must be a list of [[{name}]] tables")]


def _unknown_tables(document: Mapping[str, object], known: Sequence[str], where: str) -> list[Violation]:
    return [Violation(where, _field_name(key), "unknown table") for key in document if key not in known]


def validate(document: Mapping[str, object]) -> Validation:
    """Every register rule that does not depend on today's date (P7-S08-AC1 and AC3)."""
    tables, violations = _tables(document, "finding", "register")
    violations += _unknown_tables(document, ("policy", "finding"), "register")
    policy, problems = parse_policy(document.get("policy"))
    violations += problems
    findings: list[Finding] = []
    positions: dict[str, list[str]] = {}
    for position, raw in enumerate(tables, start=1):
        if finding_id := _finding_id(raw):
            positions.setdefault(finding_id, []).append(str(position))
        if policy is not None:
            finding, problems = _read_finding(position, raw, policy)
            violations += problems
            if finding is not None:
                findings.append(finding)
    for finding_id, used in positions.items():
        if len(used) > 1:
            problem = f"used by more than one finding (findings {', '.join(used)})"
            violations.append(Violation(finding_id, "id", problem))
    return Validation(policy, tuple(findings), frozenset(positions), len(tables), tuple(violations))


def future_dates(document: Mapping[str, object], today: date) -> list[Violation]:
    """Dates that have not happened yet: a later start would move a deadline or stretch an acceptance."""
    # India is ahead of UTC, so an entry written there after midnight is dated one day after today's UTC date.
    latest = today + timedelta(days=1)
    violations: list[Violation] = []
    for position, raw in enumerate(_tables(document, "finding", "register")[0], start=1):
        if not isinstance(raw, dict):
            continue
        acceptance = raw.get("acceptance")
        dates = {name: raw.get(name) for name in ("found_on", "recorded_on", "fixed_on", "verified_on")}
        dates["acceptance.accepted_on"] = (
            acceptance.get("accepted_on") if isinstance(acceptance, dict) else None
        )
        violations += [
            Violation(_finding_id(raw) or f"finding {position}", name, _FUTURE)
            for name, value in dates.items()
            if isinstance(value, date) and not isinstance(value, datetime) and value > latest
        ]
    return violations


def expired_acceptances(findings: Sequence[Finding], today: date) -> list[Violation]:
    return [
        Violation(
            finding.finding_id,
            "acceptance.expires_on",
            f"expired on {expires_on}; the finding is open again unless a new acceptance is recorded",
        )
        for finding in findings
        if finding.status == "accepted"
        and (expires_on := finding.acceptance_expires_on)
        and today > expires_on
    ]


def check_suppressions(
    document: Mapping[str, object], finding_ids: frozenset[str], max_days: int, today: date
) -> tuple[int, list[Violation]]:
    """P7-S01-AC4: a reason, an approver, a current expiry within max_days and a finding in the register."""
    entries, violations = _tables(document, "suppression", "suppressions")
    violations += _unknown_tables(document, ("suppression",), "suppressions")
    for position, raw in enumerate(entries, start=1):
        where = f"suppression {position}"
        if not isinstance(raw, dict):
            violations.append(Violation(where, "suppression", "must be a table"))
            continue
        fields = _Fields(raw, where)
        for name in ("tool", "rule", "reason"):
            fields.text(name)
        fields.text("approver", one_line=True)
        targets = [fields.text("fingerprint", required=False), fields.text("path", required=False)]
        if not any(targets):
            fields.flag("fingerprint", "required, or a path")
        expires_on = fields.period_end("approved_on", "expires_on", max_days)
        approved_on = raw.get("approved_on")
        if expires_on and isinstance(approved_on, date) and approved_on > today + timedelta(days=1):
            fields.flag("approved_on", _FUTURE)
        if expires_on and today > expires_on:
            fields.flag("expires_on", f"expired on {expires_on}; renew it with a new approval or remove it")
        register_id = fields.get("register_id", required=True)
        if register_id is not None:
            if not (isinstance(register_id, str) and _FINDING_ID.fullmatch(register_id)):
                fields.flag("register_id", "must be in the form VULN-nnnn")
            elif register_id not in finding_ids:
                fields.flag("register_id", f"{register_id} is not in the register")
        fields.flag_unknown()
        fields.flag_personal_data()
        violations += fields.violations
    return len(entries), violations


def effective_due(finding: Finding) -> date:
    """An accepted finding is due when its acceptance ends. Reopened, it has its own due date again, so an
    acceptance left in the file cannot extend it (vulnerability-register.md)."""
    if finding.status == "accepted" and finding.acceptance_expires_on:
        return finding.acceptance_expires_on
    return finding.due_on


def _urgency(finding: Finding) -> tuple[date, int, str]:
    return effective_due(finding), SEVERITIES.index(finding.severity), finding.finding_id


def find_overdue(findings: Sequence[Finding], today: date) -> list[Overdue]:
    """Unresolved findings past their due date, and accepted ones past their expiry; longest overdue first."""
    return [
        Overdue(finding, due_on, (today - due_on).days)
        for finding in sorted(findings, key=_urgency)
        if finding.status in UNRESOLVED or finding.status == "accepted"
        if today > (due_on := effective_due(finding))
    ]


def notify_overdue(items: Sequence[Overdue], notifier: Notifier) -> int:
    """P7-S08-AC2: one notice per overdue finding, to its owner and the engineering lead."""
    for item in items:
        finding = item.finding
        notifier.notify(
            OverdueNotice(
                finding_id=finding.finding_id,
                title=finding.title,
                severity=finding.severity,
                owner=finding.owner,
                lead=ENGINEERING_LEAD,
                due_on=item.due_on,
                days_overdue=item.days,
            )
        )
    return len(items)


def _overdue_status(finding: Finding) -> str:
    return "accepted (expired)" if finding.status == "accepted" else finding.status


def _cell(value: object) -> str:
    escaped = _one_line(str(value)).replace("\\", "\\\\").replace("|", "\\|")
    return escaped.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _markdown_table(columns: Sequence[str], rows: Sequence[Sequence[object]], empty: str) -> list[str]:
    if not rows:
        return [empty]
    lines = [columns, ["---"] * len(columns), *rows]
    return ["| " + " | ".join(_cell(value) for value in line) + " |" for line in lines]


def weekly_report(findings: Sequence[Finding], today: date, source: str) -> str:
    """The weekly Markdown report of P7-S08-AC2: overdue, open and not yet due, and accepted risks."""
    overdue = find_overdue(findings, today)
    late = {item.finding for item in overdue}
    current = [finding for finding in sorted(findings, key=_urgency) if finding not in late]
    not_due = [finding for finding in current if finding.status in UNRESOLVED]
    accepted = [finding for finding in current if finding.status == "accepted"]

    def described(finding: Finding) -> list[object]:
        return [finding.finding_id, finding.severity, finding.title, finding.owner]

    def left(finding: Finding) -> list[object]:
        return [effective_due(finding), (effective_due(finding) - today).days]

    about = ["ID", "Severity", "Title", "Owner"]
    groups = (late, not_due, accepted)
    return "\n".join(
        [
            f"# Vulnerability register: weekly report, {today}",
            "",
            f"Source: `{source}`. Each overdue finding's owner and the {ENGINEERING_LEAD} get a notice.",
            "",
            "## Summary",
            "",
            *_markdown_table(
                ["Severity", "Overdue", "Open, not yet due", "Accepted"],
                [
                    [level, *(sum(f.severity == level for f in group) for group in groups)]
                    for level in SEVERITIES
                ],
                "",
            ),
            "",
            "## Overdue",
            "",
            *_markdown_table(
                [*about, "Status", "Due", "Days overdue"],
                [[*described(i.finding), _overdue_status(i.finding), i.due_on, i.days] for i in overdue],
                "No finding is past its due date.",
            ),
            "",
            "## Open, not yet due",
            "",
            *_markdown_table(
                [*about, "Status", "Due", "Days left"],
                [[*described(finding), finding.status, *left(finding)] for finding in not_due],
                "No other open finding.",
            ),
            "",
            "## Accepted risks",
            "",
            *_markdown_table(
                [*about, "Expires", "Days left"],
                [[*described(finding), *left(finding)] for finding in accepted],
                "No accepted risk.",
            ),
            "",
        ]
    )


def load_toml(path: Path) -> dict[str, Any]:
    try:
        document = tomllib.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise RegisterError(f"{path.name}: file not found") from exc
    except OSError as exc:
        raise RegisterError(f"{path.name}: cannot be read ({type(exc).__name__})") from exc
    except UnicodeDecodeError as exc:
        raise RegisterError(f"{path.name}: not UTF-8 text") from exc
    except tomllib.TOMLDecodeError as exc:
        raise RegisterError(f"{path.name}: not valid TOML ({exc})") from exc
    return document


def _write_text(path: Path, text: str) -> None:
    try:
        path.write_text(text, encoding="utf-8", newline="\n")
    except OSError as exc:
        raise RegisterError(f"{path.name}: cannot be written ({type(exc).__name__})") from exc


def _valid_findings(path: Path, today: date) -> tuple[Finding, ...] | None:
    """The findings, or None after printing the violations: a wrong date or owner would make a wrong list."""
    document = load_toml(path)
    result = validate(document)
    violations = [*result.violations, *future_dates(document, today)]
    if not violations:
        return result.findings
    for violation in violations:
        print(violation, file=sys.stderr)
    print(f"{path.name}: {len(violations)} violation(s); fix the register first", file=sys.stderr)
    return None


def _check_command(arguments: argparse.Namespace, today: date) -> int:
    register: Path = arguments.register
    document = load_toml(register)
    result = validate(document)
    violations = [
        *result.violations,
        *future_dates(document, today),
        *expired_acceptances(result.findings, today),
    ]
    suppressions: Path = arguments.suppressions or register.with_name(SUPPRESSIONS_NAME)
    checked = f"{SUPPRESSIONS_NAME}: none"
    if arguments.suppressions or suppressions.exists():
        max_days = result.policy.max_acceptance_days if result.policy else ACCEPTANCE_CEILING_DAYS
        count, problems = check_suppressions(load_toml(suppressions), result.finding_ids, max_days, today)
        violations += problems
        checked = f"{suppressions.name}: {count} suppression(s)"
    for violation in violations:
        print(violation)
    summary = f"{register.name}: {result.count} finding(s), {checked}"
    print(f"check: {summary}, {len(violations)} violation(s) on {today}")
    return 1 if violations else 0


def _overdue_command(arguments: argparse.Namespace, today: date) -> int:
    findings = _valid_findings(arguments.register, today)
    if findings is None:
        return 1
    items = find_overdue(findings, today)
    for item in items:
        finding = item.finding
        print(
            f"{finding.finding_id} {finding.severity}: {_overdue_status(finding)}, owner {finding.owner}, "
            f"due {item.due_on}, {item.days} day(s) overdue"
        )
    notices = io.StringIO()
    notify_overdue(items, StreamNotifier(notices))
    out: Path | None = arguments.notices
    if out is None:
        sys.stdout.write(notices.getvalue())
    else:
        _write_text(out, notices.getvalue())
    print(f"overdue: {len(items)} finding(s) past due on {today}; notices: {out.name if out else 'stdout'}")
    return 1 if items else 0


def _report_command(arguments: argparse.Namespace, today: date) -> int:
    findings = _valid_findings(arguments.register, today)
    if findings is None:
        return 1
    report = weekly_report(findings, today, arguments.register.name)
    if arguments.out is None:
        sys.stdout.write(report)
    else:
        _write_text(arguments.out, report)
    return 1 if find_overdue(findings, today) else 0


def _iso_date(value: str) -> date:
    # fromisoformat also takes forms such as 20261215 and 2026-W51-2.
    if not _ISO_DATE.fullmatch(value):
        raise argparse.ArgumentTypeError("expected YYYY-MM-DD")
    try:
        day = date.fromisoformat(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("not a calendar date") from exc
    return day


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    commands = parser.add_subparsers(dest="command", required=True)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--register", type=Path, default=REGISTER_PATH, help="the register file")
    common.add_argument("--today", type=_iso_date, help="YYYY-MM-DD (default: today's date in UTC)")

    check = commands.add_parser("check", parents=[common], help="validate the register and the suppressions")
    check.add_argument("--suppressions", type=Path, help="default: suppressions.toml next to the register")
    check.set_defaults(handler=_check_command)
    overdue = commands.add_parser("overdue", parents=[common], help="list overdue findings and write notices")
    overdue.add_argument("--notices", type=Path, help="write the notices to this file instead of stdout")
    overdue.set_defaults(handler=_overdue_command)
    report = commands.add_parser("report", parents=[common], help="write the weekly Markdown report")
    report.add_argument("--out", type=Path, help="write the report to this file instead of stdout")
    report.set_defaults(handler=_report_command)

    arguments = parser.parse_args(argv)
    # A redirected Windows console is not UTF-8, and one title it cannot encode would stop the whole list.
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(encoding="utf-8")
    try:
        result: int = arguments.handler(arguments, arguments.today or datetime.now(UTC).date())
    except RegisterError as exc:
        print(f"vuln_register: {exc}", file=sys.stderr)
        return 2
    return result


if __name__ == "__main__":
    sys.exit(main())
