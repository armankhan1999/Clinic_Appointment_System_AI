"""E15 E-prescription and reports on WhatsApp: stories S01-S04 (release R2).

Task order and keys are frozen (ids are published); new tasks go at the end of a story.
"""

from common import A11Y, BE_TESTS, ISO, PAT_E2E, RLS, STAFF_LANG, WEB_E2E, Story


def s01() -> Story:
    s = Story("E15-S01")
    s.t("db", "DB", "db", 6,
        "Create the prescription and document tables in revision 0024",
        "Add `documents`, `prescription_templates`, `prescriptions`, `prescription_lines`, "
        "`prescription_signatures` and `document_deliveries` exactly as data LLD 3.10 specifies (encrypted "
        "`advice_ct` and `note_ct`, the `prescriptions_sign_guard` trigger, `ck_documents_key_prefix`) with " + RLS +
        "; `prescription_signatures` is append-only (T5). Downgrade drops them while empty. Other parts add to "
        "these tables (E08-S05-T01 `documents.appointment_id`, P8-S05-T01 link step-up on `document_deliveries`). "
        "Done when: E15-S01-AC3, AC4 and AC7 have their storage and `test_migrations.py` proves upgrade and downgrade.",
        [3, 4, 7], ["P2-S04-T05", "E15-S11:db"])
    s.t("db-drug", "DB", "db", 3,
        "Create the drug master reference table with schedule flags",
        "Add `platform.drug_master` as data LLD 3.2 now specifies (reference data under RLS template T3): code, "
        "generic name, strength, form, optional brand names, schedule (none, X, NDPS) and telemedicine list, with a "
        "trigram index on the generic name for search. The source and licence of the drug data are Not verified "
        "(CDCI through SNOMED, or a commercial master); the loader is built against a sample file until the user "
        "decides. "
        "Done when: E15-S01-AC2 and AC5 have their storage and `test_migrations.py` passes.",
        [2, 5], ["P2-S04-T05"])
    s.t("be", "BE", "be", 8,
        "Create and edit structured prescription drafts for a checked-in visit",
        "In `apps/backend/src/clinic/care/app/prescriptions.py`: `POST /api/v1/prescriptions` (LLD) creates a draft "
        "only for a checked-in visit and only where the tenant enabled the pad because its HIS has none (feature "
        "switch); the read returns the header (doctor name, qualification, council registration number, HPR ID; "
        "patient full name, date of birth, age and sex). `PATCH /api/v1/prescriptions/{prescription_id}` (If-Match) "
        "edits structured lines (generic name, strength, form, dose, frequency code, duration, instruction phrase "
        "code); moving to `ready_to_sign` is refused while any line lacks duration or frequency, naming the line and "
        "field. A Schedule X or NDPS drug adds a warning naming the schedule (blocked in teleconsults by E16-S05). "
        "Tenant B visits and templates return 404. "
        "Done when: E15-S01-AC1, AC3, AC4, AC5 and AC7 pass in `" + BE_TESTS + "/integration/care/test_prescriptions.py`.",
        [1, 3, 4, 5, 7], ["db", "db-drug", "E13-S01:be", "P2-S07-T02", "P3-S05-T02"])
    s.t("be-search", "BE", "be", 6,
        "Search drugs generic-first and save templates and favourites",
        "Serve `GET /api/v1/drugs?q=` (LLD api-care) returning generic names first with strength and form and brand "
        "names only as secondary text, each with its master code; `GET` and `POST /api/v1/prescription-templates` "
        "(LLD) for doctor, department and tenant templates and favourites, applying a template inserts editable "
        "structured lines; saving writes audit `rx_template.save`. "
        "Done when: E15-S01-AC2, AC3 and AC7 pass in `test_prescriptions.py`.",
        [2, 3, 7], ["db", "db-drug"])
    s.t("fe", "FE", "fe", 3,
        "Add prescription pad data hooks with debounced drug search and ETags",
        "Hooks in `apps/web/features/prescriptions/use-prescription.ts`: draft read and line PATCH with If-Match, "
        "debounced drug search with request cancellation, template apply, and field errors mapped to the line. "
        "Done when: Vitest covers the stale-ETag path and the blocked-signing error of E15-S01-AC4.",
        [4], ["be", "be-search"])
    s.t("ui", "FE", "ui", 12,
        "Build the prescription pad with a keyboard-only drug search",
        "Add `apps/web/app/(staff)/prescriptions/[id]/page.tsx` and `apps/web/features/prescriptions/pad.tsx` "
        "(frontend LLD 12.5): header with both identifiers, an ARIA combobox drug search usable by keyboard alone, "
        "structured line editor, templates and favourites, incomplete fields highlighted, schedule warnings, "
        + STAFF_LANG + ", per the slotsense-design skill. "
        "Done when: the CI part of E15-S01-AC6 passes and AC1 to AC5 and the label part of AC7 are visible in the flow.",
        [1, 2, 3, 4, 5, 6, 7], ["fe"])
    s.t("sec", "SEC", "sec", 2,
        "Review the pad for clinical-data protection and tenant scope",
        "Verifies CTL-15 and CTL-16 (tenant B visit and template 404), CTL-39 (encrypted advice and notes), "
        "CTL-21 (structured fields validated) and CTL-57 (`rx_template.save`). "
        "Done when: E15-S01-AC7 is confirmed.",
        [7], ["be", "be-search"])
    s.t("doc", "DOC", "be", 1,
        "Document the prescription draft, drug search and template endpoints",
        "Update `docs/api/staff-api.md`. "
        "Done when: the guide covers E15-S01-AC2 to AC4.",
        [2, 3, 4], ["be-search"])
    s.qa(8, "Automate every E15-S01 criterion",
         "`" + BE_TESTS + "/integration/care/test_prescriptions.py` (AC1 header fields, AC2 generic-first search, AC3 "
         "template lines, AC4 signing blocked, AC5 schedule warning, AC7 " + ISO + " and audit) and `" + WEB_E2E +
         "/prescription-pad.spec.ts` with a " + A11Y + " and a keyboard-only drug search (AC6). "
         "Done when: all seven criteria pass in CI and the manual screen-reader pass is recorded.",
         ["ui", "sec"])
    return s


