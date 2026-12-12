"""E13 Smart OPD queue and live wait time: stories S06-S10 (release R2).

Task order and keys are frozen (ids are published); new tasks go at the end of a story.
"""

from common import A11Y, BE_TESTS, ISO, RLS, STAFF_LANG, WEB_E2E, Story


def s06() -> Story:
    s = Story("E13-S06")
    s.t("be", "BE", "be", 8,
        "Announce doctor delays and leave to affected patients above the tenant threshold",
        "Use `POST /api/v1/queue/rooms/{room_id}/delay` (LLD) to write `doctor_delays` and, when the delay is at "
        "or above the branch threshold `queue.delay_alert_minutes` (default 30, set in E13-S09), send one message "
        "with the new expected time to patients booked in the rest of the session and patients in the queue; "
        "nothing for smaller delays; one message per patient per delay row (notification idempotency key). Leave "
        "saved through the org leave service of E01-S04-T03 emits `leave.added`; the scheduling handler lists that "
        "day's booked appointments and sends each patient a Rebook and Cancel message. Tenant B doctors return 404 "
        "and send nothing. "
        "Done when: E13-S06-AC1, AC2 and AC6 pass in `" + BE_TESTS + "/integration/scheduling/test_delay_alerts.py`.",
        [1, 2, 6], ["E13-S02:be-call", "E01-S04-T03", "P4-S07-T01"])
    s.t("be-rebook", "BE", "be", 8,
        "Rebook or cancel from the alert through the booking service, with the HIS pending path",
        "Button handler in `scheduling/app/delay_rebook.py`: Rebook reads up to 3 alternatives from "
        "`Availability.search` (same doctor on later days, then same department), never invented; a chosen slot "
        "shows doctor, date, time and patient name and books only after Confirm through `Booking.reschedule`; a "
        "slot just taken returns the next 3 free slots. Where the HIS masters slots, the hold-and-confirm saga of "
        "E04-S04-T02 runs: with no answer within 8 s on each of 2 attempts the new booking stays `pending_his` "
        "(never confirmed), the patient is told the hospital will confirm and given its phone number, a front-desk "
        "work item is opened, and the original appointment is cancelled only when the HIS confirms the new slot. "
        "Button payloads are honoured only for the sender's verified channel identity in the tenant. Audit "
        "`appointment.reschedule` or `appointment.cancel` with actor `patient_button`, source `delay_alert` and "
        "request ID. "
        "Done when: E13-S06-AC2 to AC5 pass in `test_delay_alerts.py` with a fake HIS adapter that times out twice.",
        [2, 3, 4, 5], ["be", "E04-S04-T02"])
    s.t("int", "INT", "int", 4,
        "Send delay and leave templates with Rebook and Cancel buttons in each patient's language",
        "Utility templates `doctor_delay` and `doctor_leave` per locale in the tenant's `message_templates`, quick "
        "replies Rebook and Cancel, and a list message for up to 3 slots, sent through the WhatsApp adapter with "
        "the P4-S05 retry policy. "
        "Done when: the payloads for E13-S06-AC1, AC2 and the patient-language part of AC7 match recorded Meta "
        "fixtures.",
        [1, 2, 7], ["be", "E03-S04-T03"])
    s.t("fe", "FE", "fe", 2,
        "Add Set delay and Mark leave calls to the staff data layer",
        "Client calls with `Idempotency-Key`, zod schemas and a preview count of affected patients in "
        "`apps/web/features/queue/use-delay.ts`; Mark leave reuses the leave calls of E01-S04-T04. "
        "Done when: Vitest covers the calls used by E13-S06-AC1 and AC2.",
        [1, 2], ["be", "E01-S04-T04"])
    s.t("ui", "FE", "ui", 4,
        "Build Set delay on `/queue` and Mark leave on `/schedule`",
        "A Set delay control on the doctor header of `/queue` and a Mark leave action on `/schedule`, each with a "
        "confirmation that states how many patients will be told, " + STAFF_LANG + ", per the slotsense-design skill. "
        "Done when: the CI part of E13-S06-AC7 passes its Playwright and axe checks.",
        [7], ["fe"])
    s.t("sec", "SEC", "sec", 2,
        "Review the delay alert and rebook path for identity binding and the Confirm gate",
        "Verifies CTL-12 and CTL-30 (buttons honoured only from the verified identity in the tenant), CTL-49 "
        "(booking only after Confirm), CTL-15 and CTL-16 (tenant B doctor 404) and CTL-57 (audit fields). "
        "Done when: E13-S06-AC3, AC5 and AC6 are confirmed.",
        [3, 5, 6], ["be-rebook"])
    s.t("doc", "DOC", "be", 1,
        "Document the delay endpoint behaviour and the leave alert",
        "Update `docs/api/staff-api.md` for the delay endpoint threshold and the leave alert side effect. "
        "Done when: the guide covers E13-S06-AC1 and AC2.",
        [1, 2], ["be"])
    s.qa(8, "Automate every E13-S06 criterion",
         "`" + BE_TESTS + "/integration/scheduling/test_delay_alerts.py` with fake WhatsApp and HIS adapters (AC1 "
         "threshold, AC2 12 patients and 3 real slots, AC3 Confirm and slot-taken alternatives, AC4 two 8 s "
         "timeouts give `pending_his`, the phone number, a work item and the original kept until the HIS confirms, "
         "AC5 audit, AC6 404) with " + ISO + "; `" + WEB_E2E + "/delay-leave.spec.ts` with a " + A11Y +
         " and a patient-language check (AC7). "
         "Done when: all seven criteria pass in CI and the manual screen-reader pass is recorded.",
         ["ui", "int", "sec"])
    return s


