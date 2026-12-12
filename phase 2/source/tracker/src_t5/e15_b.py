"""E15 E-prescription and reports on WhatsApp: stories S05-S08 (release R2).

Task order and keys are frozen (ids are published); new tasks go at the end of a story.
"""

from common import A11Y, BE_TESTS, ISO, PAT_E2E, RLS, STAFF_LANG, WEB_E2E, Story


def s05() -> Story:
    s = Story("E15-S05")
    s.t("be", "BE", "be", 8,
        "Share a prescription with a chosen pharmacy only after explicit consent",
        "Serve `GET /api/patient/v1/documents/current/pharmacies` (the tenant's active partner pharmacies, "
        "alphabetical, no ranking), `POST /api/patient/v1/documents/current/shares` and the revoke call (LLD 7.4) in "
        "`care/api/patient.py`. A share takes a partner or a patient-entered WhatsApp number or email (stored as a "
        "`partner_pharmacies` row with source `patient_entered`, never listed to others), writes the "
        "`consent_records` row (purpose `pharmacy_share`, pharmacy, prescription reference, time, channel) through "
        "the consent service of E02-S02-T03 before anything is sent, then creates a `document_deliveries` link to "
        "the verification-QR PDF valid 7 days. The link always goes to the patient to forward; it goes to the "
        "pharmacy directly only by email or to a partner pharmacy whose `whatsapp_opt_in_at` records opt-in to the "
        "hospital's WhatsApp number (E15-S11). Revoke stops the link at once and writes audit `rx.share_revoke`. "
        "Nothing is ever sent to a pharmacy by default. Pharmacies of other tenants never appear. The same steps "
        "run as WhatsApp buttons. "
        "Done when: E15-S05-AC1 to AC4 and the tenant part of AC6 pass in `" + BE_TESTS +
        "/integration/care/test_pharmacy_share.py`.",
        [1, 2, 3, 4, 6], ["E15-S04:be", "E15-S11:db", "E02-S02-T03"])
    s.t("int", "INT", "int", 4,
        "Deliver the pharmacy link by email or to opted-in partners, with retries and a failure notice",
        "Send the link to the patient on WhatsApp for forwarding, and directly to the pharmacy only by SES email "
        "(E03-S06-T03) or as a utility template `pharmacy_share` to a partner pharmacy that opted in to the "
        "hospital's WhatsApp number; 3 retries with backoff (P4-S05-T01); on final failure tell the patient it could "
        "not be delivered and offer another pharmacy. "
        "Done when: E15-S05-AC3 and AC5 pass against fake Meta and SES servers, including no direct WhatsApp send to "
        "a pharmacy without opt-in.",
        [3, 5], ["be", "E03-S04-T03", "E03-S06-T03"])
    s.t("fe", "FE", "fe", 2,
        "Add pharmacy list, share and revoke calls to the patient data layer",
        "Hooks in `apps/patient/features/documents/use-pharmacy-share.ts` with `Idempotency-Key` on share. "
        "Done when: Vitest covers share and revoke for E15-S05-AC2 and AC4.",
        [2, 4], ["be"])
    s.t("ui", "FE", "ui", 6,
        "Build the pharmacy picker and the consent screen",
        "In `apps/patient/app/[lang]/d/[token]` (RENAMES adds `[lang]`): Send to a pharmacy, partner list or free "
        "entry, a consent screen naming the pharmacy, a forward-to-pharmacy option for the patient, the shares list "
        "with Revoke, patient labels in English, Hindi and the tenant's enabled regional languages, per the "
        "slotsense-design skill. "
        "Done when: the CI part of E15-S05-AC6 passes and AC1 and AC2 are usable by keyboard.",
        [1, 2, 6], ["fe"])
    s.t("sec", "SEC", "sec", 2,
        "Review pharmacy sharing for consent-first, opt-in and link revocation",
        "Verifies CTL-44 (consent row before any send), CTL-37 (direct WhatsApp only to opted-in partners; message "
        "content), CTL-56 (link stops on revoke) and CTL-16 (other tenants' pharmacies never shown). "
        "Done when: E15-S05-AC2 to AC4 are confirmed.",
        [2, 3, 4], ["int"])
    s.t("doc", "DOC", "be", 1,
        "Document the pharmacy share endpoints",
        "Add the pharmacy list, share and revoke endpoints and the opt-in rule to `docs/api/patient-api.md`. "
        "Done when: the docs cover E15-S05-AC1 to AC4.",
        [1, 2, 3, 4], ["be"])
    s.qa(6, "Automate every E15-S05 criterion",
         "`" + BE_TESTS + "/integration/care/test_pharmacy_share.py` (AC1 list order and free entry, AC2 consent "
         "written first with the prescription reference, AC3 link to the patient, direct only by email or to an "
         "opted-in partner, no default send, AC4 revoke and audit, AC5 retries and notice) and `" + PAT_E2E +
         "/pharmacy-share.spec.ts` with a " + A11Y + " and a tenant B pharmacy absent (AC6). "
         "Done when: all six criteria pass in CI and the manual screen-reader pass is recorded.",
         ["ui", "sec"])
    return s


