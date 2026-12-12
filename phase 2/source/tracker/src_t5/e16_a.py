"""E16 Video teleconsultation for follow-ups: stories S01-S05 (release R2).

Task order and keys are frozen (ids are published); new tasks go at the end of a story.
"""

from common import A11Y, BE_TESTS, ISO, PAT_E2E, RLS, STAFF_LANG, WEB_E2E, Story


def s01() -> Story:
    s = Story("E16-S01")
    s.t("be", "BE", "be", 8,
        "Decide video follow-up eligibility from the last in-person visit with the same doctor",
        "Policy in `care/domain/teleconsult_eligibility.py` and service in `care/app/teleconsults.py`: video is "
        "offered next to in-person slots only when the doctor offers video (`doctors.consult_modes`) and the last "
        "in-person consult with that same doctor is inside the doctor's follow-up window "
        "(`doctors.video_follow_up_window_days`, at most 180, E16-S08), taken from the HIS encounter history or "
        "SlotSense attendance (completed appointments); otherwise only in-person slots with a one-line reason. An "
        "unreadable HIS history is treated as a first consultation, so no video. Availability reads in the WhatsApp "
        "flow and `GET /api/patient/v1/availability` (LLD) carry the mode. Audit `teleconsult.eligibility` records "
        "the rule result and the source of the last-visit date; a tenant B patient ID returns 404. "
        "Done when: E16-S01-AC1 to AC5 pass in `" + BE_TESTS + "/integration/care/test_tc_eligibility.py`.",
        [1, 2, 3, 4, 5], ["E16-S08:be", "P2-S02-T04"])
    s.t("int", "INT", "int", 6,
        "Read encounter history from the tenant's HIS with a 10-second limit",
        "Connector method `last_in_person_encounter(patient, practitioner)` over FHIR Encounter search (class "
        "ambulatory) on the generic FHIR adapter of E04-S03-T03, or the vendor adapter's equivalent, using only the "
        "tenant's own connector, with a 10 s timeout that returns unknown rather than an error. "
        "Done when: E16-S01-AC1, AC3 and AC5 pass against a fake FHIR HIS.",
        [1, 3, 5], ["be", "E04-S03-T03"])
    s.t("sec", "SEC", "sec", 2,
        "Review eligibility for tenant scope and connector use",
        "Verifies CTL-15 and CTL-16 (tenant B patient 404, tenant A records only), CTL-32 (tenant A connector "
        "credentials only) and CTL-57 (`teleconsult.eligibility`). "
        "Done when: E16-S01-AC4 and AC5 are confirmed.",
        [4, 5], ["int"])
    s.t("doc", "DOC", "be", 1,
        "Document the video mode on availability responses",
        "Update `docs/api/patient-api.md` for the consult mode and eligibility reason on availability. "
        "Done when: the docs cover E16-S01-AC1 and AC2.",
        [1, 2], ["be"])
    s.qa(6, "Automate every E16-S01 criterion",
         "`" + BE_TESTS + "/integration/care/test_tc_eligibility.py` with a fake HIS and clock: AC1 4 months offers "
         "both, AC2 7 months or another doctor offers in-person with a reason, AC3 HIS timeout treated as a first "
         "consult, AC4 audit, AC5 " + ISO + ". "
         "Done when: all five criteria pass in CI.",
         ["int", "sec"])
    return s


