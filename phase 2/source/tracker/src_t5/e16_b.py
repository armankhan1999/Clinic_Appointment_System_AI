"""E16 Video teleconsultation for follow-ups: stories S06-S09 (release R2).

Task order and keys are frozen (ids are published); new tasks go at the end of a story.
"""

from common import A11Y, BE_TESTS, ISO, PAT_E2E, RLS, STAFF_LANG, WEB_E2E, Story


def s06() -> Story:
    s = Story("E16-S06")
    s.t("db", "DB", "db", 3,
        "Create the teleconsult interaction log as an append-only table",
        "Add `teleconsult_events` as data LLD 3.10 now specifies (profile A, RLS T1 plus T5, retention of "
        "teleconsult records; events joined, left, reconnected, mode_switched, consent_given, consent_declined, "
        "recording_started; `provider_event_id` so a LiveKit redelivery is a no-op) in revision 0024 after "
        "`teleconsults` (E16-S02-T06), with " + RLS + ", and register it with the erasure cascade of E02-S06-T01. "
        "Widen `consent_records.purpose` with `video_recording`. The story lists no DB layer; AC2 and AC3 need the log. "
        "Done when: E16-S06-AC2, AC3 and AC5 have their storage and `test_migrations.py` passes.",
        [2, 3, 5], ["E16-S02:db-tc", "E02-S06-T01"])
    s.t("ops", "OPS", "ops", 8,
        "Keep media and TURN in ap-south-1 with no cloud services and no default egress",
        "In `infrastructure/terraform` and the LiveKit config: media and TURN only on EC2 in `ap-south-1` with "
        "Elastic IPs, no LiveKit Cloud project and no analytics endpoint configured, Egress disabled unless a tenant "
        "turns recording on, and a scripted test call that collects ICE candidates and checks every address against "
        "the Mumbai Elastic IP list, run on staging and once on production after each LiveKit change with the ICE "
        "candidate log attached to the QA record. Recording egress, when enabled, writes only to the tenant's S3 "
        "prefix in `ap-south-1` with SSE-KMS. "
        "Done when: E16-S06-AC1 passes the ICE candidate check on staging and production and AC2 and AC4 are shown "
        "in config.",
        [1, 2, 4], ["E16-S03:ops"])
    s.t("be", "BE", "be", 8,
        "Log joins, leaves, mode switches and consent, and start recording only after Agree",
        "LiveKit webhooks (gateway `/v1/livekit`, inbox-integration queue, LLD 10.6; inbox processing of "
        "P4-S04-T04) and our own join-token and event calls write `teleconsult_events`; room names stay "
        "`tc-<teleconsult_id>` with no patient data. By default no recording or egress is started. A tenant with "
        "recording on starts egress only after the patient taps Agree (consent row `video_recording`), sets "
        "`recording_consent_record_id`, and writes audit `teleconsult.recording_start`. The log follows the "
        "tenant's retention class and the erasure step deletes it when due. Tenant B users get 404 on tenant A logs. "
        "Done when: E16-S06-AC2 to AC5 pass in `" + BE_TESTS + "/integration/care/test_tc_residency.py`.",
        [2, 3, 4, 5], ["db", "E16-S03:be", "P4-S04-T04"])
    s.t("sec", "SEC", "sec", 3,
        "Review video residency, recording consent and log isolation",
        "Verifies CTL-42 (media, TURN and logs in India; no foreign service), CTL-74 (no recording without the "
        "tenant switch and the patient's Agree), CTL-43 (retention and erasure of logs) and CTL-16 (tenant B 404). "
        "Done when: E16-S06-AC1 to AC5 are confirmed with the ICE evidence attached.",
        [1, 2, 3, 4, 5], ["ops", "be"])
    s.t("doc", "DOC", "ops", 1,
        "Add the video residency check and recording switch to the runbook",
        "Update `docs/operations/runbook.md` with the ICE candidate check (staging, and production after each "
        "LiveKit change), the egress default and how recording is turned on for a tenant. "
        "Done when: the runbook covers E16-S06-AC1 and AC4.",
        [1, 4], ["ops"])
    s.qa(6, "Automate every E16-S06 criterion",
         "Staging and production script for AC1 (ICE candidates all in the Mumbai list, log attached to the QA "
         "record); `" + BE_TESTS + "/integration/care/test_tc_residency.py` for AC2 (no egress, log rows), AC3 "
         "(retention and erasure), AC4 (recording only after Agree, S3 key prefix and audit) and AC5 (room names "
         "and " + ISO + "). "
         "Done when: all five criteria pass in CI or the deploy pipeline.",
         ["sec"])
    return s


