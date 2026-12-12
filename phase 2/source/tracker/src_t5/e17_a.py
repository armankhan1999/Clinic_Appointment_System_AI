"""E17 Follow-up and discharge journeys: stories S01-S05 (release R2).

Task order and keys are frozen (ids are published); new tasks go at the end of a story.
"""

from common import A11Y, BE_TESTS, ISO, RLS, STAFF_LANG, WEB_E2E, Story


def s01() -> Story:
    s = Story("E17-S01")
    s.t("db", "DB", "db", 6,
        "Create the journey tables in revision 0024 with nurse task kinds",
        "Add `journey_templates`, `journeys`, `journey_steps` and `journey_flags` as data LLD 3.10 specifies with "
        + RLS + ". `journey_flags` carries `kind` (warning_sign, unreachable, consent_needed, "
        "incomplete_discharge_data, patient_question), `source` (rule, ai, system), `model_version`, and a nullable "
        "`journey_id` only for `consent_needed` (`ck_journey_flags_kind`, `ck_journey_flags_links`, "
        "`ck_journey_flags_source`), so every nurse task of E17 lives in one queue. "
        "Done when: E17-S01-AC1 and AC6 have their storage and `test_migrations.py` proves upgrade and downgrade.",
        [1, 6], ["P2-S04-T05"])
    s.t("be", "BE", "be", 8,
        "Version journey templates and approve them per language with the Journey approver role",
        "In `care/app/journeys.py`: `GET` and `POST /api/v1/journey-templates` (LLD) draft templates with steps on "
        "chosen days; `POST /api/v1/journey-templates/{template_id}/approve` (LLD, re-authentication, P3-S09-T01) lets "
        "only a doctor with the tenant role Journey approver (P3-S05-T02) approve, making version 1 Approved; "
        "editing it creates version 2 Draft while version 1 keeps running until version 2 is approved (swap in one "
        "transaction under `ux_journey_templates_approved`). Each step's text per language is an approved "
        "`translation_strings` row (served as E10-S05-T02 serves fixed texts); a step without an approved text in "
        "the patient's language is sent in English with a logged `journey_language_fallback`, never "
        "machine-translated. Audit `journey.approve` records approver, version and languages; tenant B templates "
        "return 404. "
        "Done when: E17-S01-AC1, AC3, AC4 and AC6 pass in `" + BE_TESTS + "/integration/care/test_journey_templates.py`.",
        [1, 3, 4, 6], ["db", "P3-S05-T02", "P3-S09-T01", "E10-S05-T02"])
    s.t("ai", "AI", "ai", 6,
        "Draft step translations with AI that stay unusable until a reviewer approves them",
        "Reuse the fixed-text translation drafting of E10-S05-T03 for journey step texts (LLD 9.3 table: "
        "`ai-batch`, flash-lite, 15 s): drafts are `translation_strings` rows with status `machine_draft`, labelled "
        "AI draft; only a staff user with the translation-reviewer role can approve them through "
        "`POST /api/v1/tenant/texts/{text_id}/approve` (LLD), and no patient ever receives an unapproved string. A "
        "timeout shows Translation unavailable and lets the reviewer type the text. Template text holds no patient "
        "data. "
        "Done when: E17-S01-AC2 and AC6 pass in `test_journey_templates.py` with a fake model.",
        [2, 6], ["be", "E10-S05-T03", "P6-S05-T02"])
    s.t("fe", "FE", "fe", 3,
        "Add template, approval and translation calls to the data layer",
        "Hooks in `apps/web/features/journeys/use-templates.ts`: drafts, versions, approval with re-authentication "
        "resume (P3-S09-T05), translation request with timeout handling. "
        "Done when: Vitest covers the version swap and the timeout of E17-S01-AC1 and AC6.",
        [1, 6], ["be", "ai", "P3-S09-T05"])
    s.t("ui", "FE", "ui", 8,
        "Build the journey template editor with language versions and AI draft labels",
        "Template editor on `/journeys` (frontend LLD 12.5): steps and days, language tabs with AI draft labels, "
        "approve and version history, " + STAFF_LANG + ", per the slotsense-design skill. "
        "Done when: the CI part of E17-S01-AC5 passes and AC2 labels are visible.",
        [2, 5], ["fe"])
    s.t("sec", "SEC", "sec", 2,
        "Review template approval and AI translation controls",
        "Verifies CTL-49 (only approved strings reach patients), CTL-10 (re-authentication on approval), CTL-51 "
        "(translation prompt versioned and evaluated), CTL-15 and CTL-16 (tenant B 404). "
        "Done when: E17-S01-AC2, AC4 and AC6 are confirmed.",
        [2, 4, 6], ["ai"])
    s.t("doc", "DOC", "be", 1,
        "Document journey template endpoints and approval",
        "Update `docs/api/staff-api.md`. "
        "Done when: the guide covers E17-S01-AC1 and AC2.",
        [1, 2], ["be"])
    s.qa(8, "Automate every E17-S01 criterion",
         "`" + BE_TESTS + "/integration/care/test_journey_templates.py` (AC1 versions, AC2 AI draft blocked until "
         "approved, AC3 English fallback and log, AC4 audit, AC6 timeout and " + ISO + ") and `" + WEB_E2E +
         "/journey-templates.spec.ts` with a " + A11Y + " (AC5). "
         "Done when: all six criteria pass in CI and the manual screen-reader pass is recorded.",
         ["ui", "sec"])
    return s


