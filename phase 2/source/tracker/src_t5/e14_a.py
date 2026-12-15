"""E14 No-show prevention and smart waitlist: stories S01-S05 (S01-S04 release R1, S05 release R2).

Task order and keys are frozen (ids are published); new tasks go at the end of a story.
"""

from common import A11Y, BE_TESTS, ISO, RLS, STAFF_LANG, STAFF_LANG_R1, WEB_E2E, Story


def s01() -> Story:
    s = Story("E14-S01")
    s.t("db", "DB", "db", 3,
        "Extend `reminders` for per-tenant offsets, channels and patient actions in revision 0023",
        "Apply the data LLD 3.11 changes to `reminders` (`channel`, `notification_id`, `patient_action`, "
        "`action_at`, tenant index) with " + RLS + ", keeping the Phase 1 claim key `uq_reminders_appointment_id_type` "
        "and the LLD `type` pattern `^[0-9]{1,3}h$` plus `call`: offsets are whole hours from 1 to 168 (PO decision "
        "in the story notes), so no minute form is needed. "
        "Done when: E14-S01-AC3, AC5 and AC6 have their storage and `test_migrations.py` proves upgrade and downgrade.",
        [3, 5, 6], ["P2-S04-T05"])
    s.t("be", "BE", "be", 8,
        "Claim due reminders per tenant schedule in the tenant's time zone",
        "Move `apps/backend/src/clinic/services/reminders.py` into `engagement/app/reminders.py` and drive it from "
        "the `reminders.enqueue_due` job (LLD 8.5, every minute, per tenant, in that tenant's transaction context; "
        "P4-S03-T03 moves the Phase 1 job to the scheduler). Offsets come from `reminders.offsets` (up to 4, each a "
        "whole number of hours from 1 to 168; Phase 1 default 24 h and 2 h) and are computed in the tenant's time "
        "zone (P2-S09-T03). Each (appointment, offset) is claimed with INSERT ... ON CONFLICT (appointment_id, type) "
        "DO NOTHING, so a restart or two workers never send twice; an offset already passed at booking is recorded "
        "`skipped`, as Phase 1 does for short lead times. Each claim calls `Outbound.send` with purpose `reminder`, "
        "addressed to the account holder for a family member, naming the patient (E06-S05-T02), in the patient's "
        "preferred language. "
        "Done when: E14-S01-AC1, AC2, AC3 and AC5 pass in `" + BE_TESTS + "/integration/engagement/test_reminders.py`.",
        [1, 2, 3, 5], ["db", "P2-S09-T03", "P4-S03-T03", "P4-S07-T01", "E06-S05-T02"])
    s.t("be-fail", "BE", "be", 4,
        "Fall back to SMS or flag `reminder_failed`, and log every reminder outcome",
        "On a final WhatsApp failure, send the DLT-registered SMS version when the tenant enabled SMS (P4-S07 "
        "fallback chain); otherwise mark the reminder `failed` and set `appointments.staff_attention_reason` to "
        "`reminder_failed` with audit `appointment.flag_reminder_failed`. Every claim, send, skip and failure keeps "
        "tenant, appointment, offset, channel, status, attempts and provider message ID, emits `reminder.sent` with "
        "the outcome, and never logs message text or a phone number. "
        "Done when: E14-S01-AC4 and AC6 pass in `test_reminders.py`.",
        [4, 6], ["be"])
    s.t("int", "INT", "int", 4,
        "Send reminder templates on WhatsApp with bounded retries and the SMS fallback template",
        "Per-locale utility template `appointment_reminder` in the tenant's `message_templates`; WhatsApp sends use "
        "a 10 s timeout and 3 retries with jittered backoff (P4-S05-T01); the SMS port of E03-S06-T02 sends the "
        "tenant's DLT template. "
        "Done when: E14-S01-AC1 and AC4 pass against fake Meta and SMS servers.",
        [1, 4], ["be", "E03-S04-T03", "E03-S06-T02", "P4-S05-T01"])
    s.t("sec", "SEC", "sec", 2,
        "Review the reminder job for tenant context and log hygiene",
        "Verifies CTL-17 (the job runs only inside one tenant's context), CTL-16 (no tenant B appointment read), "
        "CTL-58 (no message text or phone number in logs) and CTL-44 (withdrawn consent skips, P4-S07). "
        "Done when: E14-S01-AC5 and AC6 are confirmed.",
        [5, 6], ["be-fail"])
    s.t("doc", "DOC", "ops", 1,
        "Add the per-tenant reminder job and `reminder_failed` flag to the runbook",
        "Update `docs/operations/runbook.md`: how `reminders.enqueue_due` claims per tenant, the whole-hour offsets, "
        "what `reminder_failed` means on the attention panel and how staff clear it. "
        "Done when: the runbook covers E14-S01-AC3 and AC4.",
        [3, 4], ["be-fail"])
    s.qa(8, "Automate every E14-S01 criterion",
         "`" + BE_TESTS + "/integration/engagement/test_reminders.py` with fake Meta and SMS servers and a fake clock: "
         "AC1 48 h and 2 h in the tenant zone to the account holder naming the patient, and an offset outside 1-168 "
         "hours refused; AC2 3-hour lead skips 48 h; AC3 two concurrent workers and a restart send once; AC4 retries, "
         "SMS when enabled, `reminder_failed` otherwise; AC5 " + ISO + "; AC6 log row fields, audit and no text or "
         "phone in captured logs. "
         "Done when: all six criteria pass in CI.",
         ["int", "sec"])
    return s