def s02() -> Story:
    s = Story("E16-S02")
    s.t("be", "BE", "be", 8,
        "Book a video follow-up through pay-to-confirm and send the join link before the slot",
        "Booking a video slot (`POST /api/v1/teleconsults`, LLD, and the patient flow) creates a `pending_payment` "
        "appointment with `consult_mode` video for the tenant payment window (default 15 minutes) and a "
        "`teleconsults` row (E16-S02-T06) in `scheduled`; the E19 payment link for the video fee from "
        "`fee_schedules` is sent. A verified captured webhook with the matching amount confirms the booking "
        "(E19-S02-T04 on the state machine of E19-S03-T02), sends the receipt (TPG 3.7.3, E19-S06-T01) and "
        "schedules the join link 15 minutes before the slot as a `scheduled_jobs` timer; an unpaid window is released "
        "by `holds.expire` and the patient told the booking was not completed. A tenant B teleconsult returns 404; "
        "audit `teleconsult.book` records each step. "
        "Done when: E16-S02-AC1 to AC4 pass in `" + BE_TESTS + "/integration/care/test_tc_booking.py`.",
        [1, 2, 3, 4], ["db-tc", "E16-S01:be", "E19-S02-T04", "E19-S03-T02", "E19-S06-T01"])
    s.t("int", "INT", "int", 4,
        "Create the payment link idempotently and fall back to in-person on gateway failure",
        "Create the link through the Razorpay link call of E19-S02-T03 with the same idempotency key, 10 s timeout, "
        "up to 3 attempts; then release the hold and offer an in-person slot, with audit `teleconsult.book` for each "
        "attempt. "
        "Done when: E16-S02-AC5 passes against a fake gateway.",
        [5], ["be", "E19-S02-T03"])
    s.t("sec", "SEC", "sec", 2,
        "Review teleconsult booking for payment integrity and scope",
        "Verifies CTL-35 (confirmation only by a verified webhook with the matching amount), CTL-24 (one link per "
        "idempotency key) and CTL-16 (tenant B 404). "
        "Done when: E16-S02-AC2, AC4 and AC5 are confirmed.",
        [2, 4, 5], ["int"])
    s.t("doc", "DOC", "be", 1,
        "Document teleconsult booking",
        "Update `docs/api/staff-api.md` for `POST /api/v1/teleconsults` and the payment window. "
        "Done when: the guide covers E16-S02-AC1 to AC3.",
        [1, 2, 3], ["be"])
    s.qa(6, "Automate every E16-S02 criterion",
         "`" + BE_TESTS + "/integration/care/test_tc_booking.py` with fake gateway and clock: AC1 hold and link, AC2 "
         "captured webhook confirms, receipt and join-link timer, AC3 expiry releases and tells the patient, AC4 "
         + ISO + ", AC5 3 attempts then in-person offer with audit. "
         "Done when: all five criteria pass in CI.",
         ["int", "sec"])
    s.t("db-tc", "DB", "db", 3,
        "Create `teleconsults` in revision 0024",
        "No task in any part created `teleconsults` (coordinator finding). Add it exactly as data LLD 3.10 specifies "
        "(room name without patient data, checklist and join timestamps, encrypted `accompanying_adult_ct`, "
        "`recording_enabled` with `ck_teleconsults_recording`, `ck_teleconsults_started`, "
        "`ux_teleconsults_appointment`) in the care revision 0024 with " + RLS + "; composite tenant foreign keys to "
        "`appointments`, `patients`, `doctors` and `consent_records` (E02-S02-T01). Downgrade drops it while empty. "
        "P8-S06-T03 reads visits from this table. "
        "Done when: E16-S02-AC1 and AC4 have their storage, `test_migrations.py` proves upgrade and downgrade, and "
        "the catalog test lists the table.",
        [1, 4], ["E15-S01:db", "E02-S02-T01", "P2-S04-T05"])
    return s


