"""Shared helpers for the t3 task generator (epics E04, E06, E07, E08).

Each epic module builds a list of tasks with `story()`; build.py writes tasks-t3.json.
"""

from __future__ import annotations

ARCH = "slotsense-solution-architect"
PO = "slotsense-product-owner"
BEE = "slotsense-backend-engineer"
DBE = "slotsense-database-engineer"
AIE = "slotsense-ai-engineer"
INTE = "slotsense-integration-engineer"
FEE = "slotsense-frontend-engineer"
UI = "slotsense-ui-designer"
SECE = "slotsense-security-engineer"
CMP = "slotsense-healthcare-compliance-analyst"
OPSE = "slotsense-devops-engineer"
QAE = "slotsense-qa-engineer"

AGENTS = {ARCH, PO, BEE, DBE, AIE, INTE, FEE, UI, SECE, CMP, OPSE, QAE}
LAYERS = ("BE", "FE", "DB", "AI", "INT", "OPS", "SEC", "QA", "DOC")
ESTIMATES = (1, 2, 3, 4, 6, 8, 12, 16)

DEFAULT_AGENT = {
    "BE": BEE,
    "DB": DBE,
    "AI": AIE,
    "INT": INTE,
    "OPS": OPSE,
    "SEC": SECE,
    "QA": QAE,
}

# Reusable phrases, so the same rule reads the same way in every task.
XT = (
    "Cross-tenant: the table keeps `tenant_id` with FORCE ROW LEVEL SECURITY (template T1); the "
    "isolation suite (P2-S10) proves a tenant B id returns 404 problem+json `NOT_FOUND`, RLS returns zero "
    "tenant B rows with the service-layer filter removed, and audit `security.cross_tenant_denied` records "
    "actor, tenant, request ID and IP."
)
# Patient-facing screens (any release) and R2+ staff screens: English and Hindi.
A11Y = (
    "keyboard-only order with a visible focus ring, accessible names for every field and status (status as "
    "text plus icon, never colour alone), text contrast of at least 4.5:1, and English and Hindi labels from "
    "`packages/i18n/messages/en.json` and `hi.json`"
)
# R1 staff screens: English now, Hindi staff text from R2 (frontend LLD 12.14, PO pass).
A11Y_R1STAFF = (
    "keyboard-only order with a visible focus ring, accessible names for every field and status (status as "
    "text plus icon, never colour alone), text contrast of at least 4.5:1, and English labels from "
    "`packages/i18n/messages/en.json` (every string goes through the catalogue so Hindi staff text can be added "
    "in R2, frontend LLD 12.14)"
)
_A11Y_CI = (
    "Playwright with @axe-core/playwright (zero serious or critical findings; the package is a new dev "
    "dependency awaiting approval, DECISIONS-FOR-USER item 21), a keyboard-only walk and a contrast check in CI"
)
_A11Y_MANUAL = (
    "the NVDA (Chrome, Windows) and TalkBack (Chrome, Android) check is a manual pass that QA records for each "
    "release (NFR-A11Y-1)"
)
A11Y_TEST = f"{_A11Y_CI}, the `hi` locale run, and {_A11Y_MANUAL}"
A11Y_TEST_EN = f"{_A11Y_CI} in English, and {_A11Y_MANUAL}"
AUDIT = (
    "The audit row is written in the same unit of work through `shared.ports.AuditWriter` with actor, tenant, "
    "entity, before and after hashes, request ID, IP and user agent, and no full phone number, OTP, token or "
    "clinical text (forbidden-keys guard from Phase 1 `services/audit.py:15`)."
)
PG = (
    "integration tests run against Postgres with RLS on as the non-owner `clinic_app` role "
    "(`apps/backend/tests/integration/`)"
)


def T(layer, title, detail, est, acs, deps=(), agent=None):
    """One task. `acs` are AC numbers of the story; `deps` are 'Tnn' (same story), task ids or story ids."""
    return {
        "layer": layer,
        "title": title,
        "detail": detail,
        "estimate_h": est,
        "acs": list(acs),
        "depends_on": list(deps),
        "agent": agent or DEFAULT_AGENT.get(layer),
    }


def story(sid, *tasks):
    """Number tasks T01.. in build order and expand local references."""
    out = []
    for n, t in enumerate(tasks, start=1):
        tid = f"{sid}-T{n:02d}"
        deps = []
        for d in t["depends_on"]:
            if len(d) == 3 and d.startswith("T") and d[1:].isdigit():
                deps.append(f"{sid}-{d}")
            else:
                deps.append(d)
        out.append(
            {
                "id": tid,
                "story": sid,
                "layer": t["layer"],
                "title": t["title"],
                "detail": t["detail"],
                "agent": t["agent"],
                "estimate_h": t["estimate_h"],
                "depends_on": deps,
                "acs": [f"{sid}-AC{a}" for a in t["acs"]],
            }
        )
    return out
