"""E14 No-show prevention and smart waitlist: stories S06-S10 (S06-S08 release R2, S09-S10 release R1).

Task order and keys are frozen (ids are published); new tasks go at the end of a story.
"""

from common import A11Y, BE_TESTS, ISO, STAFF_LANG, STAFF_LANG_R1, WEB_E2E, Story


def s06() -> Story:
    s = Story("E14-S06")
    s.t("db", "DB", "db", 1,
        "Allow call-list outcomes on `reminders`",
        "Widen the `reminders.patient_action` CHECK (data LLD 3.11: confirmed, reschedule_requested, cancelled) with "
        "`rescheduled`, `unreachable` and `call_failed`; call-list entries are `reminders` rows of type `call`, as the "
        "LLD note on high-risk bookings suggests. The story lists no DB layer; outcomes need these values. "
        "Done when: E14-S06-AC2 and AC6 have their storage and `test_migrations.py` passes.",
        [2, 6], ["E14-S01:db"])
    s.t("be", "BE", "be", 8,
        "Build tomorrow's high-risk call list at 07:00 and record call outcomes",
        "Job `noshow.call_list` at 07:00 tenant time creates one `reminders` row of type `call` per High-risk booking "
        "for tomorrow; `GET /api/v1/outreach/high-risk?date=` (LLD) returns them in the agent's branch scope sorted "
        "by appointment time with reasons. `POST /api/v1/outreach/calls/{reminder_id}/outcome` (LLD api-scheduling) "
        "records confirmed, rescheduled, cancelled or unreachable and applies any booking change through the normal "
        "booking service; audit `risk_call.outcome` with the actor. Tenant B IDs return 404. "
        "Done when: E14-S06-AC1, AC2 and AC5 pass in `" + BE_TESTS + "/integration/scheduling/test_call_list.py`.",
        [1, 2, 5], ["db", "E14-S05:be", "P2-S09-T01"])
    s.t("int", "INT", "int", 6,
        "Place calls by click-to-call or the voice agent and return failures to the human list",
        "Click-to-call through the tenant's telephony adapter (E12-S02-T03). When the tenant enabled voice-agent "
        "outreach, hand the list to the E11-S07-T03 outbound path, which calls only from the hospital's declared "
        "numbers within its call hours; each call's result is written back to the call-list row. A voice-agent or "
        "telephony failure sets outcome `call_failed`, returns the booking to the human list and changes no booking. "
        "Done when: E14-S06-AC1, AC3 and AC6 pass with fake telephony and voice adapters.",
        [1, 3, 6], ["be", "E12-S02-T03", "E11-S07-T03"])
    s.t("fe", "FE", "fe", 2,
        "Add call-list and outcome calls to the data layer",
        "Client calls, zod schemas and outcome mutation with `Idempotency-Key` in "
        "`apps/web/features/outreach/use-call-list.ts`. "
        "Done when: Vitest covers the outcome call of E14-S06-AC2.",
        [2], ["be"])
    s.t("ui", "FE", "ui", 6,
        "Build the daily call list on `/outreach`",
        "Add `apps/web/app/(staff)/outreach/page.tsx` (frontend LLD 12.5): list with reasons, Call action, outcome "
        "dialog and call results, " + STAFF_LANG + ", per the slotsense-design skill. "
        "Done when: the CI part of E14-S06-AC4 passes its Playwright and axe checks.",
        [4], ["fe"])
    s.t("sec", "SEC", "sec", 2,
        "Review outreach calls for caller-ID rules, scope and audit",
        "Verifies CTL-36 (calls only from the tenant's declared numbers and hours), CTL-15 (branch scope, tenant B "
        "404) and CTL-57 (`risk_call.outcome`). "
        "Done when: E14-S06-AC3 and AC5 are confirmed.",
        [3, 5], ["int"])
    s.t("doc", "DOC", "be", 1,
        "Document the call-list and outcome endpoints",
        "Update `docs/api/staff-api.md` for the call list, outcomes and the 07:00 job. "
        "Done when: the guide covers E14-S06-AC1 and AC2.",
        [1, 2], ["be"])
    s.qa(6, "Automate every E14-S06 criterion",
         "`" + BE_TESTS + "/integration/scheduling/test_call_list.py` with fake telephony and voice adapters (AC1 "
         "07:00 list in scope and order, AC2 outcome through the booking service and audit, AC3 caller ID and hours, "
         "AC5 " + ISO + ", AC6 failure returns to the human list unchanged) and `" + WEB_E2E + "/outreach.spec.ts` "
         "with a " + A11Y + " (AC4). "
         "Done when: all six criteria pass in CI and the manual screen-reader pass is recorded.",
         ["ui", "sec"])
    return s


