"""Tenant identifier patterns that cannot stall redaction (P6-S03-AC4; security review of 20 Dec 2026).

A tenant writes its own UHID or MRN format as a regular expression, and the redactor runs it on every
patient message. A pattern with catastrophic backtracking would hold an analyzer thread, and enough of them
would make redaction, and so every AI reply, fail for all tenants. So a pattern is checked when it is saved
and again when the redactor loads it:

- at most 200 characters, and it compiles;
- only a small grammar: literals, escapes, character classes, plain or non-capturing groups, alternation and
  bounded quantifiers (`?`, `{n}`, `{m,n}` with n <= 64). No backreference, lookaround, inline flag,
  conditional, `*`, `+` or `{m,}`, and no quantifier on a group that holds a quantifier or an alternation;
- it finishes on adversarial strings within a small budget: in a subprocess that is killed after its budget
  when saving, and under the `regex` module's own match timeout when loading.

Hospital identifier formats are fixed-length codes, so the grammar costs them nothing.
"""

from __future__ import annotations

import subprocess
import sys
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Final, Literal

from clinic.assistant.guards.regex_engine import FLAGS, PatternError, compile_pattern
from clinic.shared.errors import FieldProblem, ValidationProblem

MAX_LENGTH: Final = 200
MAX_BOUND: Final = 64
PROBE_BUDGET_S: Final = 0.25  # saving: every adversarial string together, measured in the child
# Python's start-up in the child (1.3 to 2.3 s on this PC, more under load) is not part of the budget; past
# this allowance plus the budget the child is killed whatever it is doing.
_PROBE_START_S: Final = 10.0
LOAD_BUDGET_S: Final = 0.05  # loading: per adversarial string, under the regex module's timeout
# Long runs of the characters identifier formats are made of, each ending in a character that stops a match.
_RUNS: Final = ("a", "1", "A1", "a1-", "1/", " ", "-", "x.")
_ENDS: Final = ("!", "\u0000")
_REPEAT: Final = 2000
ADVERSARIAL: Final = tuple(run * _REPEAT + end for run in _RUNS for end in _ENDS)

type Reason = Literal[
    "length", "syntax", "backreference", "lookaround", "unbounded", "bound", "nested", "slow"
]
_FIELD: Final = "/regex"
_HEX: Final = frozenset("0123456789abcdefABCDEF")


class UnsafePatternError(ValueError):
    """A tenant pattern the redactor will not run; carries the rule, never the pattern."""

    def __init__(self, reason: Reason) -> None:
        super().__init__(f"identifier pattern refused: {reason}")
        self.reason: Reason = reason


_MESSAGES: Final[dict[str, str]] = {
    "length": f"Use at most {MAX_LENGTH} characters.",
    "syntax": "Use letters, digits, escapes such as \\d, character classes, groups and | only.",
    "backreference": "Backreferences are not allowed.",
    "lookaround": "Lookahead and lookbehind are not allowed.",
    "unbounded": "Use a bounded count such as {1,12} instead of *, + or {m,}.",
    "bound": f"Counts may be at most {MAX_BOUND}.",
    "nested": "A repeated group may not contain another repeat or an alternative.",
    "slow": "This pattern takes too long on long text. Make it simpler.",
}


@dataclass
class _Group:
    repeats: bool = False  # holds a quantifier, directly or in a group inside it
    alternates: bool = False  # holds a |, directly or in a group inside it
    parent: _Group | None = field(default=None, repr=False)


def check_pattern(regex: str) -> None:
    """The static rules; raises UnsafePatternError with the first rule broken."""
    if not 1 <= len(regex) <= MAX_LENGTH:
        raise UnsafePatternError("length")
    _scan(regex)
    try:
        compile_pattern(regex)
    except PatternError:
        raise UnsafePatternError("syntax") from None


def validate_for_save(regex: str) -> None:
    """The check the save path runs: the static rules, then the subprocess probe. Raises a field problem.

    Blocks for the child's run (seconds): a request handler calls it through asyncio.to_thread.
    """
    reason = _save_refusal(regex)
    if reason is not None:
        raise ValidationProblem(
            "The identifier pattern cannot be used.",
            [FieldProblem(_FIELD, "unsafe_pattern", _MESSAGES[reason])],
        )


def _save_refusal(regex: str) -> Reason | None:
    try:
        check_pattern(regex)
    except UnsafePatternError as exc:
        return exc.reason
    return None if probe_in_subprocess(regex) else "slow"


@lru_cache(maxsize=1024)
def usable_at_load(regex: str) -> bool:
    """The check the redactor runs on each loaded pattern; one that bypassed the save check is dropped."""
    try:
        check_pattern(regex)
        compiled = compile_pattern(regex)
        for text in ADVERSARIAL:
            for _ in compiled.finditer(text, timeout=LOAD_BUDGET_S):
                pass
    except UnsafePatternError, TimeoutError:
        return False
    return True