def s07() -> Story:
    s = Story("E13-S07")
    s.t("db", "DB", "db", 3,
        "Store ETA predictions per token and allow an `opd_eta` model kind",
        "Add `queue_tokens.eta_low_min`, `eta_high_min` and `eta_method` (rule or model version) as data LLD 3.6 "
        "now specifies, an index `ix_queue_tokens_doctor_history (tenant_id, doctor_id, service_date) WHERE "
        "completed_at IS NOT NULL` for the rolling window, and the `prediction_models.kind` value `opd_eta`. "
        "Done when: E13-S07-AC1, AC3 and AC5 have their storage and `test_migrations.py` passes.",
        [1, 3, 5], ["E13-S01:db"])
    s.t("be", "BE", "be", 8,
        "Compute the rule-based ETA range from the doctor's rolling median pace",
        "Pure estimator in `scheduling/domain/eta.py` and service `scheduling/app/eta.py`: ETA = position x rolling "
        "median consult duration for the doctor, weekday and session over the last 20 sessions + the current "
        "late-start offset, shown as the 25th to 75th percentile range; with fewer than 5 completed consultations "
        "use the roster `slot_minutes` and the word about instead of a range. Recompute for the whole queue on "
        "every `queue.called` and persist the range within 5 s. No LLM. "
        "Done when: E13-S07-AC1 and AC2 pass in unit tests and in `" + BE_TESTS + "/integration/scheduling/test_eta.py`.",
        [1, 2], ["db", "E13-S02:be-call"])
    s.t("ai-train", "AI", "ai", 12,
        "Train a per-tenant ETA model nightly and propose it only when it beats the rules",
        "Job `eta_model.train` (LLD 8.5, nightly 02:00 local, 30-minute limit) in `scheduling/app/eta_model.py`: "
        "features from the tenant's own `queue_tokens` and `queue_events` only (all its branches; a chain is one "
        "tenant under ADR-204), with an assertion that every row's `tenant_id` is the tenant's; time-based 14-day "
        "holdout; when the mean absolute error is at least 2 minutes below the rule baseline the run writes a "
        "`prediction_models` row in `candidate` with its MAE figures for a person to approve (E13-S07-T05); "
        "training never activates a model. Model file in S3 under the tenant prefix. Classical regression only, no "
        "LLM; the library is a new dependency to approve before use. "
        "Done when: the training part of E13-S07-AC3 passes with a seeded second tenant whose rows are never read.",
        [3], ["be", "P4-S03-T02", "P2-S09-T01"])
    s.t("ai-guard", "AI", "ai", 4,
        "Revert to the baseline after 3 worse days and on failed or overlong runs",
        "Daily check job: when the active model's MAE exceeds the baseline's for 3 consecutive days, switch back "
        "to the rules automatically and alert the quality team; a failed or over-30-minute training run leaves the "
        "current estimator active and raises an alert (alert defined as code, P5-S04-T02). Every revert writes "
        "audit `eta_model.revert` with both MAE figures. "
        "Done when: E13-S07-AC4 and the revert part of AC6 pass in `test_eta.py` with a fake clock.",
        [4, 6], ["ai-train", "P5-S04-T02"])
    s.t("be-report", "BE", "be", 6,
        "Serve ETA accuracy and let a permitted person activate or reject a proposed model",
        "Serve `GET /api/v1/queue/eta-accuracy?branch_id=&from=&to=` (LLD api-scheduling): per doctor and ISO week "
        "the MAE, the count and the share of patients whose consultant start fell inside their range, branch-scoped "
        "for the quality role. Serve `GET /api/v1/prediction-models?kind=`, `POST "
        "/api/v1/prediction-models/{model_id}/activate` and `.../reject` (LLD 7.3) for every model kind, open only "
        "to the `models.activate` permission (P3-S05-T02): activation sets `approved_by` and `activated_at`, "
        "retires the previous model in one transaction and writes audit `eta_model.activate` naming the approver "
        "with the MAE figures. E14-S08-T03 reuses these endpoints for the no-show model. "
        "Done when: E13-S07-AC5, the approval part of AC3 and the activation part of AC6 pass in `test_eta.py`.",
        [3, 5, 6], ["be", "ai-train", "P3-S05-T02"])
    s.t("fe", "FE", "fe", 1,
        "Add ETA accuracy and model approval calls to the staff data layer",
        "Client calls and zod schemas for the accuracy endpoint and the model list, activate and reject calls "
        "(step-up handled as in P3-S09-T05) in `apps/web/features/queue/use-eta-accuracy.ts`. The story lists no FE "
        "layer; AC3 and AC5 need a screen. "
        "Done when: Vitest covers the schemas for E13-S07-AC3 and AC5.",
        [3, 5], ["be-report"])
    s.t("ui", "FE", "ui", 3,
        "Show ETA accuracy and the proposed model with Approve and Reject",
        "Add `apps/web/app/(staff)/queue/eta-accuracy/page.tsx`: a table per doctor and week, and a card for a "
        "proposed model with its MAE against the baseline and Approve or Reject, " + STAFF_LANG + ", per the "
        "slotsense-design skill. "
        "Done when: E13-S07-AC3 approval and AC5 are visible and pass a Playwright and axe check.",
        [3, 5], ["fe"])
    s.t("sec", "SEC", "sec", 2,
        "Review ETA training and activation for isolation and approval",
        "Verifies CTL-16 and CTL-17 (training job runs in one tenant's context only), CTL-18 (model files under "
        "the tenant prefix), CTL-42 (features are queue timestamps, no personal data) and CTL-51 (a person with "
        "`models.activate` activates; training cannot). "
        "Done when: E13-S07-AC3 isolation and approval are confirmed.",
        [3], ["ai-train", "be-report"])
    s.t("doc", "DOC", "ops", 1,
        "Document the ETA job alerts, the accuracy endpoint and model approval",
        "Runbook entry in `docs/operations/runbook.md` for `eta_model.train` failures, proposals and reverts, and the "
        "accuracy and model endpoints in `docs/api/staff-api.md`. "
        "Done when: the docs cover E13-S07-AC3 to AC6.",
        [3, 4, 5, 6], ["ai-guard", "be-report"])
    s.qa(8, "Automate every E13-S07 criterion",
         "Unit tests for the estimator (AC1 formula and percentiles, AC2 cold start wording); "
         "`" + BE_TESTS + "/integration/scheduling/test_eta.py` (AC1 recompute within 5 s of call next, AC3 proposal "
         "only above the threshold, activation only by a user with `models.activate` and a seeded tenant B never "
         "read, AC4 3-day revert and alert, AC5 report figures, AC6 failure and timeout keep the estimator and audit "
         "both switches); `" + WEB_E2E + "/eta-accuracy.spec.ts`. "
         "Done when: all six criteria pass in CI.",
         ["ai-guard", "ui", "sec"])
    return s