def s07() -> Story:
    s = Story("E14-S07")
    s.t("db", "DB", "db", 2,
        "Allow an `overbook` hold kind for staff-approved extra slots",
        "Widen `slot_holds.kind` (data LLD 3.6: payment, his, waitlist) with `overbook`, outside the waitlist "
        "exclusion constraint, so an applied suggestion is an extra slot that a later booking fills with "
        "`appointments.is_overbook`. The story lists no DB layer; an extra slot needs a row. "
        "Done when: E14-S07-AC2 has its storage and `test_migrations.py` passes.",
        [2], ["E14-S04:db"])
    s.t("be", "BE", "be", 8,
        "Suggest overbooking per session and apply it only on a staff tap within the limit",
        "In `scheduling/app/overbooking.py`: `GET /api/v1/overbooking-suggestions` (LLD) sums no-show probabilities "
        "per session and, when the sum is at least 1.0 and the session's `doctor_schedules.overbook_limit` "
        "(E14-S09) is above 0, returns the expected no-shows and a proposed extra slot time; nothing is created. "
        "`POST /api/v1/overbooking-suggestions/{suggestion_id}/apply` (LLD) creates the `overbook` hold under the "
        "doctor's advisory lock, never past the per-session limit, with audit `overbook.apply` storing the "
        "suggestion values and the actor; a limit of 0 returns 422 `OVERBOOKING_DISABLED` and no suggestion is "
        "shown; tenant B session IDs return 404. "
        "Done when: E14-S07-AC1 to AC4 pass in `" + BE_TESTS + "/integration/scheduling/test_overbooking.py`.",
        [1, 2, 3, 4], ["db", "E14-S05:be", "E14-S09:be"])
    s.t("fe", "FE", "fe", 2,
        "Add suggestion and apply calls to the data layer",
        "Client calls with `Idempotency-Key`, never optimistic, in `apps/web/features/outreach/use-overbooking.ts`. "
        "Done when: Vitest covers apply and the `OVERBOOKING_DISABLED` message.",
        [2, 3], ["be"])
    s.t("ui", "FE", "ui", 4,
        "Build the suggestion card with an explicit Apply",
        "Suggestion card on `/outreach` and the schedule: expected no-shows, proposed time, Apply and Dismiss, "
        + STAFF_LANG + ", per the slotsense-design skill. "
        "Done when: the CI part of E14-S07-AC5 passes its Playwright and axe checks.",
        [5], ["fe"])
    s.t("sec", "SEC", "sec", 2,
        "Review overbooking for human approval and limits",
        "Verifies CTL-49 (nothing created without a staff Apply), CTL-24 (limit enforced under concurrent applies), "
        "CTL-15 (tenant B 404) and CTL-57 (`overbook.apply`). "
        "Done when: E14-S07-AC1, AC2 and AC4 are confirmed.",
        [1, 2, 4], ["be"])
    s.t("doc", "DOC", "be", 1,
        "Document the overbooking endpoints and `OVERBOOKING_DISABLED`",
        "Update `docs/api/staff-api.md`. "
        "Done when: the guide covers E14-S07-AC2 and AC3.",
        [2, 3], ["be"])
    s.qa(6, "Automate every E14-S07 criterion",
         "`" + BE_TESTS + "/integration/scheduling/test_overbooking.py` (AC1 card values and nothing created, AC2 "
         "limit under parallel applies and audit, AC3 422 at limit 0, AC4 " + ISO + ") and `" + WEB_E2E +
         "/overbooking.spec.ts` with a " + A11Y + " (AC5). "
         "Done when: all five criteria pass in CI and the manual screen-reader pass is recorded.",
         ["ui", "sec"])
    return s