def s06() -> Story:
    s = Story("E15-S06")
    s.t("db", "DB", "db", 3,
        "Create `reports` with the ordering doctor in revision 0024",
        "Add `reports` as data LLD 3.10 specifies, including `ordering_doctor_id` and the NABH KPI 23 columns that "
        "E22-S04 (t6) reads and does not create: `diagnostic_started_at`, `diagnostic_wait_started_at`, "
        "`diagnostic_wait_basis` (appointment or arrival) and `encounter_class` (outpatient, inpatient, emergency, "
        "unknown; default unknown), with " + RLS + ". The story lists no DB layer; reports need a table. "
        "Done when: E15-S06-AC5 and AC6 have their storage, the four KPI 23 columns exist with their CHECKs, and "
        "`test_migrations.py` passes.",
        [5, 6], ["E15-S01:db", "E15-S11:db"])
    s.t("int", "INT", "int", 8,
        "Map final LIS and RIS results to report-ready events",
        "In the integration context: a FHIR DiagnosticReport with `status=final` from the connector (E04-S03-T03), "
        "and an HL7 v2 ORU^R01 whose result status is final, become a report-ready event; preliminary or "
        "corrected-pending results never do. HL7 v2 transport through Open Integration Engine ships with E04-S06 in "
        "R3, so in R2 the ORU^R01 mapper is built and tested with fixture messages. "
        "Done when: E15-S06-AC1 passes with FHIR and HL7 fixtures, including preliminary results that send nothing.",
        [1], ["E04-S01-T04", "E04-S03-T03"])
    s.t("int-pdf", "INT", "int", 6,
        "Fetch the signed report PDF with 6-hour retries and a PACS view link where the PACS can issue one",
        "Fetch the LIS-signed PDF with a 15 s timeout, retrying with backoff for 6 hours; the patient is not told "
        "until the PDF is stored (malware-scanned `documents` row); after 6 hours the report is flagged for lab "
        "staff. For radiology, ask the RIS adapter for a view-only PACS link valid 24 hours on open where the "
        "tenant's PACS can issue one; otherwise serve the radiology report PDF only with a note that images are "
        "available at the hospital; never DICOM files. "
        "Done when: E15-S06-AC2 (both PACS cases) and AC4 pass against fake LIS and RIS servers.",
        [2, 4], ["int", "E04-S09-T02"])
    s.t("be", "BE", "be", 8,
        "Match reports to one patient and deliver the report-ready alert by OTP link",
        "In `care/app/reports.py`: match only on tenant A's UHID plus two identifiers (`person_identifiers`, "
        "E07-S04-T01); zero or several matches park the event for lab staff as an `integration_dead_letters` row with "
        "reason `patient_unmatched` and send nothing. A match writes `reports` and `documents`, then sends the "
        "utility template `report_ready` (purpose `document_delivery`) through `notifications` kind `document_ready` "
        "with an OTP link, using the patient document endpoints of P8-S05-T02; when the tenant enabled PDF "
        "attachments for non-sensitive tests the PDF goes only to the patient's own verified number. Every view or "
        "download writes audit `report.view` with viewer (patient or delegate), report ID and time. "
        "Done when: E15-S06-AC1, AC2, AC3, AC5 and AC6 pass in `" + BE_TESTS + "/integration/care/test_reports.py`.",
        [1, 2, 3, 5, 6], ["db", "int", "E15-S04:be", "E07-S04-T01", "P8-S05-T02"])
    s.t("fe", "FE", "fe", 2,
        "Add report data to the shared document flow and parked events to the staff client",
        "Extend the P8-S05-T03 document data flow in `apps/patient/features/documents/` with the report payload "
        "(PACS link or the images-at-hospital note), and add the parked-event list query for lab staff in "
        "`apps/web/features/reports/use-reports.ts`. "
        "Done when: Vitest covers the report schemas for E15-S06-AC2.",
        [2, 6], ["be", "P8-S05-T03"])
    s.t("ui", "FE", "ui", 6,
        "Add the report view to the shared viewer and the staff parked list",
        "Report view on the P8-S05-T04 viewer at `apps/patient/app/[lang]/d/[token]/page.tsx` (RENAMES adds "
        "`[lang]`): PDF, the PACS link or the images-at-hospital note; a parked-events list on `/reports` for lab "
        "staff; patient labels in English, Hindi and the tenant's enabled regional languages, " + STAFF_LANG + ", per "
        "the slotsense-design skill. "
        "Done when: the CI part of E15-S06-AC7 passes its Playwright and axe checks.",
        [2, 6, 7], ["fe", "P8-S05-T04"])
    s.t("sec", "SEC", "sec", 3,
        "Review report matching, delivery and access",
        "Verifies CTL-12 (UHID and two identifiers only), CTL-33 (HL7 and FHIR input validation), CTL-56 and CTL-13 "
        "(OTP to the patient's own number), CTL-16 (tenant A identifiers only) and CTL-57 (`report.view`). "
        "Done when: E15-S06-AC2, AC3, AC5 and AC6 are confirmed.",
        [2, 3, 5, 6], ["be"])
    s.t("doc", "DOC", "be", 1,
        "Document report delivery and the parked-event list",
        "Update `docs/api/patient-api.md` for report viewing and the PACS fallback, and "
        "`docs/operations/runbook.md` for handling parked report events. "
        "Done when: the docs cover E15-S06-AC2, AC4 and AC6.",
        [2, 4, 6], ["be"])
    s.qa(8, "Automate every E15-S06 criterion",
         "`" + BE_TESTS + "/integration/care/test_reports.py` with fake LIS, RIS and Meta (AC1 final only, AC2 OTP, "
         "PACS link when available and the PDF-only fallback with the note, AC3 attachment to the own number only, "
         "AC4 6-hour retries then the staff flag, AC5 audit, AC6 unmatched and ambiguous parked with " + ISO + ") and `"
         + PAT_E2E + "/report-viewer.spec.ts` with a " + A11Y + " (AC7). "
         "Done when: all seven criteria pass in CI and the manual screen-reader pass is recorded.",
         ["ui", "int-pdf", "sec"])
    return s