def s03() -> Story:
    s = Story("E16-S03")
    s.t("be", "BE", "be", 8,
        "Mint room-scoped LiveKit tokens after the shared visit checks, admit patients and record joins",
        "P8-S06-T03 serves `GET /api/patient/v1/visits/current` and gates joining by time window, OTP to the "
        "verified number and recorded consent; this task mints the token behind "
        "`POST /api/patient/v1/visits/current/join-token` and `POST /api/v1/teleconsults/{teleconsult_id}/join-token` "
        "(LLD): grant for room `tc-<teleconsult_id>` only, at most 10 minutes, re-issued while the call runs. The "
        "patient waits until the doctor admits them through `POST /api/v1/teleconsults/{teleconsult_id}/admit` (LLD). "
        "Opening 30 minutes after the slot end or with another number's OTP is refused with a message and the "
        "hospital's contact number. `POST /api/patient/v1/visits/current/events` (LLD) records a switch to audio "
        "only in `teleconsult_events`. Audit `teleconsult.join` with participant type, time and result. "
        "Done when: E16-S03-AC2, AC3, AC4 and AC6 pass in `" + BE_TESTS + "/integration/care/test_tc_join.py`.",
        [2, 3, 4, 6], ["E16-S02:be", "E16-S02:db-tc", "P8-S06-T03"])
    s.t("ops", "OPS", "ops", 8,
        "Ready the Mumbai LiveKit deployment for video rooms",
        "On the self-hosted LiveKit in `ap-south-1` that E11-S01-T01 runs on EC2: TURN over TLS 443 for restrictive "
        "networks, room limits for two or three participants, webhooks to the gateway `/v1/livekit`, `LIVEKIT_URL`, "
        "`LIVEKIT_API_KEY` and `LIVEKIT_API_SECRET` from Secrets Manager for the api (P1-S07-T01), and a synthetic "
        "join check every minute (P5-S05-T01), all in `infrastructure/terraform`. "
        "Done when: E16-S03-AC2 tokens join on staging and AC4 audio fallback works through TURN.",
        [2, 4], ["E11-S01-T01", "P1-S07-T01", "P5-S05-T01"])
    s.t("fe", "FE", "fe", 8,
        "Connect the video client with token renewal and audio fallback on the shared visit page",
        "On the visit data layer of P8-S06-T04 (which handles media permissions and errors), add in "
        "`apps/patient/features/visit/` the LiveKit browser SDK (`livekit-client`, a new dependency to approve "
        "first): join with the server token, renewal before the 10-minute expiry, and detection of bandwidth below "
        "what video needs for 10 s that offers audio only and posts the mode switch. "
        "Done when: E16-S03-AC2 and AC4 pass in Vitest with a fake room and in Playwright on Chromium and WebKit.",
        [2, 4], ["be", "ops", "P8-S06-T04"])
    s.t("ui", "FE", "ui", 8,
        "Add the device check, waiting room and refusal states to the shared visit page",
        "Extend the `/visit/[id]` page of P8-S06-T05 at `apps/patient/app/[lang]/visit/[id]/page.tsx` (RENAMES adds "
        "`[lang]`): device check with instructions in the patient's language, waiting room with the doctor's name, "
        "qualification and registration number, the audio-only offer, and refusal messages with the contact number; "
        "patient labels in English, Hindi and the tenant's enabled regional languages, per the slotsense-design skill. "
        "Done when: the CI parts of E16-S03-AC1 and AC5 and the AC3 refusal states pass their Playwright and axe "
        "checks.",
        [1, 3, 5], ["fe", "P8-S06-T05"])
    s.t("sec", "SEC", "sec", 4,
        "Review video access tokens, OTP gating and the join page policy",
        "Verifies CTL-74 (room-scoped tokens, 10-minute expiry, no cross-room join), CTL-13 (OTP to the verified "
        "number), CTL-22 (camera and microphone allowed only on `/visit`), CTL-42 (media in India) and CTL-16 (a "
        "tenant A token never opens a tenant B room). "
        "Done when: E16-S03-AC2, AC3 and AC6 are confirmed.",
        [2, 3, 6], ["be", "ops"])
    s.t("doc", "DOC", "ops", 2,
        "Document the join endpoints and the LiveKit video runbook",
        "Add the join-token, admit and events endpoints to `docs/api/patient-api.md` and `docs/api/staff-api.md` "
        "(the visit endpoints of P8-S06 are documented by P8-S06-T07), and a LiveKit video section (synthetic "
        "check, TURN, key rotation) to `docs/operations/runbook.md`. "
        "Done when: the docs cover E16-S03-AC2 and AC4.",
        [2, 4], ["ops", "be"])
    s.qa(8, "Automate every E16-S03 criterion",
         "`" + BE_TESTS + "/integration/care/test_tc_join.py` (AC2 token grants and expiry, AC3 late and wrong-number "
         "refusals, AC4 mode switch logged, AC6 audit and a tenant A token refused by a tenant B room) and `"
         + PAT_E2E + "/visit-join.spec.ts` on Chromium and WebKit with fake media devices (AC1 CI part) and a " + A11Y +
         " (AC5). For AC1 QA also records a real-device run on Android Chrome and iOS Safari, current and previous "
         "majors, for each release, because this cannot run in CI. "
         "Done when: all six criteria pass in CI and the real-device and screen-reader passes are recorded.",
         ["ui", "sec"])
    return s