# Self-contained, so the child (started with -I) imports nothing of ours. It prints how long matching took;
# the regex module's own timeout usually ends a runaway match early, and the parent's kill always does.
_PROBE: Final = f"""
import sys, time, regex
compiled = regex.compile(sys.stdin.read(), {int(FLAGS)})
budget = float(sys.argv[1])
started = time.perf_counter()
for text in (run * {_REPEAT} + end for run in {_RUNS!r} for end in {_ENDS!r}):
    for _ in compiled.finditer(text, timeout=budget):
        pass
print(time.perf_counter() - started)
"""


def probe_in_subprocess(regex: str, *, budget_s: float = PROBE_BUDGET_S) -> bool:
    """Whether the pattern finishes every adversarial string within `budget_s`, run in a child process that is
    killed when it overruns, so a runaway match never holds a thread of this process."""
    try:
        completed = subprocess.run(  # noqa: S603  # fixed argv; the pattern travels on stdin, never a shell
            [sys.executable, "-I", "-c", _PROBE, repr(budget_s)],
            input=regex,
            capture_output=True,
            text=True,
            timeout=_PROBE_START_S + budget_s,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return False
    if completed.returncode != 0:
        return False
    try:
        return float(completed.stdout) <= budget_s
    except ValueError:
        return False


def _scan(regex: str) -> None:
    current = _Group()
    last: Literal["none", "atom", "group", "quantifier"] = "none"
    closed: _Group | None = None
    i = 0
    while i < len(regex):
        char = regex[i]
        if char == "\\":
            if i + 1 >= len(regex):
                raise UnsafePatternError("syntax")
            escaped = regex[i + 1]
            if (escaped.isdigit() and escaped != "0") or escaped in "gk":
                raise UnsafePatternError("backreference")
            i += 2
            if escaped == "x":
                if regex[i : i + 2] and not set(regex[i : i + 2]) <= _HEX:
                    raise UnsafePatternError("syntax")
                i += 2
            last = "atom"
            continue
        if char == "[":
            i = _class_end(regex, i)
            last = "atom"
            continue
        if char == "(":
            rest = regex[i + 1 : i + 4]
            if rest.startswith("?"):
                if rest.startswith(("?=", "?!", "?<=", "?<!")):
                    raise UnsafePatternError("lookaround")
                if rest.startswith("?P="):
                    raise UnsafePatternError("backreference")
                if not rest.startswith("?:"):
                    raise UnsafePatternError("syntax")
                i += 3
            else:
                i += 1
            current = _Group(parent=current)
            last = "none"
            continue
        if char == ")":
            parent = current.parent
            if parent is None:
                raise UnsafePatternError("syntax")
            parent.repeats |= current.repeats
            parent.alternates |= current.alternates
            closed, current = current, parent
            last = "group"
            i += 1
            continue
        if char == "|":
            current.alternates = True
            last = "none"
            i += 1
            continue
        if char in "*+":
            raise UnsafePatternError("unbounded")
        if char in "?{":
            if last == "quantifier" and char == "?":
                i += 1  # a lazy modifier: no extra repetition
                continue
            if last in ("none", "quantifier"):
                raise UnsafePatternError("syntax")
            i = i + 1 if char == "?" else _bound_end(regex, i)
            if last == "group" and closed is not None and (closed.repeats or closed.alternates):
                raise UnsafePatternError("nested")
            current.repeats = True
            last = "quantifier"
            continue
        last = "atom"
        i += 1
    if current.parent is not None:
        raise UnsafePatternError("syntax")


def _class_end(regex: str, start: int) -> int:
    """The index after a character class's closing bracket; a ] first in the class is a literal."""
    i = start + 1
    if regex[i : i + 1] == "^":
        i += 1
    if regex[i : i + 1] == "]":
        i += 1
    while i < len(regex):
        if regex[i] == "\\":
            i += 2
            continue
        if regex[i] == "]":
            return i + 1
        i += 1
    raise UnsafePatternError("syntax")


def _bound_end(regex: str, start: int) -> int:
    """The index after a {n} or {m,n} quantifier; refuses {m,} and counts over MAX_BOUND."""
    end = regex.find("}", start)
    if end < 0:
        raise UnsafePatternError("syntax")
    low, comma, high = regex[start + 1 : end].partition(",")
    if not low.isdigit() or (comma and not high):
        raise UnsafePatternError("unbounded" if comma and low.isdigit() else "syntax")
    if comma and not high.isdigit():
        raise UnsafePatternError("syntax")
    if int(low) > MAX_BOUND or (comma and int(high) > MAX_BOUND):
        raise UnsafePatternError("bound")
    return end + 1
