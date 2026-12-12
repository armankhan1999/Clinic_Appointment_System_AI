"""Shared helpers for the t5 task generator (epics E13-E17).

Each epic module builds Story objects with tasks keyed locally ('db', 'be', ...). build.py assigns
ids (<story>-T01, ...) in insertion order and resolves dependency keys:
  'be'            -> a task of the same story
  'E13-S01:be'    -> a task of another in-scope story
  'P2-S04'        -> a whole story outside this part
"""

from __future__ import annotations

import pathlib

SP = pathlib.Path(__file__).resolve().parents[2]
PART = "t5"
EPICS = ("E13", "E14", "E15", "E16", "E17")

AGENTS = {
    "arch": "slotsense-solution-architect",
    "po": "slotsense-product-owner",
    "be": "slotsense-backend-engineer",
    "db": "slotsense-database-engineer",
    "ai": "slotsense-ai-engineer",
    "int": "slotsense-integration-engineer",
    "fe": "slotsense-frontend-engineer",
    "ui": "slotsense-ui-designer",
    "sec": "slotsense-security-engineer",
    "comp": "slotsense-healthcare-compliance-analyst",
    "ops": "slotsense-devops-engineer",
    "qa": "slotsense-qa-engineer",
}

LAYERS = ("BE", "FE", "DB", "AI", "INT", "OPS", "SEC", "QA", "DOC")
ESTIMATES = (1, 2, 3, 4, 6, 8, 12, 16)

# Reusable wording (kept short; each task still names its own files and criteria).
A11Y = (
    "keyboard-only walk with a visible focus ring, accessible names asserted through Playwright role "
    "queries, an axe-core scan with zero serious or critical issues (@axe-core/playwright awaits approval, "
    "DECISIONS-FOR-USER item 21) and 4.5:1 contrast, all in CI; the NVDA and TalkBack check is a manual pass "
    "that QA records for each release (NFR-A11Y-1)"
)
STAFF_LANG = "staff labels in English and Hindi (staff Hindi ships in R2, frontend LLD 12.14)"
STAFF_LANG_R1 = "staff labels in English (staff Hindi is added in R2, frontend LLD 12.14)"
ISO = (
    "the cross-tenant isolation suite (P2-S10): a tenant B ID returns 404 and RLS returns zero tenant B "
    "rows with the service-layer filter removed"
)
RLS = (
    "RLS template T1 with FORCE, every index leading with `tenant_id` and the table added to the catalog "
    "test (data LLD 2.5, 2.8)"
)
BE_TESTS = "apps/backend/tests"
WEB_E2E = "apps/web/tests/e2e"
PAT_E2E = "apps/patient/tests/e2e"


class Story:
    def __init__(self, sid: str) -> None:
        self.sid = sid
        self.tasks: list[dict] = []

    def t(
        self,
        key: str,
        layer: str,
        agent: str,
        est: int,
        title: str,
        detail: str,
        acs: list[int] | str,
        deps: list[str] | tuple[str, ...] = (),
    ) -> "Story":
        if any(x["key"] == key for x in self.tasks):
            raise ValueError(f"{self.sid}: duplicate key {key}")
        self.tasks.append(
            {
                "key": key,
                "layer": layer,
                "agent": AGENTS[agent],
                "estimate_h": est,
                "title": title,
                "detail": detail,
                "acs": acs,
                "deps": list(deps),
            }
        )
        return self

    def qa(self, est: int, title: str, detail: str, deps: list[str] | tuple[str, ...]) -> "Story":
        return self.t("qa", "QA", "qa", est, title, detail, "all", deps)
