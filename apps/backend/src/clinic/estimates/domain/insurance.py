"""Payer settings and the cashless case's IRDAI clocks (E20-S09, E20-S06; backend LLD 7.3 api-estimates).

Pure: no I/O. A payer's non-payable list and document checklist are JSON documents with a schema version; a
case copies the checklist when it opens and an estimate prices its lines when it is built, so a later change
applies only afterwards (E20-S09-AC1).

The clock events are stored with the server's time and never change. A correction is a new event that names
the one it voids, with a reason; the case reads the latest event of each kind that no correction voided.
Pre-authorisation has one hour to a decision (IRDAI para 15(b)); final authorisation three hours to approval,
after which extra charges are the insurer's (para 16(b)). The paragraph numbers are the backlog's.
"""

import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Final, Literal
from uuid import UUID

from clinic.shared.errors import FieldProblem

ESTIMATES_SECTION: Final = "estimates"
VALIDITY_KEY: Final = "validity_days"
VALIDITY_DAYS: Final = (1, 90)
DEFAULT_VALIDITY_DAYS: Final = 7
SCHEMA_VERSION: Final = 1
MAX_NON_PAYABLES: Final = 200
MAX_CHECKLIST: Final = 50
ITEM_CODE: Final = r"^[a-z0-9_]{1,40}$"
NAME_LIMIT: Final = 120

PREAUTH_LIMIT: Final = timedelta(hours=1)
DISCHARGE_LIMIT: Final = timedelta(hours=3)
PREAUTH_TIMER: Final = "irdai_preauth_1h"
DISCHARGE_TIMER: Final = "irdai_discharge_3h"

type Outcome = Literal["approved", "rejected"]
type StepEvent = Literal[
    "documents_complete",
    "preauth_submitted",
    "preauth_decided",
    "enhancement_requested",
    "final_auth_requested",
    "final_approved",
    "discharged",
    "status_note",
]
CLOSED_STATUSES: Final = frozenset({"settled", "closed"})
# The case status each step moves to; a decision's comes from its outcome, and the others leave it.
STEP_STATUS: Final[Mapping[str, str]] = {
    "preauth_submitted": "preauth_submitted",
    "enhancement_requested": "enhancement_requested",
    "final_auth_requested": "final_auth_requested",
    "final_approved": "final_approved",
    "discharged": "discharged",
}
OUTCOME_STATUS: Final[Mapping[str, str]] = {"approved": "preauth_approved", "rejected": "preauth_rejected"}
# Unicode letters that render as nothing (Hangul fillers, the braille blank).
FILLERS: Final = frozenset("\u115f\u1160\u3164\uffa0\u2800")


def plain_text_problem(pointer: str, value: str, *, multiline: bool = False) -> FieldProblem | None:
    """Text the next reader sees as it is: no control, format, unassigned or filler characters."""
    allowed = "\n" if multiline else ""
    for char in value:
        if char in allowed:
            continue
        if char in FILLERS or unicodedata.category(char) in ("Cc", "Cf", "Co", "Cn", "Cs", "Zl", "Zp"):
            return FieldProblem(pointer, "not_plain_text", "Remove hidden or control characters.")
    if not value.strip():
        return FieldProblem(pointer, "blank", "Enter some visible text.")
    return None


@dataclass(frozen=True, slots=True)
class PayerItem:
    code: str
    name: str
    required: bool = True  # checklist items only


def items_of(doc: Mapping[str, Any]) -> tuple[PayerItem, ...]:
    """The stored items; an unreadable entry is left out rather than guessed."""
    raw = doc.get("items")
    if not isinstance(raw, list):
        return ()
    found: list[PayerItem] = []
    for entry in raw:
        if (
            isinstance(entry, Mapping)
            and isinstance(entry.get("code"), str)
            and isinstance(entry.get("name"), str)
        ):
            found.append(PayerItem(entry["code"], entry["name"], entry.get("required") is not False))
    return tuple(found)


def non_payables_doc(items: Sequence[PayerItem]) -> dict[str, Any]:
    return {"schema_version": SCHEMA_VERSION, "items": [{"code": i.code, "name": i.name} for i in items]}


def checklist_doc(items: Sequence[PayerItem]) -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "items": [{"code": i.code, "name": i.name, "required": i.required} for i in items],
    }


