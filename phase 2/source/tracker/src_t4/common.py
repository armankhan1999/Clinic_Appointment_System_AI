"""Shared helpers for the t4 task generator (epics E09-E12).

Each epic module calls `story(...)` and `Story.task(...)`. Names of tables, endpoints, events and jobs go
through the helpers below, so the validator can check them against the LLD and list the ones the LLD does
not have yet.
"""

from __future__ import annotations

import json
from pathlib import Path

SP = Path(__file__).resolve().parents[2]
PART = "t4"
SCOPE_EPICS = ("E09", "E10", "E11", "E12")

LAYERS = ("BE", "FE", "DB", "AI", "INT", "OPS", "SEC", "QA", "DOC")
BUILD_LAYERS = ("BE", "FE", "DB", "AI", "INT", "OPS")
ESTIMATES = (1, 2, 3, 4, 6, 8, 12, 16)

BE = "slotsense-backend-engineer"
UI = "slotsense-ui-designer"
FEN = "slotsense-frontend-engineer"
DBE = "slotsense-database-engineer"
AIE = "slotsense-ai-engineer"
INTE = "slotsense-integration-engineer"
OPSE = "slotsense-devops-engineer"
SECE = "slotsense-security-engineer"
COMP = "slotsense-healthcare-compliance-analyst"
QAE = "slotsense-qa-engineer"
PO = "slotsense-product-owner"
ARCH = "slotsense-solution-architect"

AGENTS = (ARCH, PO, BE, DBE, AIE, INTE, FEN, UI, SECE, COMP, OPSE, QAE)

# Which agents may own a task of each layer (routing by expertise, BRIEF-TASKS.md rules).
LAYER_AGENTS = {
    "BE": {BE},
    "FE": {UI, FEN},
    "DB": {DBE},
    "AI": {AIE},
    "INT": {INTE},
    "OPS": {OPSE},
    "SEC": {SECE, COMP},
    "QA": {QAE},
    "DOC": {BE, AIE, INTE, OPSE, PO, ARCH, COMP},
}

TASKS: list[dict] = []
STORIES: dict[str, "Story"] = {}
USED = {"tables": set(), "endpoints": set(), "events": set(), "jobs": set(), "queues": set()}
NEW: dict[str, dict[str, str]] = {"tables": {}, "columns": {}, "endpoints": {}, "events": {}, "routes": {},
                                   "codes": {}, "other": {}}
JUDGEMENTS: list[tuple[str, str]] = []
FINDINGS: list[tuple[str, str]] = []
DOC_REQUIRED: set[str] = set()

FAMILY_PREFIX = {
    "staff": "/api/v1",
    "patient": "/api/patient/v1",
    "ops": "/api/ops/v1",
    "hooks": "",
    "internal": "/internal/v1",
}


def load_backlog() -> dict[str, dict]:
    stories = {}
    for name in ("part-a.json", "part-b.json", "part-c.json"):
        data = json.loads((SP / "backlog" / name).read_text(encoding="utf-8"))
        for epic in data["epics"]:
            for s in epic["stories"]:
                stories[s["id"]] = s
    return stories


BACKLOG = load_backlog()


def tb(name: str) -> str:
    """A table name from the data LLD (or one declared with new_table)."""
    USED["tables"].add(name)
    return f"`{name}`"


def new_table(name: str, note: str) -> str:
    NEW["tables"][name] = note
    return tb(name)


def new_col(qualified: str, note: str) -> str:
    NEW["columns"][qualified] = note
    return f"`{qualified}`"


def ep(method: str, path: str, fam: str = "staff") -> str:
    """An endpoint from LLD section 7 (or one declared with new_ep)."""
    USED["endpoints"].add((fam, method, path))
    return f"`{method} {FAMILY_PREFIX[fam]}{path}`"


def new_ep(method: str, path: str, fam: str, note: str) -> str:
    NEW["endpoints"][f"{method} {FAMILY_PREFIX[fam]}{path}"] = note
    USED["endpoints"].add((fam, method, path))
    return f"`{method} {FAMILY_PREFIX[fam]}{path}`"


def evn(name: str) -> str:
    USED["events"].add(name)
    return f"`{name}`"