def s07() -> Story:
    s = Story("E16-S07")
    s.t("be", "BE", "be", 8,
        "Handle rejoin, the doctor-not-joined timer, patient no-show and refunds",
        "Rejoin: the join-token call accepts the same link and a fresh OTP up to `teleconsult.rejoin_minutes` "
        "(default 10) after the slot end. A `scheduled_jobs` timer `teleconsult.doctor_join_grace_minutes` (default "
        "15) after the slot start fires when the doctor has not joined: the patient is offered Reschedule or Refund through `POST "
        "/api/patient/v1/visits/current/reschedule` and `.../refund` (LLD 7.4), the refund goes to the original "
        "method through E19-S07-T01, and the doctor's desk is alerted. `POST "
        "/api/v1/teleconsults/{teleconsult_id}/no-show` (LLD) lets the doctor mark a patient who has not joined "
        "`teleconsult.patient_join_grace_minutes` (default 10) after the start: the appointment becomes `no_show` with "
        "audit and the tenant's no-show refund rule (`teleconsult.no_show_refund_percent`) applies. Each refund or no-show writes audit; tenant B appointments return 404. "
        "Done when: E16-S07-AC1, AC2, AC3 and AC5 pass in `" + BE_TESTS + "/integration/care/test_tc_failures.py`.",
        [1, 2, 3, 5], ["E16-S03:be", "E16-S08:be", "E19-S07-T01"])
    s.t("be-outage", "BE", "be", 4,
        "Tell upcoming video patients when LiveKit is down and flag their appointments",
        "Job `teleconsult.health_watch` reads the LiveKit health check; after 60 s of failure it pages on-call "
        "(alert as code, P5-S04-T02), sends Video service unavailable, the clinic will call you to patients with a "
        "video consult in the next 30 minutes, and sets `staff_attention_reason` on those appointments. "
        "Done when: E16-S07-AC4 passes in `test_tc_failures.py` with a fake health endpoint and clock.",
        [4], ["be", "P5-S04-T02"])
    s.t("fe", "FE", "fe", 2,
        "Add rejoin, reschedule, refund and no-show calls to the data layers",
        "Patient hooks in `apps/patient/features/visit/` and the staff no-show call in "
        "`apps/web/features/teleconsults/`, each with `Idempotency-Key` and never optimistic for refunds. "
        "Done when: Vitest covers refund and no-show calls for E16-S07-AC2 and AC3.",
        [2, 3], ["be"])
    s.t("ui", "FE", "ui", 6,
        "Build the rejoin, reschedule and refund screens and the Mark no-show action",
        "Patient screens in `apps/patient/app/[lang]/visit/[id]/page.tsx` (RENAMES adds `[lang]`) for rejoin, the "
        "doctor-not-joined choice and refund status, with patient labels in English, Hindi and the tenant's enabled "
        "regional languages; Mark no-show in the doctor's consult room with " + STAFF_LANG + "; per the "
        "slotsense-design skill. "
        "Done when: the CI part of E16-S07-AC5 passes its Playwright and axe checks.",
        [1, 2, 3, 5], ["fe"])
    s.t("sec", "SEC", "sec", 2,
        "Review refunds and no-shows on teleconsults",
        "Verifies CTL-35 (refund only to the original method through E19), CTL-74 (rejoin window), CTL-15 (tenant B "
        "404) and CTL-57 (refund and no-show audit). "
        "Done when: E16-S07-AC2, AC3 and AC5 are confirmed.",
        [2, 3, 5], ["be"])
    s.t("doc", "DOC", "ops", 1,
        "Document the teleconsult failure endpoints and the outage runbook",
        "Add the reschedule, refund and no-show endpoints to `docs/api/patient-api.md` and `docs/api/staff-api.md`, "
        "and the video outage steps to `docs/operations/runbook.md`. "
        "Done when: the docs cover E16-S07-AC2 to AC4.",
        [2, 3, 4], ["be-outage"])
    s.qa(8, "Automate every E16-S07 criterion",
         "`" + BE_TESTS + "/integration/care/test_tc_failures.py` with fake LiveKit, gateway and clock (AC1 rejoin "
         "window, AC2 timer, choice and refund, AC3 no-show and rule, AC4 outage message and flags) and `" + PAT_E2E +
         "/visit-failures.spec.ts` plus `" + WEB_E2E + "/tc-no-show.spec.ts` with " + ISO + " and a " + A11Y + " (AC5). "
         "Done when: all five criteria pass in CI and the manual screen-reader pass is recorded.",
         ["ui", "be-outage", "sec"])
    return s