def s07() -> Story:
    s = Story("E15-S07")
    s.t("be", "BE", "be", 8,
        "Hold sensitive results for the ordering doctor and release them only by choice",
        "Before any report-ready message, check `result_hold_rules` (test code or category, per branch): a match "
        "sets status `held`, sends nothing to the patient or any delegate or guardian (P8-S05-T02 returns the held "
        "state), and places the report in the ordering doctor's Held results queue. `GET /api/v1/reports?status=held` "
        "(LLD) shows only that doctor's patients in the tenant; `POST /api/v1/reports/{report_id}/release` (LLD) "
        "sends the normal alert; `POST /api/v1/reports/{report_id}/discuss` (LLD api-care) sends a message with no "
        "result content asking the patient to book or await a call. Audit `report.hold_release` records the choice; "
        "tenant B report IDs return 404. "
        "Done when: E15-S07-AC1, AC3, AC4 and AC5 pass in `" + BE_TESTS + "/integration/care/test_report_holds.py`.",
        [1, 3, 4, 5], ["E15-S06:be", "E15-S11:be"])
    s.t("be-critical", "BE", "be", 4,
        "Alert the ordering or on-call doctor to critical values within 5 minutes, before the patient",
        "A report flagged critical by the LIS raises an in-app alert (SSE topic `alerts:<branch>`) and an SMS "
        "(`notifications` kind `staff_alert`) to the ordering clinician, or when none is assigned to the branch's "
        "on-call doctor named in report settings (`alerts.on_call_doctor_staff_user_id`, E15-S11), within 5 minutes "
        "and before anything reaches the patient. The SMS goes only to a verified work mobile "
        "(`staff_users.work_phone` with `work_phone_verified_at`); a doctor without one gets the in-app alert and an "
        "email. When the branch has no on-call doctor named, the branch admin is alerted too and the report stays "
        "held. A `scheduled_jobs` timer escalates an unacknowledged alert. The 5-minute target is Proposed in the "
        "story. "
        "Done when: E15-S07-AC2 passes in `test_report_holds.py` with a fake clock, fake SMS and email servers, for "
        "each of the four recipient cases.",
        [2], ["be", "E15-S11:be", "P4-S07-T01", "P4-S08-T02"])
    s.t("fe", "FE", "fe", 2,
        "Add held-results queries and release actions to the staff data layer",
        "Hooks in `apps/web/features/reports/use-held-results.ts` with `Idempotency-Key` on release and discuss, "
        "refreshed by the alert SSE notice. "
        "Done when: Vitest covers release and discuss for E15-S07-AC3.",
        [3], ["be"])
    s.t("ui", "FE", "ui", 6,
        "Build the Held results queue on `/reports`",
        "Held results list for doctors with test, patient, age of hold and the two actions, critical alerts shown "
        "first, " + STAFF_LANG + ", per the slotsense-design skill. "
        "Done when: the CI part of E15-S07-AC5 passes its Playwright and axe checks.",
        [3, 5], ["fe"])
    s.t("sec", "SEC", "sec", 2,
        "Review result holds for leaks to patients, delegates and other doctors",
        "Verifies CTL-56 (held reports unreadable by patient, delegate or guardian links), CTL-15 (doctor and branch "
        "scope, tenant B 404), CTL-58 (staff SMS carries no result content or patient name) and CTL-57 "
        "(`report.hold_release`). "
        "Done when: E15-S07-AC1, AC2, AC4 and AC5 are confirmed.",
        [1, 2, 4, 5], ["be", "be-critical"])
    s.t("doc", "DOC", "be", 1,
        "Document the held-results endpoints and the critical-alert recipients",
        "Update `docs/api/staff-api.md` for the held list, release and discuss, and the runbook for the on-call "
        "doctor setting and work-mobile verification. "
        "Done when: the docs cover E15-S07-AC2 and AC3.",
        [2, 3], ["be", "be-critical"])
    s.qa(6, "Automate every E15-S07 criterion",
         "`" + BE_TESTS + "/integration/care/test_report_holds.py` (AC1 hold-list match sends nothing, AC2 critical "
         "alert inside 5 minutes before the patient: ordering doctor, on-call doctor, no verified mobile (email) and "
         "no on-call doctor (branch admin, still held), AC3 both choices and audit, AC4 delegate and guardian "
         "blocked) and `" + WEB_E2E + "/held-results.spec.ts` with " + ISO + " and a " + A11Y + " (AC5). "
         "Done when: all five criteria pass in CI and the manual screen-reader pass is recorded.",
         ["ui", "be-critical", "sec"])
    return s