def s02() -> Story:
    s = Story("E14-S02")
    s.t("int", "INT", "int", 3,
        "Put Confirm, Reschedule and Cancel buttons on every reminder template",
        "Add quick-reply buttons to every reminder template, including the last one before the visit (Phase 1's "
        "2 h reminder had none), with an opaque payload that names the reminder, not a raw appointment ID the "
        "patient could edit (Phase 1 callbacks `rconf`, `rresc`, `rcanc`). "
        "Done when: E14-S02-AC1 payloads match recorded Meta fixtures for each locale.",
        [1], ["E14-S01:int"])
    s.t("be", "BE", "be", 6,
        "Handle Confirm and Cancel taps with identity binding, cut-off and stale-button rules",
        "Button handler in `engagement/app/reminder_actions.py`: resolve the payload to the appointment and refuse it "
        "unless the appointment belongs to the sender's verified channel identity in that tenant (P2-S03-T02; "
        "security event `security.cross_tenant_denied` or `tenant_override_attempt`, nothing changes); an "
        "appointment already changed or cancelled answers This appointment has changed; Confirm sets "
        "`patient_confirmed_at` with audit `appointment.patient_confirm` (actor `patient_button`, request ID); Cancel "
        "inside the tenant cut-off (default 120 minutes) is refused politely with the hospital's phone number "
        "(`WITHIN_CUTOFF`). "
        "Done when: E14-S02-AC3 to AC6 pass in `" + BE_TESTS + "/integration/engagement/test_reminder_actions.py`.",
        [3, 4, 5, 6], ["int", "P2-S03-T02"])
    s.t("be-resched", "BE", "be", 6,
        "Offer up to 5 same-doctor slots and keep the original booked until the new slot is confirmed",
        "Reschedule reads up to 5 free slots for the same doctor from the slot engine, shows a From and To summary "
        "and moves the booking through `Booking.reschedule` only after Confirm; inside the cut-off it is refused like "
        "Cancel. The original appointment stays booked until the new slot is confirmed, so no half-moved booking can "
        "exist. Where the HIS masters slots, the new slot follows the hold-and-confirm saga of E04-S04-T02 (8 s per "
        "attempt, 2 attempts, then `pending_his`, a front-desk work item and the patient told the hospital will "
        "confirm the change); E04-S04 ships in R2, so this R1 task builds the reschedule on the local hold and AC7's "
        "HIS case runs in the R2 suite. "
        "Done when: E14-S02-AC2 and AC3 pass in `test_reminder_actions.py`, and AC7 passes there once E04-S04-T02 "
        "is in place (R2 suite).",
        [2, 3, 7], ["be"])
    s.t("sec", "SEC", "sec", 2,
        "Review reminder buttons for payload tampering and the Confirm gate",
        "Verifies CTL-12 and CTL-30 (payloads honoured only for the verified identity in the tenant), CTL-15 "
        "(another patient's or tenant's appointment refused), CTL-49 (rescheduling only after Confirm) and CTL-57 "
        "(audit and security event). "
        "Done when: E14-S02-AC5 and AC6 are confirmed by a tampered-payload test.",
        [5, 6], ["be-resched"])
    s.qa(6, "Automate every E14-S02 criterion",
         "`" + BE_TESTS + "/integration/engagement/test_reminder_actions.py` with fake channel and HIS adapters: AC1 "
         "buttons on every reminder, AC2 5 slots and Confirm, AC3 cut-off refusal with phone, AC4 stale button, AC5 "
         "`patient_confirmed_at` and audit, AC6 tampered payload refused with a security event, AC7 two 8 s HIS "
         "timeouts give `pending_his` and a work item while the original stays booked (R2 suite). "
         "Done when: AC1-AC6 pass in CI in R1 and AC7 passes in the R2 suite.",
         ["sec"])
    return s