def s08() -> Story:
    s = Story("E16-S08")
    s.t("db", "DB", "db", 2,
        "Store the video follow-up window per doctor with the TPG bound",
        "Add `doctors.video_follow_up_window_days` (1-180) as data LLD 3.4 now specifies; the video fee is a "
        "`fee_schedules` row with `visit_type` teleconsult and the doctor, and video sessions use "
        "`doctor_schedules.consult_mode` (both already in the LLD). Grace times and the refund rule live in "
        "`clinic_settings.settings_doc`. "
        "Done when: E16-S08-AC1 has its storage and `test_migrations.py` passes.",
        [1], ["P2-S04-T05"])
    s.t("be", "BE", "be", 6,
        "Configure video doctors, fees and the follow-up window with plan gating and audit",
        "Serve `PATCH /api/v1/doctors/{doctor_id}/teleconsult` (LLD api-org): enable video in "
        "`doctors.consult_modes`, set the fee in paise through the fee master (E01-S05-T02) and the window; above 180 "
        "days returns 422 `VALIDATION_ERROR` naming the field (TPG follow-up within 6 months); video slots then appear "
        "for that doctor. Grace times and the refund rule (`teleconsult.doctor_join_grace_minutes`, "
        "`teleconsult.patient_join_grace_minutes`, `teleconsult.rejoin_minutes`, `teleconsult.no_show_refund_percent`) "
        "through `PATCH /api/v1/tenant/settings` (LLD). Without F16 the "
        "API returns 403 `FEATURE_NOT_IN_PLAN`; audit `teleconsult.settings_update` with before and after; a tenant B "
        "doctor returns 404. "
        "Done when: E16-S08-AC1 to AC3 pass in `" + BE_TESTS + "/integration/care/test_tc_settings.py`.",
        [1, 2, 3], ["db", "P2-S06-T03", "P2-S07-T02", "E01-S05-T02"])
    s.t("fe", "FE", "fe", 2,
        "Add teleconsult settings calls with ETag handling",
        "Hooks in `apps/web/features/settings/use-teleconsult-settings.ts` with If-Match and field errors. "
        "Done when: Vitest covers the 422 mapping of E16-S08-AC1.",
        [1], ["be"])
    s.t("ui", "FE", "ui", 4,
        "Build the Teleconsult section on the doctor settings page",
        "Teleconsult section in `/settings/doctors/[id]` (frontend LLD 12.7 lists the route): video on or off, fee, "
        "window, plus tenant grace times and refund rule, hidden on the Clinic plan, " + STAFF_LANG + ", per the "
        "slotsense-design skill. "
        "Done when: the CI part of the page check in E16-S08-AC3 passes and AC2 hides the section.",
        [1, 2, 3], ["fe"])
    s.t("sec", "SEC", "sec", 1,
        "Review teleconsult settings for entitlement, bounds and scope",
        "Verifies CTL-03, CTL-21 (180-day bound), CTL-15 (tenant B doctor 404) and CTL-57. "
        "Done when: E16-S08-AC2 and AC3 are confirmed.",
        [2, 3], ["be"])
    s.t("doc", "DOC", "be", 1,
        "Document the teleconsult settings endpoint",
        "Update `docs/api/staff-api.md` with fields, bounds and the TPG reason for the 180-day limit. "
        "Done when: the guide covers E16-S08-AC1.",
        [1], ["be"])
    s.qa(4, "Automate every E16-S08 criterion",
         "`" + BE_TESTS + "/integration/care/test_tc_settings.py` (AC1 video slots and the 422 above 180 days, AC2 "
         "403 `FEATURE_NOT_IN_PLAN` on the Clinic plan, AC3 audit and " + ISO + ") and `" + WEB_E2E +
         "/tc-settings.spec.ts` with a " + A11Y + " (AC3). "
         "Done when: all three criteria pass in CI and the manual screen-reader pass is recorded.",
         ["ui", "sec"])
    return s