def s02() -> Story:
    s = Story("E15-S02")
    s.t("db", "DB", "db", 2,
        "Link a replacement prescription to the one it cancels and store the signature value",
        "Add `prescriptions.replaces_prescription_id` (composite foreign key to `prescriptions`; the name backend LLD "
        "7.3 uses), `prescriptions.cancelled_at` and `prescription_signatures.signature` (bytea). Corrections cancel "
        "and re-issue (PO decision in the story notes); data LLD 3.10 now defines these columns (`version_no` and `supersedes_id` were removed). The story lists no DB layer; the cancel-and-re-issue link and the "
        "cancellation date on the QR page need these columns. "
        "Done when: E15-S02-AC2 and AC4 have their storage and `test_migrations.py` passes.",
        [2, 4], ["E15-S01:db"])
    s.t("be", "BE", "be", 8,
        "Sign every line with step-up and issue; cancel with a reason and issue a replacement",
        "`POST /api/v1/prescriptions/{prescription_id}/sign` (LLD, If-Match) in `care/app/prescriptions.py`: refuse "
        "unless every line has `checked_at` (there is no sign-all), require MFA within the last 5 minutes or return "
        "401 `STEP_UP_REQUIRED` (P3-S09-T01), then set status `issued`, after which nothing can be edited, and write "
        "`prescription_signatures` with the SHA-256 of the canonical prescription signed by the tenant key through "
        "`shared/crypto.py`. `POST /api/v1/prescriptions/{prescription_id}/cancel` (LLD, re-auth) needs a reason, "
        "keeps the original in the record as `cancelled` with `cancelled_at`; the replacement is a new draft through "
        "`POST /api/v1/prescriptions` with `replaces_prescription_id`, which gets its own reference and verification "
        "code when issued and is delivered as replacing the earlier one (E15-S04). Only the draft's own doctor may "
        "sign or cancel (403 for another doctor, 404 for tenant B). Audit `prescription.sign` and "
        "`prescription.cancel` with doctor, prescription reference, hash and request ID, never drug names. "
        "Done when: E15-S02-AC1, AC2, AC4, AC5 and AC6 pass in `" + BE_TESTS + "/integration/care/test_rx_sign.py`.",
        [1, 2, 4, 5, 6], ["db", "E15-S01:be", "P3-S09-T01"])
    s.t("be-pdf", "BE", "be", 8,
        "Render the issued PDF with signature tier and a verification QR that shows no patient data",
        "Handler for `prescription.signed` on the `render` queue: build the PDF (tenant letterhead, tier 2 "
        "signature image, registration number, QR to `/verify/{code}`) into S3 under the tenant prefix with SSE-KMS "
        "and a `documents` row. `GET /api/patient/v1/verify/{code}` (LLD) calls the definer function "
        "`clinic.verify_prescription(code)` and returns only validity (issued or cancelled), issue date, doctor name "
        "and registration number, never the patient's name, initials or medicines; a cancelled prescription shows "
        "Cancelled with the cancellation date. The PDF library is a new dependency to approve first. "
        "Done when: E15-S02-AC3 and AC4 pass in `test_rx_sign.py`.",
        [3, 4], ["be", "E15-S11:be"])
    s.t("fe", "FE", "fe", 3,
        "Handle step-up and outcome-unknown signing and cancelling in the data layer",
        "Sign and cancel mutations in `apps/web/features/prescriptions/use-sign.ts`: on `STEP_UP_REQUIRED` go to "
        "`/auth/reauth?next=` and resume the same call with the same `Idempotency-Key` (P3-S09-T05); never show "
        "issued until the server confirms; the replacement draft opens pre-filled from the cancelled one. "
        "Done when: Vitest covers the step-up resume of E15-S02-AC2 and the replacement draft of AC4.",
        [2, 4], ["be", "P3-S09-T05"])
    s.t("ui", "FE", "ui", 6,
        "Build the sign screen with one tick per line and no Sign all, plus Cancel and replace",
        "Sign view in `apps/web/features/prescriptions/sign.tsx`: each line's tick box is keyboard-operable and "
        "announced with the drug name, Sign stays disabled until every line is ticked, and an issued prescription "
        "offers Cancel with a required reason and Write replacement; " + STAFF_LANG + ", per the slotsense-design "
        "skill. "
        "Done when: E15-S02-AC1 and the CI part of AC7 pass their Playwright and axe checks.",
        [1, 4, 7], ["fe"])
    s.t("ui-verify", "FE", "ui", 3,
        "Build the public verification page in the patient app",
        "Add `apps/patient/app/[lang]/verify/[code]/page.tsx` (frontend LLD 12.6; RENAMES adds `[lang]`): issued or "
        "cancelled with the date, issue date, doctor name and registration number; never the patient's name, "
        "initials or medicines. "
        "Done when: E15-S02-AC3 and AC4 render as specified in Playwright.",
        [3, 4], ["be-pdf"])
    s.t("sec", "SEC", "sec", 4,
        "Review signing, step-up, hashing, cancellation and the public verify page",
        "Verifies CTL-10 (step-up within 5 minutes), CTL-41 (tenant signing key use), CTL-24 (hash covers every "
        "line; issued rows immutable; cancel keeps the original), CTL-15 (403 other doctor, 404 tenant B), CTL-42 "
        "(verify page shows no patient data at all) and CTL-57 (sign and cancel audit without drug names). "
        "Done when: E15-S02-AC2 to AC6 are confirmed.",
        [2, 3, 4, 5, 6], ["be-pdf"])
    s.t("doc", "DOC", "be", 1,
        "Document signing, cancellation and the verify endpoint",
        "Update `docs/api/staff-api.md` for sign, cancel and the replacement draft, and add the verify endpoint to "
        "`docs/api/patient-api.md` (new file). "
        "Done when: the docs cover E15-S02-AC2 to AC4.",
        [2, 3, 4], ["be-pdf"])
    s.qa(8, "Automate every E15-S02 criterion",
         "`" + BE_TESTS + "/integration/care/test_rx_sign.py` (AC1 all lines required, AC2 step-up, issue and hash, "
         "AC3 PDF content and a verify response with no patient name, initials or medicines, AC4 cancel with reason, "
         "Cancelled on the old QR and a new reference and code on the replacement, AC5 audit fields, AC6 403 and "
         + ISO + "), `" + WEB_E2E + "/rx-sign.spec.ts` with a " + A11Y + " (AC7) and `" + PAT_E2E + "/verify.spec.ts`. "
         "Done when: all seven criteria pass in CI and the manual screen-reader pass is recorded.",
         ["ui", "ui-verify", "sec"])
    return s


