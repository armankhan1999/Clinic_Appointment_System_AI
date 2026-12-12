"""E17 Follow-up and discharge journeys: stories S06-S09 (release R2).

Task order and keys are frozen (ids are published); new tasks go at the end of a story.
"""

from common import A11Y, BE_TESTS, ISO, STAFF_LANG, WEB_E2E, Story


def s06() -> Story:
    s = Story("E17-S06")
    s.t("be", "BE", "be", 8,
        "Run fixed warning-sign rules on check-ins and escalate within 60 seconds",
        "`check_in` steps send structured buttons; answers arrive on WhatsApp or through `POST "
        "/api/patient/v1/check-ins/current` (LLD). The template's rules (field, operator, value, severity) run "
        "deterministically: a match sends the approved emergency instruction with the hospital's emergency number "
        "and 108 and 112 within 60 s and creates a red `journey_flags` task (kind `warning_sign`, source `rule`) "
        "citing the rule ID, emitting `journey.flag_raised`. Free text runs deterministic keyword rules first. Every "
        "reply is an approved template, never clinical advice. An unanswered check-in raises an amber `unreachable` "
        "task after 24 hours through a `scheduled_jobs` timer fired by `timers.fire_due` (P4-S08-T02). Answers are "
        "stored encrypted under the tenant's RLS; audit `journey.flag` records source (rule ID or model version) and "
        "time. "
        "Done when: E17-S06-AC1, AC2, AC4, AC5 and AC6 pass in `" + BE_TESTS + "/integration/care/test_check_ins.py`.",
        [1, 2, 4, 5, 6], ["E17-S02:be", "E17-S08:be", "P4-S08-T02"])
    s.t("ai", "AI", "ai", 8,
        "Add the warning-sign classifier that can only add flags",
        "The `warning_sign_classifier` task (LLD 9.3, flash-lite, 8 s) runs after the rules on Presidio-redacted "
        "free text (P6-S03-T01) through the routing table (P6-S02-T01) and may add an amber or red flag (source `ai`, "
        "with its model version) through the `flag_warning_sign` tool; its output type cannot express removal or "
        "downgrade, and a test proves a rule flag survives any classifier output. On timeout the rule result stands "
        "and the skipped AI step is logged. AI flags are stored beside rule flags. The eval set joins the P6-S06 gate "
        "(P6-S06-T02). "
        "Done when: E17-S06-AC2, AC3 and AC6 pass with a fake model, including adversarial outputs.",
        [2, 3, 6], ["be", "P6-S02-T01", "P6-S03-T01", "P6-S06-T02"])
    s.t("int", "INT", "int", 3,
        "Send check-in questions as WhatsApp buttons and map the answers",
        "Interactive button messages per locale for each check-in question (E03-S04-T03), with purpose `journey`, "
        "and inbound mapping of button replies to the step's answers. "
        "Done when: E17-S06-AC1 payloads and answer mapping match recorded Meta fixtures.",
        [1], ["be", "E03-S04-T03"])
    s.t("sec", "SEC", "sec", 3,
        "Review check-ins against the AI and clinical-safety controls",
        "Verifies CTL-47 (rules before the model, add-only flags), CTL-46 (redaction), CTL-49 (no clinical advice), "
        "CTL-50 (timeout and kill switch fall back to rules), CTL-51 (eval gate) and CTL-16 (tenant RLS on answers "
        "and flags). "
        "Done when: E17-S06-AC2, AC3, AC4 and AC6 are confirmed.",
        [2, 3, 4, 6], ["ai"])
    s.t("doc", "DOC", "be", 1,
        "Document the check-in endpoint and flag sources",
        "Update `docs/api/patient-api.md` for the check-in endpoint and the staff guide for rule and AI flag sources. "
        "Done when: the docs cover E17-S06-AC1 and AC6.",
        [1, 6], ["be"])
    s.qa(8, "Automate every E17-S06 criterion",
         "`" + BE_TESTS + "/integration/care/test_check_ins.py` with fake Meta, model and clock: AC1 response within "
         "60 s and red task with rule ID, AC2 keyword rules first and a classifier that never removes or downgrades "
         "(property test), AC3 8 s timeout, AC4 replies only from approved templates, AC5 24-hour Unreachable, AC6 "
         "RLS with " + ISO + " and audit sources. "
         "Done when: all six criteria pass in CI.",
         ["int", "sec"])
    return s