def s03() -> Story:
    s = Story("E14-S03")
    s.t("db", "DB", "db", 3,
        "Create `waitlist_entries` in revision 0017",
        "Add `waitlist_entries` exactly as data LLD 3.6 specifies with " + RLS + "; profile M `created_by` holds the "
        "staff actor. Staff-added entries reference the caller's consent through `consent_records` (E02-S02-T01) "
        "with purpose `waitlist_offers` (not in the data LLD 3.15 purpose list; widen its CHECK here). "
        "Done when: E14-S03-AC1, AC3 and AC4 have their storage and `test_migrations.py` passes.",
        [1, 3, 4], ["P2-S04-T05", "E02-S02-T01"])
    s.t("be", "BE", "be", 8,
        "Join, list, leave and expire waitlist entries for patients and staff",
        "Add `Waitlist.join`, `leave` and `expire` in `scheduling/app/waitlist.py` behind `GET`, `POST` "
        "`/api/v1/waitlist` and `DELETE /api/v1/waitlist/{entry_id}` (LLD), and a deterministic WhatsApp button "
        "flow offered when no slot is free (doctor, date range, mornings or afternoons) in the patient's language "
        "(approved texts, E10-S05-T02). An entry expires at the end of its last date in the tenant time zone (a "
        "`scheduled_jobs` row fired by `timers.fire_due`, P4-S08-T02); the tenant limit `waitlist.max_active_entries` "
        "(default 3 per patient) refuses a fourth with a list of the active entries; a staff entry needs the caller's recorded "
        "consent or is refused. Lists are branch-scoped; tenant B IDs return 404. Audit `waitlist.join`, "
        "`waitlist.leave` and `waitlist.expire` with actor and entry ID. "
        "Done when: E14-S03-AC1 to AC5 pass in `" + BE_TESTS + "/integration/scheduling/test_waitlist.py`.",
        [1, 2, 3, 4, 5], ["db", "P2-S02-T04", "P3-S05-T02", "P4-S08-T02", "E10-S05-T02"])
    s.t("fe", "FE", "fe", 2,
        "Add waitlist calls to the staff data layer",
        "Client calls with `Idempotency-Key`, zod schemas and messages for the limit and consent refusals in "
        "`apps/web/features/waitlist/use-waitlist.ts`. "
        "Done when: Vitest covers the refusals of E14-S03-AC2 and AC3.",
        [2, 3], ["be"])
    s.t("ui", "FE", "ui", 6,
        "Build the `/waitlist` screen with the staff add form",
        "Add `apps/web/app/(staff)/waitlist/page.tsx` (frontend LLD 12.5): entry list for the user's branches, add "
        "form with patient lookup, doctor or department, date range, day parts and a required consent checkbox, "
        + STAFF_LANG_R1 + ", per the slotsense-design skill. "
        "Done when: the CI part of the staff-form check in E14-S03-AC5 passes and AC3 is enforced in the UI.",
        [3, 5], ["fe"])
    s.t("sec", "SEC", "sec", 2,
        "Review waitlist entries for scope, consent and audit",
        "Verifies CTL-15 and CTL-16 (branch scope, tenant B 404), CTL-44 (consent before offers) and CTL-57 "
        "(join, leave and expire audit). "
        "Done when: E14-S03-AC3 to AC5 are confirmed.",
        [3, 4, 5], ["be"])
    s.t("doc", "DOC", "be", 1,
        "Document the waitlist endpoints",
        "Update `docs/api/staff-api.md` for the waitlist list, add and remove endpoints and the limit. "
        "Done when: the guide covers E14-S03-AC2 and AC3.",
        [2, 3], ["be"])
    s.qa(6, "Automate every E14-S03 criterion",
         "`" + BE_TESTS + "/integration/scheduling/test_waitlist.py` (AC1 expiry at local midnight, AC2 limit, AC3 "
         "consent rule, AC4 " + ISO + ", AC5 audit) and `" + WEB_E2E + "/waitlist.spec.ts` with a " + A11Y +
         " plus the patient flow in Hindi through the fake WhatsApp adapter (AC5). "
         "Done when: all five criteria pass in CI and the manual screen-reader pass is recorded.",
         ["ui", "sec"])
    return s