def s08() -> Story:
    s = Story("E13-S08")
    s.t("db", "DB", "db", 4,
        "Create `fact_opd_visits` and `kpi_daily` with the scheduled start for KPI 22",
        "Create `analytics.fact_opd_visits` and `analytics.kpi_daily` (data LLD 3.16) in revision 0026 with "
        + RLS + ", including `fact_opd_visits.scheduled_start` (KPI 22 for appointment patients starts at the later "
        "of scheduled time and arrival, E13-S08-AC1). This R2 task creates the tables E22-S01-T01 (R3) also lists; "
        "that task should depend on this one. "
        "Done when: E13-S08-AC1, AC2 and AC5 have their storage and `test_migrations.py` passes.",
        [1, 2, 5], ["P2-S04-T05"])
    s.t("be", "BE", "be", 8,
        "Compute monthly KPI 22 from system timestamps with exclusions and no sampling",
        "In `analytics/app/kpi22.py`, run by `kpi.refresh` on the 1st for the previous month (LLD 8.5): copy each "
        "visit from `queue_tokens` into `fact_opd_visits`; an appointment patient's clock starts at the later of "
        "the scheduled time and arrival in OPD and the wait is floored at 0; a walk-in's clock starts at arrival; "
        "only `consultant_started_at` stops it, never a resident's or junior doctor's `pre_assessment_at`. The value "
        "is total waiting minutes divided by the number of outpatients with a consultant start; visits without one "
        "(left without being seen, cancelled after arrival) are counted and listed with their reason. Store per "
        "branch, department and doctor in `kpi_daily` with the as-of time. The late-arrival reading is confirmed by "
        "the Quality and NABH coordinator before the first submission (story notes). "
        "Done when: E13-S08-AC1 and AC2 pass in `" + BE_TESTS + "/integration/analytics/test_kpi22.py` with the four "
        "worked examples (25, 0, 10 and 42 minutes) and a resident start that does not stop the clock.",
        [1, 2], ["db", "E13-S02:be-start", "P2-S09-T01"])
    s.t("be-correct", "BE", "be", 4,
        "Let the quality coordinator correct a consultant start with a mandatory reason",
        "Serve `POST /api/v1/queue/tokens/{token_id}/corrections` (LLD api-scheduling), quality role only: write a "
        "`queue_events` row `corrected` with old and new values and the reason, update `consultant_started_at` "
        "with source `correction`, and audit `kpi22.correction` with actor, reason and before/after. The next "
        "refresh uses the corrected value. "
        "Done when: E13-S08-AC3 passes in `test_kpi22.py`.",
        [3], ["db", "E13-S02:be-start"])
    s.t("be-read", "BE", "be", 6,
        "Serve KPI 22 by branch, department and doctor and export it as CSV and PDF",
        "Serve KPI 22 through `GET /api/v1/analytics/metrics/{metric_key}` with key `nabh_kpi22` (LLD api-analytics; "
        "gated by F13 for this metric although the route family is F22) and exports through `POST /api/v1/analytics/exports` on the "
        "`exports` queue: formula, counts, exclusions, corrections count and data-as-of time per branch, department "
        "and doctor. A branch admin sees only their branch; a tenant B branch ID returns 404. "
        "Done when: E13-S08-AC4 and AC5 pass in `test_kpi22.py`.",
        [4, 5], ["be"])
    s.t("fe", "FE", "fe", 2,
        "Add KPI 22 queries, correction and export polling to the data layer",
        "Client calls, zod schemas and export-job polling in `apps/web/features/analytics/use-kpi22.ts`. "
        "Done when: Vitest covers the calls behind E13-S08-AC3 and AC4.",
        [3, 4], ["be-read", "be-correct"])
    s.t("ui", "FE", "ui", 8,
        "Build the KPI 22 screen with a data table for every chart",
        "Add `apps/web/app/(staff)/analytics/kpi22/page.tsx` (the `/analytics` group is E22's): monthly value with "
        "the formula, chart plus equivalent table, exclusions list, a correction dialog with a required reason, CSV "
        "and PDF export, " + STAFF_LANG + ", per the slotsense-design skill. "
        "Done when: the CI part of E13-S08-AC6 passes and AC3 and AC4 are usable by keyboard.",
        [3, 4, 6], ["fe"])
    s.t("sec", "SEC", "sec", 2,
        "Review KPI 22 data scope, exports and corrections",
        "Verifies CTL-19 (tenant-safe analytics on RLS roll-up tables), CTL-15 (branch scope and 404), CTL-42 "
        "(exports carry no names) and CTL-57 (`kpi22.correction` with before and after). "
        "Done when: E13-S08-AC3 to AC5 are confirmed.",
        [3, 4, 5], ["be-read", "be-correct"])
    s.t("doc", "DOC", "be", 1,
        "Document the KPI 22 metric, method note and correction endpoint",
        "Add the method note (clock rules and exclusions) to the analytics catalogue entry and update "
        "`docs/api/staff-api.md` for the metric, export and correction endpoints. "
        "Done when: the docs state the formula and exclusions of E13-S08-AC1 and AC2.",
        [1, 2], ["be-read"])
    s.qa(8, "Automate every E13-S08 criterion",
         "`" + BE_TESTS + "/integration/analytics/test_kpi22.py` (AC1 25, 0, 10 and 42 minutes and a resident start "
         "that does not stop the clock; AC2 formula and exclusions; AC3 both values kept and audit; AC4 CSV and PDF "
         "contents; AC5 branch scope) with " + ISO + "; `" + WEB_E2E + "/kpi22.spec.ts` with a " + A11Y +
         " and a table for every chart (AC6). "
         "Done when: all six criteria pass in CI and the manual screen-reader pass is recorded.",
         ["ui", "sec"])
    return s