def item_problems(pointer: str, items: Sequence[PayerItem], limit: int) -> list[FieldProblem]:
    """Codes are unique within a list and names are plain text (the code pattern is the request's)."""
    problems: list[FieldProblem] = []
    if len(items) > limit:
        problems.append(FieldProblem(pointer, "too_many", f"Keep the list to {limit} items."))
    seen: set[str] = set()
    for index, item in enumerate(items):
        if item.code in seen:
            problems.append(
                FieldProblem(f"{pointer}/{index}/code", "duplicate", "This code is listed twice.")
            )
        seen.add(item.code)
        found = plain_text_problem(f"{pointer}/{index}/name", item.name)
        if found is not None:
            problems.append(found)
    return problems


def validity_days_of(settings_doc: Mapping[str, Any]) -> int:
    """The tenant's estimate validity; missing or out of range reads as the default."""
    section = settings_doc.get(ESTIMATES_SECTION)
    value = section.get(VALIDITY_KEY) if isinstance(section, Mapping) else None
    low, high = VALIDITY_DAYS
    if isinstance(value, int) and not isinstance(value, bool) and low <= value <= high:
        return value
    return DEFAULT_VALIDITY_DAYS


def validity_problem(days: int) -> FieldProblem | None:
    low, high = VALIDITY_DAYS
    if low <= days <= high:
        return None
    return FieldProblem(f"/{VALIDITY_KEY}", "out_of_range", f"An estimate is valid for {low} to {high} days.")


# --- the case timeline ------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class StepRecord:
    """One stored event, as the clock rules read it."""

    id: UUID
    event: str
    recorded_at: datetime
    corrects_event_id: UUID | None = None


@dataclass(frozen=True, slots=True)
class ClockState:
    """One IRDAI clock: when it started, when it stopped (None while running) and whether it ran over."""

    started_at: datetime
    stopped_at: datetime | None
    limit: timedelta
    started_by: UUID

    def elapsed(self, now: datetime) -> timedelta:
        return (self.stopped_at or now) - self.started_at

    def over(self, now: datetime) -> bool:
        return self.elapsed(now) > self.limit


def live_steps(records: Sequence[StepRecord]) -> list[StepRecord]:
    """The steps no correction voided, oldest first; corrections themselves are left out."""
    voided = {r.corrects_event_id for r in records if r.corrects_event_id is not None}
    return sorted(
        (r for r in records if r.event != "correction" and r.id not in voided),
        key=lambda r: (r.recorded_at, r.id),
    )


def _clock(steps: Sequence[StepRecord], start: str, stop: str, limit: timedelta) -> ClockState | None:
    started = next((s for s in reversed(steps) if s.event == start), None)
    if started is None:
        return None
    stopped = next(
        (s for s in steps if s.event == stop and (s.recorded_at, s.id) > (started.recorded_at, started.id)),
        None,
    )
    return ClockState(
        started.recorded_at, None if stopped is None else stopped.recorded_at, limit, started.id
    )


def preauth_clock(records: Sequence[StepRecord]) -> ClockState | None:
    """From the latest live pre-authorisation request to its decision (para 15(b))."""
    return _clock(live_steps(records), "preauth_submitted", "preauth_decided", PREAUTH_LIMIT)


def discharge_clock(records: Sequence[StepRecord]) -> ClockState | None:
    """From Final authorisation requested (`discharge_auth_requested_at`) to Final approved (para 16(b))."""
    return _clock(live_steps(records), "final_auth_requested", "final_approved", DISCHARGE_LIMIT)


def step_refusal(records: Sequence[StepRecord], event: str) -> str | None:
    """Why `event` cannot be recorded now, or None. A started clock is never restarted by a second request:
    the first one is corrected first (E20-S06-AC1)."""
    preauth, discharge = preauth_clock(records), discharge_clock(records)
    if event == "preauth_submitted" and preauth is not None and preauth.stopped_at is None:
        return "A pre-authorisation request is already waiting for a decision. Correct it to record it again."
    if event == "preauth_decided" and (preauth is None or preauth.stopped_at is not None):
        return "Record the pre-authorisation request before its decision."
    if event == "final_auth_requested" and discharge is not None:
        return "Final authorisation was already requested. Correct that entry to record it again."
    if event == "final_approved" and (discharge is None or discharge.stopped_at is not None):
        return "Record Final authorisation requested before Final approved."
    return None