def s02() -> Story:
    s = Story("E17-S02")
    s.t("int", "INT", "int", 8,
        "Map HIS discharge events to enrolment requests and park bad ones",
        "Map a FHIR Encounter that becomes finished (generic adapter of E04-S03-T03 on the connector framework of "
        "E04-S01-T04) and an HL7 v2 ADT^A03 to a discharge event with the pathway code; a malformed message or one "
        "matching no single patient (UHID plus two identifiers) is parked for a nurse as a dead letter "
        "(E04-S09-T02) with reason `patient_unmatched` or `malformed`, and nothing is sent. HL7 v2 transport through "
        "Open Integration Engine ships with E04-S06 in R3, so in R2 the ADT^A03 mapper is built and tested with "
        "fixture messages. "
        "Done when: E17-S02-AC1 and AC5 pass with FHIR and HL7 fixtures.",
        [1, 5], ["E04-S01-T04", "E04-S03-T03", "E04-S09-T02"])
    s.t("be", "BE", "be", 8,
        "Enrol only with consent, record manual consent first, and stop on STOP",
        "In `care/app/journeys.py`: a discharge event enrols the patient in the pathway's approved template only "
        "when the follow-up messaging consent exists in the E02 ledger (consent service of E02-S02-T03); otherwise a "
        "`journey_flags` row of kind `consent_needed` is created and nothing is sent. Manual enrolment "
        "`POST /api/v1/journeys` (LLD) writes the consent record (purpose, notice version, language, channel, time) "
        "first and then starts the journey. A STOP reply withdraws the consent through E02-S03-T02 and the "
        "`consent.withdrawn` handler sets the journey `opted_out`, so no further step is sent and nurses see Opted "
        "out. Every enrolment writes audit `journey.enrol` with actor or source; tenant B enrolments return 404. "
        "Done when: E17-S02-AC1 to AC5 pass in `" + BE_TESTS + "/integration/care/test_journey_enrol.py`.",
        [1, 2, 3, 4, 5], ["int", "E17-S01:be", "E02-S02-T03", "E02-S03-T02"])
    s.t("fe", "FE", "fe", 2,
        "Add enrolment and consent calls to the data layer",
        "Hooks in `apps/web/features/journeys/use-enrol.ts` with `Idempotency-Key` and the consent payload. "
        "Done when: Vitest covers the consent-first call of E17-S02-AC2.",
        [2], ["be"])
    s.t("ui", "FE", "ui", 6,
        "Build the manual enrolment form with consent capture",
        "Enrolment form on `/journeys`: patient lookup, approved template, consent with the notice version read "
        "out, language and channel, " + STAFF_LANG + ", per the slotsense-design skill. "
        "Done when: the CI part of E17-S02-AC6 passes its Playwright and axe checks.",
        [2, 6], ["fe"])
    s.t("sec", "SEC", "sec", 2,
        "Review enrolment for consent, HIS input handling and scope",
        "Verifies CTL-44 (consent before any message; STOP honoured), CTL-33 (discharge message validation), CTL-16 "
        "(tenant B 404) and CTL-57 (`journey.enrol`). "
        "Done when: E17-S02-AC1, AC3 and AC5 are confirmed.",
        [1, 3, 5], ["be"])
    s.t("doc", "DOC", "be", 1,
        "Document manual enrolment and parked discharge events",
        "Update `docs/api/staff-api.md` and add parked discharge handling to `docs/operations/runbook.md`. "
        "Done when: the docs cover E17-S02-AC2 and AC5.",
        [2, 5], ["be"])
    s.qa(8, "Automate every E17-S02 criterion",
         "`" + BE_TESTS + "/integration/care/test_journey_enrol.py` (AC1 consent check and Consent needed task, AC2 "
         "consent written first, AC3 STOP, AC4 " + ISO + ", AC5 parked event and audit) and `" + WEB_E2E +
         "/journey-enrol.spec.ts` with a " + A11Y + " (AC6). "
         "Done when: all six criteria pass in CI and the manual screen-reader pass is recorded.",
         ["ui", "sec"])
    return s


