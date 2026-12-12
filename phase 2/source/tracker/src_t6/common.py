"""Shared helpers for the t6 task generator (epics E18-E22).

Each epic module builds an Epic with stories and task specs. build.py numbers
the tasks (T01, T02, ... in the order written), resolves local references and
writes tracker/tasks-t6.json.

Reference forms used in deps:
  ":key"            a task with that key in the same story
  "E18-S04:key"     a task with that key in another story of this part
  "P2-S04"          a story outside this part, replaced by the task ids in EXT
  "P2-S04-T05"      an exact task id from another part's tracker file

Never renumber or delete a task: new tasks go at the end of a story (UPDATE-PASS.md).
"""

from __future__ import annotations

from dataclasses import dataclass, field

AGENTS = {
    "BE": "slotsense-backend-engineer",
    "DB": "slotsense-database-engineer",
    "UI": "slotsense-ui-designer",
    "FE": "slotsense-frontend-engineer",
    "AI": "slotsense-ai-engineer",
    "INT": "slotsense-integration-engineer",
    "OPS": "slotsense-devops-engineer",
    "SEC": "slotsense-security-engineer",
    "QA": "slotsense-qa-engineer",
    "COMP": "slotsense-healthcare-compliance-analyst",
    "ARCH": "slotsense-solution-architect",
    "PO": "slotsense-product-owner",
}

LAYERS = ("BE", "FE", "DB", "AI", "INT", "OPS", "SEC", "QA", "DOC")
ESTIMATES = (1, 2, 3, 4, 6, 8, 12, 16)

_A11Y_CORE = (
    "keyboard-only operation with a visible focus ring, an accessible name on every control, "
    "4.5:1 contrast for text and icons and zero serious or critical axe-core issues (checked in "
    "CI; the NVDA and TalkBack check is a manual pass QA records for each release, NFR-A11Y-1)"
)

# Staff screens: English, and Hindi from R2 (frontend LLD 12.14); patient-facing text in
# English, Hindi and the tenant's enabled regional languages (PO pass, 12 Dec 2026).
A11Y = (
    f"{_A11Y_CORE}, with staff labels in English and in Hindi from R2 (frontend LLD 12.14) and "
    f"any patient-facing message in English, Hindi and each regional language the tenant's plan "
    f"enables, all from `packages/i18n`"
)

A11Y_PATIENT = (
    f"{_A11Y_CORE}, with every label and message in English, Hindi and each regional language "
    f"the tenant's plan enables, from `packages/i18n`"
)

A11Y_NO_I18N = _A11Y_CORE

QA_BASE = (
    "Unit tests in `apps/backend/tests/unit/`, integration tests in "
    "`apps/backend/tests/integration/` against Postgres with FORCE RLS on, connected as "
    "`clinic_app` with two seeded tenants"
)

PW_WEB = (
    "Playwright spec in `apps/web/tests/e2e/` with `@axe-core/playwright`, keyboard and contrast "
    "checks and a clean console, plus the NVDA and TalkBack manual pass recorded for the release"
)
PW_PATIENT = (
    "Playwright spec in `apps/patient/tests/e2e/` with `@axe-core/playwright`, keyboard and "
    "contrast checks and a clean console, plus the NVDA and TalkBack manual pass recorded for the "
    "release"
)