def s09() -> Story:
    s = Story("E13-S09")
    s.t("db", "DB", "db", 2,
        "Mark sensitive departments per branch for the display filter",
        "Add `branch_departments.is_sensitive boolean NOT NULL DEFAULT false` as data LLD 3.4 now specifies, so the "
        "display feed filters by a column instead of a list inside JSON; the other queue settings live in "
        "`clinic_settings.settings_doc` and `branch_settings.overrides_doc` (no DDL). "
        "Done when: E13-S09-AC1 has its storage and `test_migrations.py` passes.",
        [1], ["P2-S06-T01"])
    s.t("be", "BE", "be", 6,
        "Validate and save queue settings per branch with plan gating and audit",
        "Add a `QueueSettings` Pydantic model with the catalogue keys (backend LLD 11.5): `queue.token_prefix` (1-4 "
        "letters or digits), `queue.interleave_ratio`, `queue.recall_minutes`, `queue.delay_alert_minutes` (10-120), "
        "`queue.update_cap` (1-6), `queue.update_position`, `queue.update_eta_shift_minutes` and `queue.sms_updates`, to the "
        "platform `TenantSettings` service and serve it through `PATCH /api/v1/branches/{branch_id}/settings` and "
        "`PATCH /api/v1/tenant/settings` (LLD api-platform) with If-Match; branch values override the tenant default "
        "and take effect for the next session. Out-of-range values return 422 `VALIDATION_ERROR` naming the field; "
        "without F13 the API returns 403 `FEATURE_NOT_IN_PLAN`; audit `queue.settings_update` with before and after; "
        "a tenant B branch returns 404. "
        "Done when: E13-S09-AC1 to AC3 pass in `" + BE_TESTS + "/integration/platform/test_queue_settings.py`.",
        [1, 2, 3], ["db", "P2-S06-T03", "P2-S07-T02"])
    s.t("fe", "FE", "fe", 2,
        "Add queue settings reads and writes with ETag handling",
        "Client calls with If-Match and field-error mapping (frontend LLD 12.13) in "
        "`apps/web/features/settings/use-queue-settings.ts`; entitlement read from `/auth/me` (P2-S07-T06). "
        "Done when: Vitest covers 422 field mapping and the hidden state for E13-S09-AC1 and AC2.",
        [1, 2], ["be", "P2-S07-T06"])
    s.t("ui", "FE", "ui", 4,
        "Build the Queue section of the branch settings page",
        "Queue section in `/settings/branches/[branchId]` showing effective value and source per field, hidden on "
        "the Clinic plan, " + STAFF_LANG + ", per the slotsense-design skill. "
        "Done when: the CI part of E13-S09-AC4 passes and AC2 hides the menu.",
        [2, 4], ["fe"])
    s.t("sec", "SEC", "sec", 1,
        "Review queue settings for entitlement, validation and scope",
        "Verifies CTL-03 (F13 gate), CTL-21 (bounds), CTL-15 (tenant B branch 404) and CTL-57 (audit). "
        "Done when: E13-S09-AC2 and AC3 are confirmed.",
        [2, 3], ["be"])
    s.t("doc", "DOC", "be", 1,
        "Document the queue settings and their bounds",
        "Add the queue keys, defaults and bounds to the tenant settings section of `docs/api/staff-api.md`. "
        "Done when: the docs list every field of E13-S09-AC1.",
        [1], ["be"])
    s.qa(4, "Automate every E13-S09 criterion",
         "`" + BE_TESTS + "/integration/platform/test_queue_settings.py` (AC1 bounds, override and next-session "
         "effect; AC2 403 `FEATURE_NOT_IN_PLAN` on the Clinic plan; AC3 audit and tenant B 404) with " + ISO + "; `"
         + WEB_E2E + "/queue-settings.spec.ts` with a " + A11Y + " (AC4). "
         "Done when: all four criteria pass in CI and the manual screen-reader pass is recorded.",
         ["ui", "sec"])
    return s