def s08() -> Story:
    s = Story("E14-S08")
    s.t("db", "DB", "db", 2,
        "Index appointment outcomes for training reads",
        "Add `ix_appointments_tenant_outcome (tenant_id, status, start_time) WHERE status IN ('completed', "
        "'no_show')` built CONCURRENTLY, and confirm `prediction_models` (data LLD 3.8, revision 0019) carries the "
        "model card in `metrics_doc` and the approver in `approved_by`. "
        "Done when: E14-S08-AC1 reads use the index (EXPLAIN in the plan test) and `test_migrations.py` passes.",
        [1], ["P2-S04-T05"])
    s.t("ai", "AI", "ai", 12,
        "Train a per-tenant no-show model on scheduling history only and propose it on an AUC gate",
        "Job `noshow_model.train` (LLD 8.5, monthly, 2-hour limit) in `scheduling/app/no_show_model.py`: runs only "
        "for tenants with at least 5,000 completed or no-show appointments, reads only the tenant's rows (all its "
        "branches; a chain is one tenant under ADR-204), and builds features from an allow-list: lead time, past "
        "no-shows, confirmations, weekday, session, channel; name, phone, address, religion, caste and free text can "
        "never be features. Time-based holdout; when the AUC is at least the rules' AUC plus 0.05 the run writes a "
        "`prediction_models` row in `candidate` with a model card (features, period, AUC, calibration) for a person "
        "to approve; otherwise the rules stay and the result is logged. Training never activates. Classical ML only; "
        "the library is a new dependency to approve first. "
        "Done when: E14-S08-AC1 and AC3 and the proposal part of AC2 pass, including a seeded second tenant that is "
        "never read.",
        [1, 2, 3], ["db", "E14-S05:be", "P4-S03-T02"])
    s.t("be", "BE", "be", 4,
        "Activate the no-show model only on a person's approval, and add the kill switch",
        "Activation goes through `POST /api/v1/prediction-models/{model_id}/activate` (built in E13-S07-T05 for every "
        "model kind), open only to the `models.activate` permission: it records the approver in `approved_by`, flips "
        "`prediction_models.status` in one transaction (a failed or partial run is never activatable) and writes "
        "audit `risk_model.activate` with the model card ID. The kill switch is the tenant feature switch "
        "`F14.risk_model` (settings cache under 30 s), so scoring reverts to the rules within 1 minute, with audit "
        "`risk_model.disable`. The story lists no FE layer; approval is through the staff API by a permitted user. "
        "Done when: the approval part of E14-S08-AC2, AC4 and AC5 pass in `" + BE_TESTS +
        "/integration/scheduling/test_no_show_model.py`.",
        [2, 4, 5], ["ai", "E13-S07:be-report", "P2-S07-T02"])
    s.t("ops", "OPS", "ops", 4,
        "Run training in Mumbai with a 2-hour limit, alarms and tenant-prefixed artifacts",
        "Size the heavy worker task for training in `infrastructure/terraform` (ECS module of P1-S03-T03), enforce "
        "the 2-hour limit, alarm on failure or overrun to the on-call route (P5-S04-T02), and keep model files under "
        "the tenant prefix in the `ap-south-1` bucket with SSE-KMS. "
        "Done when: E14-S08-AC1 (Mumbai) and AC5 (alert on failure) are shown in a staging run.",
        [1, 5], ["ai", "P1-S03-T03", "P5-S04-T02"])
    s.t("sec", "SEC", "sec", 3,
        "Review model training for isolation, prohibited features and governance",
        "Verifies CTL-16 and CTL-17 (one tenant's rows only), CTL-18 (tenant-prefixed artifacts), CTL-45 and CTL-42 "
        "(no prohibited attributes; purpose limitation) and CTL-51 (a person activates, recorded as approver; model "
        "card kept). "
        "Done when: E14-S08-AC1 to AC3 are confirmed.",
        [1, 2, 3], ["be"])
    s.t("doc", "DOC", "ops", 1,
        "Add model training, approval and the kill switch to the runbook",
        "Update `docs/operations/runbook.md` with the training job, its alarms, how a permitted person approves a "
        "proposed model and how to switch the model off. "
        "Done when: the runbook covers E14-S08-AC2, AC4 and AC5.",
        [2, 4, 5], ["ops", "be"])
    s.qa(8, "Automate every E14-S08 criterion",
         "`" + BE_TESTS + "/integration/scheduling/test_no_show_model.py` on synthetic data: AC1 threshold and a "
         "seeded tenant B excluded; AC2 proposal only above rules plus 0.05 with a model card, and activation only by "
         "a user with `models.activate`, recorded as approver; AC3 feature allow-list test; AC4 rules within 1 minute "
         "and audit; AC5 failure and timeout keep the previous model with an alert and activation audit. "
         "Done when: all five criteria pass in CI.",
         ["ops", "sec"])
    return s