def s04() -> Story:
    s = Story("E16-S04")
    s.t("be", "BE", "be", 8,
        "Record the TPG checklist and consent before a teleconsult can start",
        "`POST /api/v1/teleconsults/{teleconsult_id}/checks` (LLD) records Identity confirmed (two identifiers and "
        "age shown), Same condition as last visit and, for a patient under 18, the identified accompanying adult's "
        "name and relationship (encrypted `accompanying_adult_ct`); `checklist_completed_at` is set only when every "
        "required item is present, and Start is refused before that (`ck_teleconsults_started`). Consent: a "
        "patient-booked consult records implied consent (purpose `teleconsult`, E02-S02-T03) with time; one booked "
        "by a caregiver or health worker needs the patient's explicit tap through "
        "`POST /api/patient/v1/visits/current/consent`, which P8-S06-T03 serves; this task stores it against the "
        "encounter. Unticking Same condition sets `appointments.visit_type` to `new` so the drug guard uses "
        "first-consult rules. Audit `teleconsult.checklist` records each item and time, no clinical text; a tenant "
        "B consult returns 404. "
        "Done when: the backend parts of E16-S04-AC1 to AC6 pass in `" + BE_TESTS +
        "/integration/care/test_tc_checklist.py`.",
        [1, 2, 3, 4, 5, 6], ["E16-S03:be", "E02-S02-T03", "P8-S06-T03"])
    s.t("fe", "FE", "fe", 3,
        "Add checklist calls to the staff data layer",
        "Checklist hooks in `apps/web/features/teleconsults/use-checklist.ts`; the patient consent call is P8-S06's. "
        "Done when: Vitest covers the refusal before completion for E16-S04-AC1.",
        [1, 3], ["be"])
    s.t("ui", "FE", "ui", 6,
        "Build the checklist panel in the doctor's consult room",
        "Checklist panel in `apps/web/app/(staff)/teleconsults/[id]/page.tsx` with Start disabled until complete and "
        "the adult fields for minors, " + STAFF_LANG + ", per the slotsense-design skill; the patient's consent "
        "button sits on the P8-S06-T05 visit page. "
        "Done when: the CI part of E16-S04-AC6 passes and AC1 and AC2 are enforced in the UI.",
        [1, 2, 3, 6], ["fe"])
    s.t("sec", "SEC", "sec", 2,
        "Review the checklist for identity, consent and encryption",
        "Verifies CTL-12 (two identifiers and age), CTL-44 (implied versus explicit consent recorded), CTL-39 "
        "(accompanying adult encrypted) and CTL-57 (checklist audit without clinical text). "
        "Done when: E16-S04-AC2, AC3 and AC5 are confirmed.",
        [2, 3, 5], ["be"])
    s.t("doc", "DOC", "be", 1,
        "Document the checklist endpoint and the consent rule",
        "Update `docs/api/staff-api.md` for the checks endpoint and the implied versus explicit consent rule. "
        "Done when: the docs cover E16-S04-AC1 to AC3.",
        [1, 2, 3], ["be"])
    s.qa(6, "Automate every E16-S04 criterion",
         "`" + BE_TESTS + "/integration/care/test_tc_checklist.py` (AC1 Start refused until ticked, AC2 minor needs "
         "the adult, AC3 implied and explicit consent, AC4 first-consult switch, AC5 audit, AC6 " + ISO + ") and `"
         + WEB_E2E + "/tc-checklist.spec.ts` with a " + A11Y + " (AC6). "
         "Done when: all six criteria pass in CI and the manual screen-reader pass is recorded.",
         ["ui", "sec"])
    return s