# Cross-part dependencies (UPDATE-PASS.md section 2): a story id written in an epic module is
# replaced at build time by the exact task ids of that story that the work needs (the task that
# creates the table, port, service or endpoint). A task that needs a different task of the same
# story names that task id directly in its deps instead of the story id.
EXT: dict[str, list[str]] = {
    "E01-S03": ["E01-S03-T01"],  # departments, branch_departments
    "E02-S04": ["E02-S04-T01"],  # rights_requests
    "E03-S04": ["E03-S04-T02", "E03-S04-T03"],  # template submission and template-state sending
    "E03-S06": ["E03-S06-T04"],  # SMS and email fallback rules
    "E03-S09": ["E03-S09-T02"],  # one usage event per message
    "E04-S03": ["E04-S03-T04"],  # scheduled and pushed HIS syncs
    "E04-S09": ["E04-S09-T02"],  # connector dead letters
    "E04-S10": ["E04-S10-T01"],  # connector health
    "E04-S12": ["E04-S12-T02"],  # mappings and master-of rules
    "E05-S07": ["E05-S07-T01"],  # usage ledger tables
    "E05-S08": ["E05-S08-T01"],  # tenant usage page
    "E06-S07": ["E06-S07-T02"],  # guardian consent for under-18 members
    "E08-S05": ["E08-S05-T03"],  # scanned upload pipeline
    "E08-S10": ["E08-S10-T02"],  # ABHA events on the ledger
    "E08-S11": ["E08-S11-T01"],  # Presidio IN_AADHAAR
    "E09-S02": ["E09-S02-T02"],  # fee master service
    "E09-S03": ["E09-S03-T02"],  # public doctor directory API
    "E10-S01": ["E10-S01-T03", "E10-S01-T04"],  # subgraphs and tool registry
    "E10-S04": ["E10-S04-T01"],  # knowledge tables (revision 0020)
    "E10-S05": ["E10-S05-T02"],  # approved fixed texts
    "E10-S11": ["E10-S11-T02"],  # assistant model-call metering
    "E12-S04": ["E12-S04-T02"],  # callbacks
    "E12-S06": ["E12-S06-T02"],  # enquiries
    "E12-S07": ["E12-S07-T01"],  # analytics.fact_enquiries
    "E13-S08": ["E13-S08-T01"],  # analytics.fact_opd_visits and kpi_daily
    "E14-S04": ["E14-S04-T01"],  # slot_holds and waitlist_offers
    "E15-S06": ["E15-S06-T01", "E15-S06-T02"],  # reports (revision 0024) and LIS/RIS mapping
    "P1-S03": ["P1-S03-T03"],  # ECS Fargate service module
    "P1-S05": ["P1-S05-T01"],  # Terraform state and modules
    "P1-S07": ["P1-S07-T01"],  # Secrets Manager and task roles
    "P2-S02": ["P2-S02-T01"],  # tenant context and unit of work
    "P2-S03": ["P2-S03-T02"],  # tenant from channel identity
    "P2-S04": ["P2-S04-T05"],  # FORCE RLS (revisions 0008-0009)
    "P2-S06": ["P2-S06-T02"],  # effective settings resolver
    "P2-S07": ["P2-S07-T02"],  # Entitlements.require
    "P2-S09": ["P2-S09-T01"],  # per-tenant job fan-out
    "P2-S10": ["P2-S10-T01"],  # cross-tenant table suite
    "P3-S05": ["P3-S05-T02"],  # permission and scope authorization
    "P3-S07": ["P3-S07-T01"],  # one-step offboarding
    "P3-S09": ["P3-S09-T01"],  # step-up within 5 minutes
    "P4-S01": ["P4-S01-T02"],  # outbox writes
    "P4-S02": ["P4-S02-T03"],  # producer and consumer helpers, DLQ
    "P4-S03": ["P4-S03-T02"],  # scheduler leader
    "P4-S04": ["P4-S04-T01", "P4-S04-T02"],  # signature verification and gateway inbox
    "P4-S05": ["P4-S05-T01"],  # outbound HTTP policy
    "P4-S06": ["P4-S06-T01"],  # replay
    "P4-S07": ["P4-S07-T01"],  # notify service
    "P4-S08": ["P4-S08-T02"],  # one-off timers from scheduled_jobs
    "P5-S04": ["P5-S04-T02"],  # alerts as code
    "P6-S02": ["P6-S02-T01"],  # model routing table
    "P6-S03": ["P6-S03-T01"],  # Presidio redaction
    "P6-S04": ["P6-S04-T03"],  # redacted Langfuse traces and scores
    "P6-S05": ["P6-S05-T01"],  # versioned prompt files
    "P6-S06": ["P6-S06-T02"],  # eval suites and the gate
    "P6-S07": ["P6-S07-T01"],  # ai_usage and the rate card
    "P7-S01": ["P7-S01-T02"],  # scanners on pull requests
    "P8-S01": ["P8-S01-T01"],  # apps/patient scaffold
    "P8-S02": ["P8-S02-T01"],  # tenant from Host
    "P8-S03": ["P8-S03-T02"],  # patient OTP session
    "P8-S05": ["P8-S05-T01", "P8-S05-T02"],  # link step-up and presigned document URLs
}


@dataclass
class TaskSpec:
    key: str
    layer: str
    who: str
    est: int
    title: str
    detail: str
    acs: list[int] | str
    deps: list[str] = field(default_factory=list)


@dataclass
class StoryBuilder:
    sid: str
    tasks: list[TaskSpec] = field(default_factory=list)

    def t(
        self,
        key: str,
        layer: str,
        who: str,
        est: int,
        title: str,
        detail: str,
        acs: list[int] | str,
        deps: list[str] | None = None,
    ) -> StoryBuilder:
        self.tasks.append(TaskSpec(key, layer, who, est, title, detail, acs, list(deps or [])))
        return self

    def qa(self, est: int, title: str, detail: str, deps: list[str] | None = None) -> StoryBuilder:
        return self.t("qa", "QA", "QA", est, title, detail, "all", deps)


@dataclass
class Epic:
    eid: str
    stories: list[StoryBuilder] = field(default_factory=list)

    def story(self, num: str) -> StoryBuilder:
        sb = StoryBuilder(f"{self.eid}-{num}")
        self.stories.append(sb)
        return sb