def s09() -> Story:
    s = Story("E14-S09")
    s.t("db", "DB", "db", 2,
        "Store the overbooking limit per roster session",
        "Add `doctor_schedules.overbook_limit smallint NOT NULL DEFAULT 0` (0-10) as data LLD 3.4 now specifies. "
        "Reminder schedule, waitlist rules and risk bands live in `clinic_settings.settings_doc` and "
        "`branch_settings.overrides_doc` (no DDL). "
        "Done when: E14-S09-AC1 has its storage and `test_migrations.py` passes.",
        [1], ["P2-S06-T01"])
    s.t("be", "BE", "be", 6,
        "Validate and save no-show settings with plan-gated sections and audit",
        "Add a `NoShowSettings` Pydantic model with the catalogue keys (backend LLD 11.5): `reminders.offsets` (up "
        "to 4, each a whole number of hours from 1 to 168), `waitlist.batch_size`, `waitlist.offer_expiry_minutes` "
        "(5-60), `waitlist.min_notice_minutes`, `waitlist.cutoff_minutes`, `waitlist.max_active_entries`, "
        "`waitlist.confirm_hold_minutes` (5-30, added by E14-S04-T07) and `noshow.risk_bands`, served through `PUT /api/v1/reminder-policies` and "
        "`PATCH /api/v1/branches/{branch_id}/settings` (LLD) with If-Match, and the per-session overbooking limit "
        "through the roster API. Values apply from the next scheduler run within 5 minutes (settings cache under "
        "30 s); out-of-range values return 422 naming the field; risk thresholds and overbooking return 403 "
        "`FEATURE_NOT_IN_PLAN` without F14.risk while reminders and waitlist stay editable; audit "
        "`noshow.settings_update` with before and after; a tenant B branch returns 404. "
        "Done when: E14-S09-AC1 to AC3 pass in `" + BE_TESTS + "/integration/platform/test_noshow_settings.py`.",
        [1, 2, 3], ["db", "P2-S06-T03", "P2-S07-T02"])
    s.t("fe", "FE", "fe", 2,
        "Add no-show settings reads and writes with ETag handling",
        "Client calls with If-Match and field-error mapping in `apps/web/features/settings/use-noshow-settings.ts`. "
        "Done when: Vitest covers 422 field mapping and hidden sections for E14-S09-AC1 and AC2.",
        [1, 2], ["be", "P2-S06-T04"])
    s.t("ui", "FE", "ui", 4,
        "Build the No-show section of the branch settings page",
        "No-show section in `/settings/branches/[branchId]`: reminder offsets in whole hours, waitlist rules, "
        "overbooking limits and risk bands, with the last two hidden on the Clinic plan, " + STAFF_LANG_R1 + ", per "
        "the slotsense-design skill. "
        "Done when: the CI part of the page check in E14-S09-AC3 passes and AC2 hides the sections.",
        [2, 3], ["fe"])
    s.t("sec", "SEC", "sec", 1,
        "Review no-show settings for entitlement, validation and scope",
        "Verifies CTL-03, CTL-21, CTL-15 (tenant B branch 404) and CTL-57. "
        "Done when: E14-S09-AC2 and AC3 are confirmed.",
        [2, 3], ["be"])
    s.t("doc", "DOC", "be", 1,
        "Document the no-show settings and bounds",
        "Add the keys, defaults and bounds to the tenant settings section of `docs/api/staff-api.md`. "
        "Done when: the docs list every field of E14-S09-AC1.",
        [1], ["be"])
    s.qa(4, "Automate every E14-S09 criterion",
         "`" + BE_TESTS + "/integration/platform/test_noshow_settings.py` (AC1 bounds including an offset that is not "
         "a whole number of hours from 1 to 168, and effect within 5 minutes; AC2 Clinic-plan gating; AC3 audit and "
         + ISO + ") and `" + WEB_E2E + "/noshow-settings.spec.ts` with a " + A11Y + " (AC3). "
         "Done when: all three criteria pass in CI and the manual screen-reader pass is recorded.",
         ["ui", "sec"])
    return s