def s03() -> Story:
    s = Story("E15-S03")
    s.t("be", "BE", "be", 4,
        "Queue the HIS write-back for each issued prescription without blocking delivery",
        "On `prescription.signed` emit the integration request `his.prescription.requested` (BE-07 naming) on "
        "`connector-sync` with idempotency key = prescription ID (a correction is a new prescription with its own "
        "ID, E15-S02-AC4), set `his_writeback_status` to pending, and show HIS sync pending to the doctor; patient "
        "delivery does not wait. Write audit `rx.his_sync` with the final status. "
        "Done when: E15-S03-AC1, AC2 and AC5 pass in `" + BE_TESTS + "/integration/care/test_rx_his.py`.",
        [1, 2, 5], ["E15-S02:be", "P4-S01-T02"])
    s.t("int", "INT", "int", 12,
        "Write MedicationRequest and DocumentReference to the HIS idempotently with 24-hour retries",
        "In `apps/backend/src/clinic/integration/`: send a FHIR R4 MedicationRequest set plus a DocumentReference "
        "with the PDF (NRCeS profiles) or the vendor adapter's equivalent, using the tenant's own connector "
        "(E04-S01-T04) and encrypted credentials (E04-S02-T02); 15 s timeout; retries with jittered backoff for up "
        "to 24 hours, then a dead letter (E04-S09-T02) and a count on connector health (E04-S10-T01); replay reuses "
        "the prescription ID as idempotency key so no second HIS record appears and the status becomes Synced. The "
        "connector log records tenant, prescription reference, HIS response code and attempt number, never drug "
        "names. "
        "Done when: E15-S03-AC1 to AC5 pass against a FHIR sandbox fake in `test_rx_his.py`.",
        [1, 2, 3, 4, 5], ["be", "E04-S01-T04", "E04-S02-T02", "E04-S09-T02", "E04-S10-T01"])
    s.t("sec", "SEC", "sec", 2,
        "Review the write-back for credential scope and log content",
        "Verifies CTL-32 (tenant A credentials only), CTL-33 (FHIR payload validation), CTL-16 (tenant A "
        "prescriptions only) and CTL-58 (no drug names in connector logs). "
        "Done when: E15-S03-AC4 and AC5 are confirmed.",
        [4, 5], ["int"])
    s.qa(6, "Automate every E15-S03 criterion",
         "`" + BE_TESTS + "/integration/care/test_rx_his.py` with a fake FHIR HIS: AC1 payload and the prescription ID "
         "as key (a replacement gets its own), AC2 timeout and 5xx retries to the dead-letter queue with pending "
         "shown, AC3 replay creates no second record, AC4 tenant A connector and credentials only, AC5 log and audit "
         "fields with the prescription reference. "
         "Done when: all five criteria pass in CI.",
         ["sec"])
    return s