def s09() -> Story:
    s = Story("E16-S09")
    s.t("db", "DB", "db", 1,
        "Register the `meter.video_minute` meter",
        "Insert `meter.video_minute` (code from the data LLD meter catalogue, Proposed there; RENAMES) into "
        "`platform.features` in a platform-branch revision with a downgrade; `teleconsults.metered_at` (data LLD "
        "3.10) marks a metered consult and `usage_events` stays append-only (E05-S07-T01). "
        "Done when: E16-S09-AC1 and AC4 have their meter and ledger rules in place.",
        [1, 4], ["E05-S07-T01"])
    s.t("int", "INT", "int", 4,
        "Turn LiveKit room events into a deduplicated participant timeline",
        "Verify LiveKit webhooks on the raw body at the gateway (P4-S04-T01), deduplicate by event ID in "
        "`webhook_inbox` and `teleconsult_events.provider_event_id`, and rebuild each room's both-connected "
        "intervals from the full participant timeline in `teleconsult_events`, so duplicate or out-of-order events "
        "give the same result. "
        "Done when: E16-S09-AC2 passes with shuffled and repeated fixture events.",
        [2], ["E16-S06:be", "P4-S04-T01"])
    s.t("be", "BE", "be", 6,
        "Meter started minutes while both parties are connected, once per room",
        "On `teleconsult.ended` compute billable minutes as started minutes while both parties were connected "
        "(10:02:10 to 10:14:40 gives 13), write one `meter.video_minute` usage event through `Metering.record_usage` "
        "(E05-S07-T02) with tenant, facility and room ID as the idempotency key, and set `metered_at`; a room where "
        "only one party joined records zero billable minutes and logs the attempt. A reconciliation job 10 minutes "
        "after the slot end computes minutes from the server-side participant log when no room events arrived and "
        "flags the room for review. "
        "Done when: E16-S09-AC1, AC3, AC4 and AC5 pass in `" + BE_TESTS + "/integration/platform/test_video_metering.py`.",
        [1, 3, 4, 5], ["db", "int", "E05-S07-T02"])
    s.t("sec", "SEC", "sec", 1,
        "Review video metering for ledger integrity and webhook trust",
        "Verifies CTL-28 (LiveKit webhook signature on the raw body), CTL-24 (one event per room), CTL-16 (tenant B "
        "sees none of tenant A's events) and the T5 append-only rule. "
        "Done when: E16-S09-AC2 and AC4 are confirmed.",
        [2, 4], ["be"])
    s.qa(4, "Automate every E16-S09 criterion",
         "`" + BE_TESTS + "/integration/platform/test_video_metering.py`: AC1 13 minutes, AC2 duplicate and "
         "out-of-order events, AC3 one party gives zero, AC4 UPDATE and DELETE refused and " + ISO + ", AC5 "
         "reconciliation from the participant log with a review flag. "
         "Done when: all five criteria pass in CI.",
         ["sec"])
    return s


STORIES = [s06, s07, s08, s09]