def s10() -> Story:
    s = Story("E13-S10")
    s.t("db", "DB", "db", 1,
        "Allow the `queue_update` purpose on send records",
        "Widen the CHECK on `messages.purpose` (added by E14-S10-T01; not in data LLD 3.7) with `queue_update`. "
        "There is no separate queue meter: queue updates are `meter.whatsapp_message` events whose "
        "`attributes.purpose` is `queue_update` (data LLD meter catalogue). `usage_events` stays append-only "
        "(E05-S07-T01). "
        "Done when: E13-S10-AC1 and AC4 have their storage and `test_migrations.py` passes.",
        [1, 4], ["E14-S10:db", "E05-S07-T01"])
    s.t("be", "BE", "be", 4,
        "Carry the `queue_update` purpose into the one usage event of each queue message",
        "The queue sender writes purpose `queue_update` on the send record (`messages.purpose`), and the E03-S09 "
        "metering consumer (extended by E14-S10-T02) copies it into `attributes.purpose` of the single usage event "
        "it writes from Meta's status webhook, with tenant, facility (the token's branch), Meta message ID and UTC "
        "time; no second meter event or charge is written, and a failed send writes nothing. The E05 usage page "
        "reads today's events from the ledger directly (not the hourly `usage_rollups`), so the day's queue-update "
        "count by purpose appears within 15 minutes. "
        "Done when: E13-S10-AC1 to AC3 pass in `" + BE_TESTS + "/integration/platform/test_queue_metering.py`.",
        [1, 2, 3], ["db", "E13-S05:int", "E14-S10:be"])
    s.t("sec", "SEC", "sec", 1,
        "Review queue metering for one event per message and tenant scope",
        "Verifies CTL-16 (tenant B sees no tenant A events), CTL-24 (one event per provider message ID, no second "
        "meter) and the T5 append-only rule on `usage_events`. "
        "Done when: E13-S10-AC1, AC2 and AC4 are confirmed.",
        [1, 2, 4], ["be"])
    s.qa(4, "Automate every E13-S10 criterion",
         "`" + BE_TESTS + "/integration/platform/test_queue_metering.py`: AC1 one `meter.whatsapp_message` event "
         "with purpose `queue_update` and no other event, AC2 retry with the same Meta ID writes nothing, AC3 failed "
         "send writes nothing and the usage page count by purpose appears within 15 minutes, AC4 UPDATE and DELETE "
         "refused for the app role and " + ISO + ". "
         "Done when: all four criteria pass in CI.",
         ["be", "sec"])
    return s


STORIES = [s06, s07, s08, s09, s10]