def new_evn(name: str, note: str) -> str:
    NEW["events"][name] = note
    return evn(name)


def job(name: str) -> str:
    USED["jobs"].add(name)
    return f"`{name}`"


def q(name: str) -> str:
    USED["queues"].add(name)
    return f"`{name}`"


def new_route(route: str, note: str) -> str:
    NEW["routes"][route] = note
    return f"`{route}`"


def new_other(name: str, note: str) -> str:
    NEW["other"][name] = note
    return f"`{name}`"


def judgement(story_id: str, text: str) -> None:
    JUDGEMENTS.append((story_id, text))


def finding(ac_id: str, text: str) -> None:
    FINDINGS.append((ac_id, text))


def needs_doc(story_id: str) -> None:
    DOC_REQUIRED.add(story_id)


class Story:
    def __init__(self, sid: str) -> None:
        if sid not in BACKLOG:
            raise KeyError(f"unknown story {sid}")
        self.sid = sid
        self.data = BACKLOG[sid]
        self.n = 0
        self.ac_count = len(self.data["acceptance"])
        STORIES[sid] = self

    def _acs(self, acs) -> list[str]:
        out = []
        for a in acs:
            num = int(a)
            if not 1 <= num <= self.ac_count:
                raise ValueError(f"{self.sid}: no AC{num}")
            out.append(f"{self.sid}-AC{num}")
        return out

    def _deps(self, deps) -> list[str]:
        out = []
        for d in deps:
            if d.startswith("T") and d[1:].isdigit():
                out.append(f"{self.sid}-{d}")
            else:
                out.append(d)
        return out

    def task(self, layer: str, agent: str, est: int, title: str, detail: str, acs=(), deps=()) -> str:
        self.n += 1
        tid = f"{self.sid}-T{self.n:02d}"
        TASKS.append({
            "id": tid,
            "story": self.sid,
            "layer": layer,
            "title": title,
            "detail": " ".join(detail.split()),
            "agent": agent,
            "estimate_h": est,
            "depends_on": self._deps(deps),
            "acs": self._acs(acs),
        })
        return tid

    def qa(self, est: int, detail: str, deps=None, title: str | None = None) -> str:
        """The story's one QA task: it lists every acceptance criterion."""
        prior = [t["id"] for t in TASKS if t["story"] == self.sid and t["layer"] != "QA"]
        return self.task(
            "QA", QAE, est,
            title or f"Automate every acceptance criterion of {self.sid}",
            detail,
            acs=range(1, self.ac_count + 1),
            deps=deps if deps is not None else prior,
        )


def story(sid: str) -> Story:
    return Story(sid)


# Phrases reused in many details.
XT = ("returns 404 problem+json with code `NOT_FOUND` (backlog `not_found`) for another tenant's id, changes "
      "nothing, and records `security.cross_tenant_denied` with actor, tenant, request id and IP")
AUDIT = ("through `shared.ports.AuditWriter` in the same unit of work, with actor, tenant, entity, before and "
         "after hashes, request id, IP and user agent, and a forbidden-keys guard so no full phone number, OTP, "
         "token or clinical text is written")
A11Y_BASE = ("keyboard-only order with a visible focus ring, accessible names on every field and status (status as "
             "text plus icon, never colour alone), contrast at least 4.5:1 and zero serious or critical axe-core "
             "issues, all checked in CI; the NVDA and TalkBack check is the manual pass QA records for each release")
# R1 staff screens: English only; staff screens add Hindi in R2 (frontend LLD 12.14).
A11Y = A11Y_BASE + "; labels in English (staff screens add Hindi in R2, frontend LLD 12.14)"
# R2 staff screens carry Hindi as well.
A11Y_R2 = A11Y_BASE + "; every label from the en and hi catalogues (staff screens carry Hindi from R2)"
# Patient-facing screens carry English and Hindi from R1.
A11Y_PT = A11Y_BASE + "; every label in English and Hindi (patient-facing screen)"
SR = "the NVDA and TalkBack check recorded as QA's manual pass for the release"
RLS = "RLS template T1 with FORCE stays on, and the P2-S10 cross-tenant suite gets a case for the table"