def s07() -> Story:
    s = Story("E17-S07")
    s.t("be", "BE", "be", 8,
        "Order the nurse queue by urgency, escalate on missed targets and close with an outcome",
        "`GET /api/v1/journey-flags` (LLD) returns tasks red first, then by age, with patient, journey, trigger "
        "(rule ID or AI flag) and time left to the tenant target, branch-scoped. At `respond_by` a `scheduled_jobs` "
        "timer escalates a red task to the nurse supervisor and then to the branch's on-call doctor "
        "(`alerts.on_call_doctor_staff_user_id`, the per-branch setting shared with E15-S07 and saved in E15-S11), "
        "each by in-app alert (SSE `flags:<branch>`) and an SMS (`notifications` kind `staff_alert`) to the verified "
        "work mobile (`staff_users.work_phone` with `work_phone_verified_at`); a person without one gets the in-app "
        "alert and an email. `POST /api/v1/journey-flags/{flag_id}/resolve` (LLD) needs an outcome (called, advised "
        "emergency visit, booked review, no action needed) and a closing note (encrypted `outcome_ct`), and writes "
        "audit `nurse_task.close` with actor, outcome and response time. Tenant B tasks return 404. "
        "Done when: E17-S07-AC1 to AC4 pass in `" + BE_TESTS + "/integration/care/test_nurse_queue.py`.",
        [1, 2, 3, 4], ["E17-S06:be", "E15-S11:be", "P4-S07-T01", "P4-S08-T02"])
    s.t("fe", "FE", "fe", 3,
        "Keep the nurse queue live with server-time countdowns",
        "Hooks in `apps/web/features/journeys/use-flags.ts`: SSE `flag.raised` with polling fallback, countdowns "
        "from server time in the response, close mutation with `Idempotency-Key`. "
        "Done when: Vitest covers ordering and countdowns for E17-S07-AC1.",
        [1, 3], ["be"])
    s.t("ui", "FE", "ui", 6,
        "Build the nurse escalation queue on `/journeys/flags`",
        "Add `apps/web/app/(staff)/journeys/flags/page.tsx` (frontend LLD 12.5): red tasks first, overdue tasks "
        "announced, timers, close dialog with outcome and required note, " + STAFF_LANG + ", per the "
        "slotsense-design skill. "
        "Done when: the CI part of E17-S07-AC4 passes and AC3 is enforced in the dialog.",
        [1, 3, 4], ["fe"])
    s.t("sec", "SEC", "sec", 2,
        "Review the nurse queue for scope, encryption, staff alerts and audit",
        "Verifies CTL-15 and CTL-16 (branch scope, tenant B 404), CTL-39 (encrypted closing notes), CTL-58 (staff "
        "SMS without patient detail beyond what the task needs) and CTL-57 (`nurse_task.close`). "
        "Done when: E17-S07-AC2 to AC4 are confirmed.",
        [2, 3, 4], ["be"])
    s.t("doc", "DOC", "be", 1,
        "Document the nurse queue endpoints and escalation chain",
        "Update `docs/api/staff-api.md` for the flag list and resolve endpoints and the escalation order, including "
        "the work-mobile and email fallback. "
        "Done when: the guide covers E17-S07-AC1 to AC3.",
        [1, 2, 3], ["be"])
    s.qa(8, "Automate every E17-S07 criterion",
         "`" + BE_TESTS + "/integration/care/test_nurse_queue.py` with a fake clock, SMS and email (AC1 order and "
         "fields, AC2 two-level escalation to the supervisor and the on-call doctor, SMS to verified work mobiles "
         "and email otherwise, AC3 mandatory note and audit) and `" + WEB_E2E + "/nurse-queue.spec.ts` with " + ISO +
         " and a " + A11Y + " (AC4). "
         "Done when: all four criteria pass in CI and the manual screen-reader pass is recorded.",
         ["ui", "sec"])
    return s