def s08() -> Story:
    s = Story("E15-S08")
    s.t("db", "DB", "db", 2,
        "Add document scope and expiry to family links",
        "Add `family_links.document_scope text[]` (report categories) and `family_links.access_expires_at "
        "timestamptz` as data LLD 3.5 now specifies, on the table revision 0013 creates (E06-S01-T01). The story "
        "lists no DB layer; a scoped, expiring delegation needs them. "
        "Done when: E15-S08-AC2 has its storage and `test_migrations.py` passes.",
        [2], ["E06-S01-T01"])
    s.t("be", "BE", "be", 8,
        "Enforce patient-approved delegation and guardian access to reports",
        "Access rules in `care/app/document_access.py`: on a shared number with no delegate the account holder sees "
        "Report ready for Asha (UHID ending 4821) but opening needs Asha's own OTP; a delegation created with Asha's "
        "OTP (WhatsApp or desk) stores scope and expiry on `family_links` with `can_view_documents` and a "
        "`consent_records` row of purpose `family_document_access` (E02-S02-T03), after which the delegate opens "
        "lab reports with their own OTP; a verified guardian of a patient under 18 opens as Data Principal (DPDP "
        "s.2(j), E06-S07-T02). Revocation marks the link revoked, sets matching `document_deliveries` to `revoked` so "
        "existing links stop at once, and writes audit `delegate.revoke`. Patient API `POST /api/patient/v1/delegations` "
        "and `DELETE /api/patient/v1/delegations/{link_id}` (LLD 7.4) and staff "
        "`POST /api/v1/reports/{report_id}/family-access` (LLD). A tenant B report link returns not found. "
        "Done when: E15-S08-AC1 to AC5 pass in `" + BE_TESTS + "/integration/care/test_delegation.py`.",
        [1, 2, 3, 4, 5], ["db", "E15-S06:be", "E06-S07-T02", "E02-S02-T03", "P8-S03-T01"])
    s.t("be-wa", "BE", "be", 4,
        "Run the delegate management steps on WhatsApp in the patient's language",
        "Deterministic button flow in `channels` for adding, listing and revoking a delegate, with the OTP "
        "confirmation and texts from approved `translation_strings` (E10-S05-T02). "
        "Done when: E15-S08-AC2 and the WhatsApp part of AC6 pass with the fake WhatsApp adapter.",
        [2, 6], ["be", "E10-S05-T02"])
    s.t("fe", "FE", "fe", 2,
        "Add delegation calls to the patient data layer",
        "Hooks in `apps/patient/features/family/use-delegations.ts` with OTP step-up on create and revoke. "
        "Done when: Vitest covers the step-up path for E15-S08-AC2 and AC4.",
        [2, 4], ["be"])
    s.t("ui", "FE", "ui", 6,
        "Build delegate management in the patient app",
        "Delegates section on `apps/patient/app/[lang]/family/page.tsx` (frontend LLD 12.6; RENAMES adds `[lang]`): "
        "add a delegate with report types and expiry, list and revoke, patient labels in English, Hindi and the "
        "tenant's enabled regional languages, per the slotsense-design skill. "
        "Done when: the CI part of E15-S08-AC6 passes its Playwright and axe checks.",
        [2, 4, 6], ["fe"])
    s.t("sec", "SEC", "sec", 3,
        "Review delegation, guardianship and revocation",
        "Verifies CTL-44 (patient consent recorded; guardian path for children only), CTL-56 and CTL-13 (each "
        "person opens with their own OTP), CTL-12 (identity of the delegate), CTL-16 (tenant B not found) and "
        "CTL-57 (`delegate.revoke`). "
        "Done when: E15-S08-AC1 to AC5 are confirmed.",
        [1, 2, 3, 4, 5], ["be"])
    s.t("doc", "DOC", "be", 1,
        "Document the delegation endpoints",
        "Add the delegation endpoints to `docs/api/patient-api.md` and the family-access endpoint to "
        "`docs/api/staff-api.md`. "
        "Done when: the docs cover E15-S08-AC2 and AC4.",
        [2, 4], ["be"])
    s.qa(8, "Automate every E15-S08 criterion",
         "`" + BE_TESTS + "/integration/care/test_delegation.py` (AC1 notice without access, AC2 delegation with "
         "consent and the delegate's OTP, AC3 guardian of a minor, AC4 revoke stops links and audit, AC5 tenant B "
         "not found) and `" + PAT_E2E + "/delegates.spec.ts` with a " + A11Y + " plus the WhatsApp steps (AC6). "
         "Done when: all six criteria pass in CI and the manual screen-reader pass is recorded.",
         ["ui", "be-wa", "sec"])
    return s


STORIES = [s05, s06, s07, s08]