def s04() -> Story:
    s = Story("E14-S04")
    s.t("db", "DB", "db", 8,
        "Create `slot_holds` with the waitlist guard and `waitlist_offers` in revision 0017",
        "Add `slot_holds` (with `ex_slot_holds_no_overlap` and the trigger pair `slot_holds_guard` and "
        "`appointments_slot_guard`, each taking the per-doctor advisory lock and raising SQLSTATE 23P01) and "
        "`waitlist_offers` (offer states including `accepted`, `confirmed` and `lapsed`; hold release reason "
        "`confirm_lapsed`) exactly as data LLD 3.6 specifies, with " + RLS + ". Map the trigger error to "
        "`SLOT_TAKEN` in `services/booking.py` `DOUBLE_BOOKING_CONSTRAINTS`. E04-S04-T01 (R2) checks the `his` kind "
        "on this table. "
        "Done when: E14-S04-AC2 storage exists and the two-session concurrency test the LLD asks for (book and "
        "offer the same slot) passes.",
        [2], ["E14-S03:db"])
    s.t("be", "BE", "be", 8,
        "Offer a freed slot to waitlisted patients in batches with expiring offers",
        "Handler for `slot.released` in `scheduling/app/waitlist_fill.py`: when the slot was freed at least "
        "`waitlist.min_notice_minutes` (default 180) before start, create a `slot_holds` row of kind `waitlist`, match "
        "active entries of the slot's own tenant and branch (doctor or department, date range, day part) and send "
        "offers to the first `waitlist.batch_size` (default 3) by join time with `waitlist.offer_expiry_minutes` "
        "(default 15) as `scheduled_jobs` timers fired by `timers.fire_due`; emit `waitlist.offer_made`. On expiry or "
        "decline offer the next batch, and stop once the slot starts within `waitlist.cutoff_minutes` (default 60). "
        "Done when: E14-S04-AC1 and AC3 pass in `" + BE_TESTS + "/integration/scheduling/test_waitlist_fill.py`.",
        [1, 3], ["db", "E14-S03:be", "P4-S01-T02", "P4-S08-T02"])
    s.t("be-accept", "BE", "be", 8,
        "Hold the slot on Accept, then book only on the two-identifier Confirm",
        "Accept runs in one transaction: take the doctor's lock on the waitlist hold, mark the offer `accepted` and "
        "keep the hold for `waitlist.confirm_hold_minutes` (default 10); every other Accept gets This slot was just "
        "taken and keeps its entry. The chat then shows the Confirm summary with the patient's full name and date "
        "of birth (two identifiers, E07-S01-T01), doctor, date and time. Confirm books through `Booking.book` with "
        "source `waitlist` (the booked-slot unique index decides at booking), marks the offer `confirmed`, closes the "
        "entry, writes audit `waitlist.accept` and `appointment.book` with source `waitlist`, and "
        "`appointment.booked` starts one reminder schedule (E14-S01). In a pay-to-confirm department (E19-S02, R2) "
        "Confirm books `pending_payment` for the payment window and a lapsed payment hold returns to the waitlist "
        "flow through `slot.released`; in R1 no department can enable it, so that branch runs in the R2 suite. "
        "Done when: E14-S04-AC2 and AC5 pass in `test_waitlist_fill.py`, and AC4 passes there in the R2 suite.",
        [2, 4, 5], ["be", "E14-S01:be", "E07-S01-T01"])
    s.t("int", "INT", "int", 4,
        "Send offers without the date of birth and skip recipients Meta cannot reach",
        "Utility template `waitlist_offer` per locale naming doctor, date, time and the patient's name, never the "
        "date of birth, with Accept and No thanks bound to the offer; the follow-up Confirm summary is an "
        "interactive message with Confirm and Not me. Sends carry purpose `waitlist_offer`. On a Meta timeout or 5xx "
        "retry 3 times (P4-S05-T01), then skip that recipient and offer the next eligible patient without changing "
        "the expiry of offers already delivered. "
        "Done when: E14-S04-AC1 and AC6 pass against a fake Meta server, and the Not me button of AC7 is in the "
        "Confirm summary payload.",
        [1, 6, 7], ["be", "E03-S04-T03", "P4-S05-T01"])
    s.t("sec", "SEC", "sec", 2,
        "Review waitlist fill for races, identity binding and data minimisation",
        "Verifies CTL-24 (one winner under parallel accepts and confirms), CTL-12 and CTL-30 (Accept and Confirm "
        "honoured only from the offered patient's verified identity; two identifiers before booking), CTL-42 (no "
        "date of birth in the offer), CTL-49 (Confirm books) and CTL-16 (only the slot's tenant and branch "
        "considered). "
        "Done when: E14-S04-AC1, AC2, AC5 and AC7 are confirmed.",
        [1, 2, 5, 7], ["be-accept", "be-notme"])
    s.qa(8, "Automate every E14-S04 criterion",
         "`" + BE_TESTS + "/integration/scheduling/test_waitlist_fill.py` with a fake clock and fake Meta: AC1 3 of 7 "
         "by join time with 15-minute expiry, branch filter and no date of birth in the payload; AC2 10 parallel "
         "accepts, each followed by Confirm, yield 1 booking; AC3 next batch and the 60-minute stop; AC4 "
         "pay-to-confirm hold and return (R2 suite, after E19-S02); AC5 Confirm summary, entry closed, audit and one "
         "reminder schedule; AC6 failed recipient skipped, expiry unchanged; AC7 Not me and a lapsed confirm window "
         "book nothing, move the slot on, and Not me opens a work item. "
         "Done when: all seven criteria pass in CI (AC4 in the R2 suite).",
         ["int", "sec", "be-notme", "db-appt", "db-guard"])
    s.t("be-notme", "BE", "be", 4,
        "Release the slot on Not me or a lapsed confirm window and open a desk work item",
        "New criterion E14-S04-AC7: Not me on the Confirm summary, or no Confirm within `waitlist.confirm_hold_minutes` "
        "counted from Accept (a `scheduled_jobs` timer fired by `timers.fire_due`), books nothing, marks the offer "
        "`lapsed`, releases the hold with reason `confirm_lapsed` and offers the slot to the next eligible patients "
        "(or nobody inside the cut-off). Not me also opens a `handoff_tickets` front-desk work item to check that "
        "waitlist entry's details. Add `waitlist.confirm_hold_minutes` (default 10, range 5-30) to the no-show "
        "settings model of E14-S09-T02. "
        "Done when: E14-S04-AC7 passes in `test_waitlist_fill.py` for both the Not me tap and the lapsed window.",
        [7], ["be-accept", "E14-S09:be", "P4-S08-T02"])
    s.t("db-appt", "DB", "db", 4,
        "Add the payment-hold and overbooking columns of `appointments` in revision 0017",
        "The `appointments` part of revision 0017 that the guard of revision 0018 needs (data LLD 3.6, 4.6 row 0017, 4.7 "
        "step 0): `hold_expires_at timestamptz` null, `is_overbook boolean NOT NULL DEFAULT false`, `overbook_approved_by` "
        "(composite key to `staff_users`, added NOT VALID, then validated) and `overbook_reason`; `ck_appointments_hold` "
        "(a `pending_payment` row has `hold_expires_at`) and `ck_appointments_overbook` (an overbooking has approver and "
        "reason) added NOT VALID, then validated; `ix_appointments_hold_expiry` built concurrently. Constant defaults or "
        "nullable only (rule M-7), so the previous release keeps working; the other new `appointments` columns of data LLD "
        "3.6 are not part of this task. Downgrade drops the new columns while no row uses them. "
        "Done when: E14-S04-AC2 and AC4 have their storage and the 0017 round trip passes in `test_migrations.py`.",
        [2, 4], ["db", "P2-S04-T02"])
    s.t("db-guard", "DB", "db", 8,
        "Write revision 0018: one double-booking guard over every slot-occupying status",
        "Tenant revision `0018` (expand, R1; data LLD 4.7 and 3.6), in order: (1) `ux_appointments_slot_active` on "
        "(`tenant_id`, `doctor_id`, `start_time`) where status is `pending_payment`, `pending_his`, `booked` or "
        "`booked_pay_at_counter` and not `is_overbook`, built CONCURRENTLY in an autocommit block; (2) "
        "`ex_appointments_no_overlap` with the same predicate, its lock measured on staging at 10 times tenant 1's rows "
        "and kept under 1 s (rule M-3), otherwise run in the maintenance window; (3) `ck_appointments_status_v2` with the "
        "nine statuses added NOT VALID, validated, the old check dropped and the new one renamed; (4) "
        "`ix_appointments_active_start` built concurrently, then `ix_appointments_booked_start_time` dropped concurrently; "
        "(5) `ux_appt_doctor_start_booked` and `ex_appt_no_overlap` dropped. The code prerequisite is met: "
        "`DOUBLE_BOOKING_CONSTRAINTS` (`services/booking.py:35-42`) lists the old and new names (P2-S04-T01, rule M-10), and "
        "the release before 0018 writes only Phase 1 statuses. Downgrade stops, printing counts, if a row has a status "
        "outside the Phase 1 list or `is_overbook` is true (rule M-12); otherwise it rebuilds the old guard first. "
        "Done when: the data LLD 4.7 tests pass in `" + BE_TESTS + "/integration/test_slot_guard.py` (concurrent "
        "`pending_payment` and `booked` inserts on one slot leave one row and the other gets SLOT_TAKEN, an overlap fails "
        "through the exclusion constraint, an approved overbooking succeeds, `cancelled`, `hold_expired` and "
        "`his_rejected` rows block nothing, the Phase 1 double-booking tests pass unchanged); this is the booked-slot index "
        "E14-S04-AC2 relies on and the widened index P2-S04-AC4 names.",
        [2, 4], ["db-appt", "P2-S04-T01", "P2-S04-T02"])
    return s