def s08() -> Story:
    s = Story("E17-S08")
    s.t("db", "DB", "db", 2,
        "Refuse approval of a journey template without red and amber response targets",
        "Add `ck_journey_templates_targets CHECK (status <> 'approved' OR (response_targets_doc ? 'red' AND "
        "response_targets_doc ? 'amber'))` to `journey_templates` as data LLD 3.10 now specifies, so no default "
        "clinical target can be assumed even if the service check is bypassed. "
        "Done when: E17-S08-AC2 is enforced in the database and `test_migrations.py` passes.",
        [2], ["E17-S01:db"])
    s.t("be", "BE", "be", 6,
        "Edit warning-sign rules, targets and check-in days with doctor approval",
        "Serve `PUT /api/v1/journey-templates/{template_id}/rules` (LLD api-care): the quality coordinator adds rules "
        "(field, operator, value, severity), response targets and check-in days; a change creates a new template "
        "version in `pending_approval` that applies to new check-ins only after a Journey approver approves it. "
        "Activating any journey without red and amber targets is refused with 422 `RESPONSE_TARGETS_REQUIRED` and "
        "the text Set nurse response targets first. Without F17 the API returns 403 `FEATURE_NOT_IN_PLAN`; audit "
        "`journey.rule_update` with before and after; a tenant B pathway returns 404. "
        "Done when: E17-S08-AC1 to AC4 pass in `" + BE_TESTS + "/integration/care/test_journey_rules.py`.",
        [1, 2, 3, 4], ["db", "E17-S01:be", "P2-S07-T02"])
    s.t("fe", "FE", "fe", 2,
        "Add rule, target and schedule calls to the data layer",
        "Hooks in `apps/web/features/journeys/use-rules.ts` with If-Match and field errors. "
        "Done when: Vitest covers the targets refusal of E17-S08-AC2.",
        [2], ["be"])
    s.t("ui", "FE", "ui", 6,
        "Build the rules editor with pending state, targets and check-in days",
        "Rules editor on `/journeys`: rule rows with field, operator, value and severity, a Pending badge until "
        "approval, red and amber targets, check-in days, hidden on the Clinic plan, " + STAFF_LANG + ", per the "
        "slotsense-design skill. "
        "Done when: the CI part of the editor check in E17-S08-AC4 passes and AC3 hides the section.",
        [1, 3, 4], ["fe"])
    s.t("sec", "SEC", "sec", 1,
        "Review rule editing for entitlement, approval and scope",
        "Verifies CTL-03 (F17 gate), CTL-49 (doctor approval before rules apply), CTL-15 (tenant B 404) and CTL-57. "
        "Done when: E17-S08-AC1, AC3 and AC4 are confirmed.",
        [1, 3, 4], ["be"])
    s.t("doc", "DOC", "be", 1,
        "Document the rules endpoint and `RESPONSE_TARGETS_REQUIRED`",
        "Update `docs/api/staff-api.md`. "
        "Done when: the guide covers E17-S08-AC1 and AC2.",
        [1, 2], ["be"])
    s.qa(6, "Automate every E17-S08 criterion",
         "`" + BE_TESTS + "/integration/care/test_journey_rules.py` (AC1 pending until approval then applied to new "
         "check-ins, AC2 activation refused without targets in service and database, AC3 403 `FEATURE_NOT_IN_PLAN` "
         "on the Clinic plan, AC4 audit and " + ISO + ") and `" + WEB_E2E + "/journey-rules.spec.ts` with a " + A11Y +
         " (AC4). "
         "Done when: all four criteria pass in CI and the manual screen-reader pass is recorded.",
         ["ui", "sec"])
    return s


def s09() -> Story:
    s = Story("E17-S09")
    s.t("db", "DB", "db", 1,
        "Allow the `journey` purpose on send records",
        "Widen the `messages.purpose` CHECK (E14-S10-T01) with `journey`. Journey messages are "
        "`meter.whatsapp_message` or `meter.sms_segment` events with `attributes.purpose` `journey`; no separate "
        "journey meter exists. `usage_events` stays append-only (E05-S07-T01). "
        "Done when: E17-S09-AC1 and AC4 have their storage and `test_migrations.py` passes.",
        [1, 4], ["E14-S10:db", "E05-S07-T01"])
    s.t("be", "BE", "be", 3,
        "Carry the `journey` purpose into the one usage event of each journey message",
        "Journey sends write purpose `journey` on the send record; the E03-S09 metering consumer, extended by "
        "E14-S10-T02, copies it into the attributes of the one usage event per message (tenant, facility, provider "
        "message ID); retries add nothing; the E05 usage page reads today's ledger rows directly (not the hourly "
        "`usage_rollups`), so counts by purpose appear within 15 minutes. "
        "Done when: E17-S09-AC1 to AC3 pass in `" + BE_TESTS + "/integration/platform/test_journey_metering.py`.",
        [1, 2, 3], ["db", "E17-S03:be", "E14-S10:be"])
    s.t("sec", "SEC", "sec", 1,
        "Review journey metering for one event per message and tenant scope",
        "Verifies CTL-16, CTL-24 (one event per provider message ID, no second meter) and the T5 append-only rule. "
        "Done when: E17-S09-AC1, AC2 and AC4 are confirmed.",
        [1, 2, 4], ["be"])
    s.qa(4, "Automate every E17-S09 criterion",
         "`" + BE_TESTS + "/integration/platform/test_journey_metering.py`: AC1 one event per message with purpose "
         "`journey` and no other event, AC2 retry writes nothing, AC3 usage page by purpose within 15 minutes, AC4 "
         "UPDATE and DELETE refused and " + ISO + ". "
         "Done when: all four criteria pass in CI.",
         ["be", "sec"])
    return s


STORIES = [s06, s07, s08, s09]