def s10() -> Story:
    s = Story("E14-S10")
    s.t("db", "DB", "db", 1,
        "Record the send purpose on each outbound message",
        "Add `messages.purpose text NULL` with a CHECK on the vocabulary of the data LLD meter catalogue (start with "
        "`reminder`, `waitlist_offer`, `booking`, `other`; E13-S10, E15-S12 and E17-S09 widen it); a metadata-only "
        "change on the partitioned table. The column is not in data LLD 3.7: the catalogue says the purpose comes "
        "from the send record, and Meta's status webhook only gives the message ID. There is no reminder meter: "
        "reminders and offers are `meter.whatsapp_message` or `meter.sms_segment` events with that purpose. "
        "Done when: E14-S10-AC1 and AC4 have their storage and `test_migrations.py` passes.",
        [1, 4], ["E05-S07-T01"])
    s.t("be", "BE", "be", 4,
        "Copy the send purpose into the one usage event per message and show today's counts by purpose",
        "`Outbound.send` (P4-S07-T01) stores its `purpose` on the `messages` row; extend the E03-S09-T02 metering "
        "consumer to copy it into `attributes.purpose` of the one usage event it writes from the provider's report "
        "(for SMS, per segment, E03-S09-AC4), with tenant, facility, provider message ID and UTC time; no separate "
        "reminder meter or charge exists. Extend the usage endpoint of E05-S08-T01 so today's counts by purpose come "
        "from `usage_events` directly (not the hourly `usage_rollups`), appear within 15 minutes and match the "
        "delivered count in the message log. "
        "Done when: E14-S10-AC1 to AC3 pass in `" + BE_TESTS + "/integration/platform/test_reminder_metering.py`.",
        [1, 2, 3], ["db", "E14-S01:be-fail", "E14-S04:int", "E03-S09-T02", "E05-S08-T01", "P4-S07-T01"])
    s.t("sec", "SEC", "sec", 1,
        "Review reminder metering for one event per message and tenant scope",
        "Verifies CTL-16 (tenant B sees none of tenant A's events), CTL-24 (one event per provider message ID, no "
        "second meter) and the T5 append-only rule. "
        "Done when: E14-S10-AC1, AC2 and AC4 are confirmed.",
        [1, 2, 4], ["be"])
    s.qa(4, "Automate every E14-S10 criterion",
         "`" + BE_TESTS + "/integration/platform/test_reminder_metering.py`: AC1 one event per message (segments for "
         "SMS) with purpose `reminder` or `waitlist_offer` and no other event, AC2 retry with the same ID writes "
         "nothing, AC3 usage page counts by purpose equal the message log within 15 minutes, AC4 UPDATE and DELETE "
         "refused and " + ISO + ". "
         "Done when: all four criteria pass in CI.",
         ["be", "sec"])
    return s


STORIES = [s06, s07, s08, s09, s10]