def s04() -> Story:
    s = Story("E15-S04")
    s.t("be-render", "BE", "be", 6,
        "Render the medicine schedule from structured fields and approved phrases",
        "Deterministic renderer in `care/domain/schedule_renderer.py`: frequency code, dose, timing and duration "
        "map to staff-approved `translation_strings` of kind `medicine_phrase` per locale (for example 1 tablet "
        "morning and night after food, 5 days), never BD or TDS; a missing phrase falls back to English for that "
        "line and logs `rx_phrase_missing`; no machine translation is ever sent. "
        "Done when: E15-S04-AC1 and AC5 pass in unit tests with Tamil and missing-phrase cases.",
        [1, 5])
    s.t("be", "BE", "be", 6,
        "Deliver the issued prescription by OTP link and apply the prescription access rules",
        "On issue, create a `document_deliveries` row (default `otp_link`, link token hash, 7-day expiry) to the "
        "account holder, with a message naming the patient by first name and masked UHID; a replacement says it "
        "replaces the earlier prescription. Viewing uses the patient document endpoints and link step-up of "
        "P8-S05-T01 and P8-S05-T02 (5-minute presigned URL; shared OTP policy of P8-S03: 6 digits, 5 minutes, 3 "
        "attempts, then a 15-minute block); this task adds the prescription rules: the step-up code goes only to the "
        "patient's verified number (or an approved delegate's, E15-S08), an OTP for another number or a tenant B "
        "session is refused, and each successful open writes audit `rx.view` with viewer type and time (P8-S05-T02 "
        "also writes `document.viewed`). Only issued prescriptions are ever delivered. A final Meta failure sends "
        "the SMS link when enabled, otherwise sets `rx_delivery_failed` on the visit for staff. "
        "Done when: E15-S04-AC2, AC3, AC4 and AC6 pass in `" + BE_TESTS + "/integration/care/test_rx_delivery.py`.",
        [2, 3, 4, 6], ["be-render", "E15-S02:be-pdf", "P8-S05-T02", "P4-S07-T01"])
    s.t("int", "INT", "int", 3,
        "Send the prescription-ready template and the SMS fallback",
        "Utility template `prescription_ready` per locale naming the doctor and registration number with the link, "
        "sent with purpose `document_delivery`; WhatsApp retries 3 times with backoff (P4-S05-T01), then the DLT SMS "
        "with the link (E03-S06-T02) when the tenant enabled it. "
        "Done when: E15-S04-AC1 and AC4 payloads match fake Meta and SMS servers.",
        [1, 4], ["be", "E03-S04-T03", "E03-S06-T02"])
    s.t("fe", "FE", "fe", 2,
        "Add the prescription schedule to the shared document data flow",
        "The document data flow, step-up and URL fetch of `/d/[token]` are built by P8-S05-T03; this task adds the "
        "prescription payload (schedule rows, doctor and registration number, replacement notice) to its zod "
        "schemas in `apps/patient/features/documents/`. Nothing is built twice. "
        "Done when: Vitest covers the prescription schema used by E15-S04-AC7.",
        [7], ["be", "P8-S05-T03"])
    s.t("ui", "FE", "ui", 3,
        "Show the medicine schedule as a real table in the shared document viewer",
        "On the viewer of P8-S05-T04 at `apps/patient/app/[lang]/d/[token]/page.tsx` (RENAMES adds `[lang]`), add "
        "the prescription view: the schedule as an HTML table with headers in the patient's language, never an "
        "image, per the slotsense-design skill. The OTP screen and PDF view are P8-S05's. "
        "Done when: the CI part of E15-S04-AC7 passes its Playwright and axe checks.",
        [7], ["fe", "P8-S05-T04"])
    s.t("sec", "SEC", "sec", 3,
        "Review prescription delivery for OTP target, link and message hygiene",
        "Verifies CTL-13 (OTP to the patient's verified number only), CTL-56 (document access by link plus OTP), "
        "CTL-37 (first name and masked UHID only), CTL-75 (session bound to the tenant's domain) and CTL-57 "
        "(`rx.view`). "
        "Done when: E15-S04-AC2, AC3 and AC6 are confirmed.",
        [2, 3, 6], ["be"])
    s.t("doc", "DOC", "be", 1,
        "Document the prescription-specific delivery and access rules",
        "Add the prescription delivery, replacement notice and access rules to `docs/api/patient-api.md`; the "
        "generic document and step-up endpoints are documented by P8-S05-T06. "
        "Done when: the docs cover E15-S04-AC2 and AC6.",
        [2, 6], ["be", "P8-S05-T06"])
    s.qa(8, "Automate every E15-S04 criterion",
         "`" + BE_TESTS + "/integration/care/test_rx_delivery.py` with fake Meta and SMS (AC1 template and Tamil "
         "schedule, AC2 OTP rules and 7-day expiry, AC3 masked UHID, AC4 retries, SMS and flag, AC5 English fallback "
         "and log, AC6 wrong number and tenant B session refused with audit) and `" + PAT_E2E + "/rx-viewer.spec.ts` "
         "with a " + A11Y + " (AC7). "
         "Done when: all seven criteria pass in CI and the manual screen-reader pass is recorded.",
         ["ui", "int", "sec"])
    return s


STORIES = [s01, s02, s03, s04]