def s03() -> Story:
    s = Story("E17-S03")
    s.t("int", "INT", "int", 6,
        "Read discharge summary fields from the HIS",
        "Connector method returning follow-up date, medicine list and urgent-care instructions from the HIS "
        "discharge summary (FHIR Composition per the NRCeS DischargeSummaryRecord profile on the adapter of "
        "E04-S03-T03, or the vendor adapter's equivalent), with field-level presence so missing items are named; "
        "vendor coverage is Not verified. "
        "Done when: E17-S03-AC1 and AC2 inputs come from fixtures for a full and a partial summary.",
        [1, 2], ["E04-S03-T03", "E17-S02:int"])
    s.t("be", "BE", "be", 8,
        "Send day-0 instructions from approved text and HIS fields only",
        "The day-0 step in `journeys.dispatch` (LLD 8.5) fills the approved template in the patient's language "
        "with the HIS fields plus the hospital's emergency number and 108 and 112, and sends it on WhatsApp through "
        "`Outbound.send` with purpose `journey` (P4-S07-T01); no LLM generates or rewrites clinical content. A "
        "summary without follow-up date or medicine list sends nothing and raises a `journey_flags` task of kind "
        "`incomplete_discharge_data` naming the missing fields. A Meta timeout or 5xx retries 3 times with backoff, "
        "then SMS when enabled, otherwise an `unreachable` nurse task. The message log records template version, "
        "language and provider message ID under the tenant, with no clinical text in logs. "
        "Done when: E17-S03-AC1 to AC5 pass in `" + BE_TESTS + "/integration/care/test_journey_instructions.py`.",
        [1, 2, 3, 4, 5], ["int", "E17-S02:be", "P4-S07-T01"])
    s.t("sec", "SEC", "sec", 2,
        "Review instruction messages for content source and logging",
        "Verifies CTL-37 (approved text and HIS fields only), CTL-47 (no model call on this path), CTL-58 (no "
        "clinical text in logs) and CTL-16 (tenant A message log only). "
        "Done when: E17-S03-AC3 and AC5 are confirmed.",
        [3, 5], ["be"])
    s.qa(6, "Automate every E17-S03 criterion",
         "`" + BE_TESTS + "/integration/care/test_journey_instructions.py` with fake HIS, Meta and SMS: AC1 filled "
         "template with 108 and 112, AC2 missing fields task, AC3 no model client is called (spy at the provider "
         "boundary), AC4 retries, SMS and Unreachable task, AC5 log fields with no clinical text. "
         "Done when: all five criteria pass in CI.",
         ["sec"])
    return s


def s04() -> Story:
    s = Story("E17-S04")
    s.t("be", "BE", "be", 8,
        "Offer real follow-up slots with one-tap booking, suppression, recovery and the HIS pending path",
        "`follow_up_offer` steps at the template's nudge days (for example T-7 and T-1): up to 3 free slots on or "
        "after the due date from the slot engine; a Book tap is honoured only from the patient's verified number in "
        "that tenant, shows the summary and books after Confirm through the booking service with audit "
        "`appointment.book` source `journey`. A nudge is suppressed when a booking with that doctor on or after the "
        "due date exists. No slot within 14 days of the due date tells the patient the clinic will call and opens a "
        "contact-centre ticket (`handoff_tickets` routed by E12-S01-T02). The day after a missed follow-up one "
        "recovery message with Reschedule goes out and the miss is counted for the tenant's follow-up report. Where "
        "the HIS masters slots, the saga of E04-S04-T02 runs: with no answer within 8 s on each of 2 attempts the "
        "follow-up is stored as `pending_his` (never confirmed), the patient is told the hospital will confirm and "
        "given its phone number, and a front-desk work item is created. "
        "Done when: E17-S04-AC1 to AC5 pass in `" + BE_TESTS + "/integration/care/test_journey_followup.py`.",
        [1, 2, 3, 4, 5], ["E17-S02:be", "E04-S04-T02", "E12-S01-T02"])
    s.t("int", "INT", "int", 3,
        "Send follow-up slot lists and recovery messages per language",
        "Interactive list and button messages for the slot offers and the recovery message, from the tenant's "
        "approved templates per locale (E03-S04-T03), with purpose `journey` and the P4-S05 retry policy. "
        "Done when: E17-S04-AC1 and AC4 payloads match recorded Meta fixtures.",
        [1, 4], ["be", "E03-S04-T03"])
    s.t("sec", "SEC", "sec", 2,
        "Review one-tap booking for identity binding and the Confirm gate",
        "Verifies CTL-12 and CTL-30 (Book honoured only from the verified number in the tenant), CTL-49 (booking "
        "only after Confirm) and CTL-57 (`appointment.book` source `journey`). "
        "Done when: E17-S04-AC1 and AC5 are confirmed.",
        [1, 5], ["be"])
    s.qa(6, "Automate every E17-S04 criterion",
         "`" + BE_TESTS + "/integration/care/test_journey_followup.py` with fake HIS, Meta and clock: AC1 3 slots on "
         "13 Jan and a foreign-number tap refused, AC2 suppression, AC3 14-day gap and ticket, AC4 one recovery "
         "message and the report count, AC5 two 8 s HIS timeouts give `pending_his`, the phone number and a "
         "front-desk work item, with audit. "
         "Done when: all five criteria pass in CI.",
         ["int", "sec"])
    return s