def s05() -> Story:
    s = Story("E16-S05")
    s.t("db", "DB", "db", 1,
        "Store the encrypted guard override reason on prescription lines",
        "Add `prescription_lines.guard_override_reason_ct` (encrypted, as data LLD 3.10 now names it; RENAMES) with "
        "its `enc_key_version`. The story lists no DB layer; AC3 stores the reason with the prescription. "
        "Done when: E16-S05-AC3 has its storage and `test_migrations.py` passes.",
        [3], ["E15-S01:db"])
    s.t("be", "BE", "be", 8,
        "Open the pad from the call and enforce the telemedicine drug-list guard at signing",
        "`POST /api/v1/teleconsults/{teleconsult_id}/end` (LLD) ends the visit and opens a draft with consult type "
        "follow-up and mode video, delivered after signing by E15-S04. The guard in "
        "`care/domain/telemedicine_guard.py` runs at sign time: Schedule X or NDPS drugs block signing with the "
        "reason and no override; after an audio fallback, a drug outside the tenant's List O, A or B mapping needs "
        "an override reason stored encrypted on the line; first-consult rules apply when Same condition was "
        "unticked; if the drug master cannot be read, signing is blocked with Drug check unavailable, try again. "
        "Audit `rx.guard_block` or `rx.guard_override` with rule, drug code and reason; a tenant B consult returns "
        "404. The TPG list mapping source is Not verified; the guard blocks only Schedule X and NDPS and warns "
        "otherwise. "
        "Done when: E16-S05-AC1 to AC5 pass in `" + BE_TESTS + "/integration/care/test_tc_drug_guard.py`.",
        [1, 2, 3, 4, 5], ["db", "E16-S04:be", "E15-S02:be", "E15-S01:db-drug"])
    s.t("fe", "FE", "fe", 2,
        "Add End and prescribe and guard errors to the data layer",
        "Hooks in `apps/web/features/teleconsults/use-end-and-prescribe.ts` with problem-code messages for the guard "
        "block, the override requirement and the unavailable drug check. "
        "Done when: Vitest covers the three guard responses of E16-S05-AC2 to AC4.",
        [2, 3, 4], ["be"])
    s.t("ui", "FE", "ui", 6,
        "Build End and prescribe with guard messages and the override reason dialog",
        "End and prescribe action in the consult room that opens the pad in video mode, inline block messages, and "
        "an override dialog with a required reason, " + STAFF_LANG + ", per the slotsense-design skill. "
        "Done when: the CI part of E16-S05-AC6 passes and AC1 to AC3 are visible.",
        [1, 2, 3, 6], ["fe"])
    s.t("comp", "SEC", "comp", 2,
        "Check the guard rules against the Telemedicine Practice Guidelines",
        "Review the guard against TPG 3.7 (lists O, A, B and prohibited drugs) and the first-consult rules, and "
        "record which mappings stay Not verified. "
        "Done when: a written finding exists for E16-S05-AC2 and AC3.",
        [2, 3], ["be"])
    s.t("sec", "SEC", "sec", 2,
        "Review guard audit and scope",
        "Verifies CTL-57 (`rx.guard_block`, `rx.guard_override` with rule, drug code and reason), CTL-15 and CTL-16 "
        "(tenant B consult 404), CTL-39 (encrypted override reason) and CTL-27 (fail closed when the drug master is "
        "down). "
        "Done when: E16-S05-AC3 to AC5 are confirmed.",
        [3, 4, 5], ["be"])
    s.t("doc", "DOC", "be", 1,
        "Document End and prescribe and the guard outcomes",
        "Update `docs/api/staff-api.md` for the end endpoint and the guard problem codes. "
        "Done when: the guide covers E16-S05-AC1 to AC4.",
        [1, 2, 3, 4], ["be"])
    s.qa(6, "Automate every E16-S05 criterion",
         "`" + BE_TESTS + "/integration/care/test_tc_drug_guard.py` (AC1 pad type and mode and delivery, AC2 "
         "Schedule X block, AC3 audio override reason stored encrypted, AC4 drug master down blocks, AC5 audit and "
         + ISO + ") and `" + WEB_E2E + "/end-and-prescribe.spec.ts` with a " + A11Y + " (AC6). "
         "Done when: all six criteria pass in CI and the manual screen-reader pass is recorded.",
         ["ui", "comp", "sec"])
    return s


STORIES = [s01, s02, s03, s04, s05]