def s05() -> Story:
    s = Story("E14-S05")
    s.t("db", "DB", "db", 2,
        "Create `no_show_scores` with reason codes in revision 0017",
        "Add `no_show_scores` as data LLD 3.6 specifies (profile A, T1 plus T5), including `reason_codes text[]` "
        "holding codes only, never free text; `model_version` carries the rule version (for example `rules-v1`). "
        "The story lists no DB layer; scores need a table before scoring can run. "
        "Done when: E14-S05-AC5 has its storage and `test_migrations.py` passes.",
        [5], ["P2-S04-T05"])
    s.t("ai", "AI", "ai", 6,
        "Write the transparent rule scorer with reasons and tenant bands",
        "Versioned rules in `scheduling/domain/no_show_rules.py` (`rules-v1`): lead time, no-shows in the last 12 "
        "months and reminder confirmation give a 0-100 score; the band comes from `noshow.risk_bands` (default High "
        "at 60 or more); each contributing factor yields a reason code with English and Hindi text such as 2 missed "
        "visits in 12 months. Classical rules, no LLM. "
        "Done when: unit tests reproduce E14-S05-AC1 for the 21-day, 2-no-show, unconfirmed example.",
        [1])
    s.t("be", "BE", "be", 8,
        "Score bookings on booking and nightly, and keep the score away from patients and decisions",
        "Job `noshow.score` (LLD 8.5: on `appointment.booked` and nightly for the next 7 days) in "
        "`scheduling/app/no_show.py`, per tenant context, storing score, band, rule version and reason codes; a "
        "failure leaves the booking untouched and the column reads Not scored. Expose the score only on staff "
        "schedule reads and `GET /api/v1/outreach/high-risk` (LLD) behind F14.risk (403 `FEATURE_NOT_IN_PLAN` "
        "otherwise). Patient API and channel DTOs have no score field, and an import contract forbids the booking, "
        "ranking and fee modules from importing the score. Threshold changes are saved on the E14-S09 page, which "
        "writes audit `noshow.settings_update` (E14-S05-AC5 as reworded). "
        "Done when: E14-S05-AC2 to AC5 pass in `" + BE_TESTS + "/integration/scheduling/test_no_show_scores.py`.",
        [2, 3, 4, 5], ["db", "ai", "E14-S09:be", "P2-S07-T02", "P4-S03-T02"])
    s.t("fe", "FE", "fe", 2,
        "Add risk band and reasons to the schedule data layer",
        "Extend the schedule schemas in `apps/web/features/today` with band, reason codes and Not scored, hidden "
        "when `/auth/me` lacks F14.risk (P2-S07-T06). "
        "Done when: Vitest covers the hidden column of E14-S05-AC4.",
        [4], ["be", "P2-S07-T06"])
    s.t("ui", "FE", "ui", 4,
        "Show the risk band as text with reasons on the schedule",
        "Risk column on `/` and `/schedule`: band in words plus reasons, never colour alone and never a bare score "
        "(frontend LLD 12.5), Not scored state, " + STAFF_LANG + ", per the slotsense-design skill. "
        "Done when: the CI part of E14-S05-AC6 passes its Playwright and axe checks.",
        [6], ["fe"])
    s.t("sec", "SEC", "sec", 2,
        "Review risk scoring for purpose limitation and isolation",
        "Verifies CTL-42 (score used for appointment management only, never shown to patients), CTL-45 (no "
        "prohibited attributes in features), CTL-03 (F14.risk gate) and CTL-16 (tenant A rows only). "
        "Done when: E14-S05-AC2, AC3 and AC5 are confirmed.",
        [2, 3, 5], ["be"])
    s.t("doc", "DOC", "be", 1,
        "Document the high-risk list endpoint and the score fields",
        "Update `docs/api/staff-api.md` for `GET /api/v1/outreach/high-risk` and the schedule score fields. "
        "Done when: the guide covers E14-S05-AC1 and AC4.",
        [1, 4], ["be"])
    s.qa(8, "Automate every E14-S05 criterion",
         "`" + BE_TESTS + "/integration/scheduling/test_no_show_scores.py`: AC1 score, band and reasons; AC2 patient "
         "API and outbound messages contain no score (schema and payload scan); AC3 booking, slot ranking and fee "
         "identical with and without a score; AC4 403 `FEATURE_NOT_IN_PLAN` on the Clinic plan; AC5 " + ISO + ", "
         "stored rule version, `noshow.settings_update` on a threshold change and Not scored on failure; `" + WEB_E2E +
         "/risk-column.spec.ts` with a " + A11Y + " (AC6). "
         "Done when: all six criteria pass in CI and the manual screen-reader pass is recorded.",
         ["ui", "sec"])
    return s


STORIES = [s01, s02, s03, s04, s05]