def s05() -> Story:
    s = Story("E17-S05")
    s.t("db", "DB", "db", 1,
        "Store the patient's medicine reminder times on the journey",
        "Add `journeys.med_reminder_times time[]` as data LLD 3.10 now specifies (local times; NULL uses the tenant's "
        "morning and night times). The story lists no DB layer; AC1 lets the patient change the times. "
        "Done when: E17-S05-AC1 has its storage and `test_migrations.py` passes.",
        [1], ["E17-S01:db"])
    s.t("be", "BE", "be", 8,
        "Schedule medicine reminders exactly as issued and replace them on correction",
        "On opt-in, create `medicine_reminder` steps from the issued prescription (E15) at the tenant's morning and "
        "night times or the patient's chosen times for the prescribed duration, then stop; each reminder repeats "
        "dose and timing exactly as issued through the E15-S04 schedule renderer and never suggests a change. When "
        "the prescription is corrected (cancelled and re-issued, E15-S02-AC4), the old prescription's steps are "
        "cancelled and the patient is asked to opt in for the replacement. A reminder Meta cannot deliver after 3 "
        "retries is skipped, never sent late; 3 consecutive failures raise an `unreachable` nurse task. Opt-in and "
        "opt-out write audit `journey.med_reminder_optin`; all rows stay in the patient's tenant. "
        "Done when: E17-S05-AC1, AC2, AC4 and AC5 pass in `" + BE_TESTS + "/integration/care/test_med_reminders.py`.",
        [1, 2, 4, 5], ["db", "E17-S02:be", "E15-S04:be-render", "E15-S02:be"])
    s.t("be-reply", "BE", "be", 3,
        "Answer patient questions on reminders with the approved nurse text only",
        "Inbound replies on a medicine-reminder conversation get the approved text A nurse will contact you and a "
        "`journey_flags` task of kind `patient_question`; the `care_followup` route (LLD 9.3) handles this "
        "deterministically and no model answers the question. "
        "Done when: E17-S05-AC3 passes in `test_med_reminders.py` with a spy proving no model call.",
        [3], ["be"])
    s.t("int", "INT", "int", 3,
        "Send reminder and opt-in templates with the retry policy",
        "Per-locale utility templates for the reminder and the opt-in request with buttons (E03-S04-T03), sent with "
        "purpose `journey`, 3 retries and backoff (P4-S05-T01), reporting the final outcome to the step. "
        "Done when: E17-S05-AC1 and AC5 payloads match fake Meta fixtures.",
        [1, 5], ["be", "E03-S04-T03", "P4-S05-T01"])
    s.t("sec", "SEC", "sec", 2,
        "Review medicine reminders for content fidelity and no AI advice",
        "Verifies CTL-37 (dose and timing exactly as issued), CTL-49 and CTL-47 (no model answers questions), CTL-16 "
        "(tenant rows only) and CTL-57 (opt-in audit). "
        "Done when: E17-S05-AC2, AC3 and AC5 are confirmed.",
        [2, 3, 5], ["be-reply"])
    s.qa(6, "Automate every E17-S05 criterion",
         "`" + BE_TESTS + "/integration/care/test_med_reminders.py` with fake Meta and clock: AC1 30-day schedule and "
         "changed times, AC2 text equals the issued dose and timing, AC3 approved reply and nurse task with no model "
         "call, AC4 a cancel-and-re-issue stops old reminders and asks for a new opt-in, AC5 skip, Unreachable after "
         "3 failures and audit. "
         "Done when: all five criteria pass in CI.",
         ["int", "sec"])
    return s


STORIES = [s01, s02, s03, s04, s05]
