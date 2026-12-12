"""E08 (F8): ABHA verification, pre-registration and Scan & Share via ABDM V3 M1."""

from b_common import CAREGIVER, IMPL, IT_ADMIN, PLAN_HOSP, a11y, audit, iso, story

S = []

S.append(story(
    "E08-S01", "Set the facility HFR ID and counter QR codes", IT_ADMIN,
    "to enter each branch's HFR ID and generate a QR code for each registration counter",
    "patients can verify ABHA and Scan & Share at the right branch and counter",
    "Must", "R2", 5, ["BE", "FE", "DB", "INT", "QA"], [], PLAN_HOSP,
    [
        ("a branch with an HFR ID from E01",
         "the admin adds counters `OPD1` and `OPD2`",
         "a printable QR is generated per counter encoding `share-profile?hip-id=<HFR ID>&counter-id=<counter>`, with counter IDs of 1 to 20 letters or digits"),
        ("a counter ID with a space, symbol or more than 20 characters", "the admin saves it",
         "it is refused with a field error"),
        ("a counter that already has printed QR codes", "the admin tries to rename it",
         "renaming is blocked because ABDM expects a stable counter ID; the admin can retire it and create a new one"),
        ("an inbound Scan & Share request", "it is routed",
         "the `X-HIP-ID` (HFR ID) selects the tenant and branch; an unknown HFR ID is answered with HTTP 200 and an alert, never another tenant's data"),
        iso("Branch admin", "an ABDM counter"),
        a11y("ABDM facility settings page"),
    ],
    "Proposed: one SlotSense ABDM client ID with one bridge callback URL (set by `PATCH /gateway/v3/bridge/url`), routing by `X-HIP-ID`. Verified: each hospital links our Bridge ID through HFR Software Linkage (NMC circular https://nmc.org.in/whats-new/download/950; HFR Pathways deck), and NHA's V3 wrapper routes gateway callbacks by `X-HIP-ID` (https://github.com/NHA-ABDM/ABDM-wrapper). Not verified: an official NHA statement that one client ID may serve many facilities in production, and whether the HFR Pathways rule that a facility links to a single HRP still applies in 2026 (a hospital already linked to another HMIS could be blocked); confirm with NHA before R2 planning (F8).",
))

S.append(story(
    "E08-S02", "Verify an existing ABHA by OTP during booking", CAREGIVER,
    "to link my or my family member's existing ABHA during WhatsApp booking by entering an OTP",
    "registration at the hospital is faster and our records match the national ID",
    "Must", "R2", 8, ["BE", "FE", "INT", "SEC", "QA"], ["E08-S01"], PLAN_HOSP,
    [
        ("a person in the picker and an ABHA number or address entered by the caregiver",
         "SlotSense requests an OTP from ABDM V3 and the caregiver enters it",
         "the OTP is RSA-encrypted with ABDM's public key before sending (the sandbox accepting it is the QA evidence for the padding), verified by ABDM, the returned profile's name, date of birth and sex are compared with the person, and on match the ABHA number and address are stored as verified identifiers (E07-S03)"),
        ("the ABDM profile's date of birth differs from the person's", "verification succeeds",
         "nothing is linked automatically; a review item is created and the caregiver is told the front desk will confirm"),
        ("a mobile-OTP login returns 3 ABHAs", "the caregiver continues",
         "they choose one from a picker showing masked ABHA numbers and names, never from typed text"),
        ("3 wrong OTPs", "a fourth is entered",
         "the attempt is refused and our own lock blocks new ABHA OTP requests for that person for 15 minutes (429 `otp_locked`, the P8-S03 policy); ABDM's own OTP limits apply on top, so when ABDM refuses a request the caregiver is told to retry later or use the counter; the OTP never appears in logs or traces"),
        ("ABDM times out after 10 s or returns 5xx", "the call is made",
         "the booking continues without ABHA, the caregiver is told ABHA can be linked at the counter, and the circuit breaker counts the failure"),
        ("a verification", "the audit log is read", audit("abdm.abha_verified", "with masked ABHA number")),
    ],
    "V3 sandbox base `https://abhasbx.abdm.gov.in/abha/api/v3/`; endpoints such as `/profile/login/verify/user` (research notes). Not verified: exact RSA padding (a developer report says RSA/ECB/OAEP with SHA-1); confirm with the NHA public key docs.",
))

S.append(story(
    "E08-S03", "Create an ABHA through ABDM V3 M1 without storing Aadhaar", "Patient",
    "to create an ABHA during registration with an Aadhaar OTP handled by NHA",
    "I get a national health ID without the hospital keeping my Aadhaar number",
    "Should", "R2", 8, ["BE", "FE", "INT", "SEC", "QA"], ["E08-S02"], PLAN_HOSP,
    [
        ("a patient aged 18 or over chooses Create ABHA",
         "the consent screen is shown",
         "it shows ABDM's `abha-enrollment` consent text version 1.4 in the patient's language, and enrolment starts only after the patient accepts"),
        ("the patient types their Aadhaar number",
         "it is submitted",
         "it is RSA-encrypted in the request handler and sent to ABDM, never written to the database, logs, traces, queues, analytics or Langfuse, and removed from memory after the call"),
        ("ABDM returns ABDM-1124 (six ABHA numbers already on this mobile)", "enrolment is attempted",
         "the patient is told in their language that this mobile already has the maximum of six ABHAs and is offered to link an existing one"),
        ("a patient under 18", "they choose Create ABHA",
         "the option is not offered, because child ABHA creation is limited to select government integrators"),
        ("enrolment succeeds", "the ABHA is returned",
         "the ABHA number and address are stored as verified identifiers and the patient sees the ABHA card download link from ABDM"),
        ("a security test sends an Aadhaar number through every channel", "storage and logs are scanned",
         "zero occurrences are found in Postgres, S3, CloudWatch, Langfuse or SQS dead-letter queues"),
    ],
    "F8: NHA, not SlotSense, performs the Aadhaar authentication. Functional test CRT_ABHA_102 covers the consent block (research notes).",
))

S.append(story(
    "E08-S04", "Answer Scan & Share inside ABDM's 30-second window", "Patient",
    "to scan the counter QR and get my token with my booking already filled in",
    "I skip the registration queue",
    "Must", "R2", 8, ["BE", "DB", "INT", "QA"], ["E08-S01"], PLAN_HOSP,
    [
        ("a patient with a booking today scans counter `OPD1`",
         "ABDM POSTs the profile to `/api/v3/hip/patient/share` with intent `PROFILE_SHARE`",
         "SlotSense returns HTTP 200 at once, matches the person by ABHA address or exact identifiers, and calls `on-share` with a token number and expiry pre-filled from the booking within 10 s of receipt at p99, measured in our gateway logs (ABDM's network time is not counted)"),
        ("a patient with no booking scans", "the profile arrives",
         "a walk-in token is issued for the counter's queue and the person is matched or created under E07 rules"),
        ("ABDM retries the same request ID", "it arrives",
         "the same token is returned and no second token is created"),
        ("the `on-share` call is not acknowledged with 202", "the reply is sent",
         "it is retried until 25 s after receipt, then logged as missed (ABDM-1007 risk) with an alert, and the counter staff see the patient in a `scan received` list (QA tests this with an ABDM stub that withholds the 202)"),
        ("a token is issued", "the patient has WhatsApp consent",
         "the queue position is sent as a utility template on WhatsApp"),
        ("the Scan & Share payload", "it is stored",
         "only abhaAddress, name, gender, year or full date of birth, phone and optional abhaNumber and address are kept, matching the ABDM fields, and the raw payload is not logged"),
    ],
    "30-second window and ABDM-1007 for late replies (research notes). Not verified: the window and ABDM's retry behaviour in the current V3 specification; the sandbox run in E08-S07 confirms them before go-live. The queue and token sequence are E13 (part c). Study: mean registration wait fell from 7.2 to 1.2 minutes (BMC HSR 2026), an association, not proof of cause.",
))

S.append(story(
    "E08-S05", "Upload referral letters, reports and insurance cards before the visit", "Patient",
    "to send my referral letter, old reports and insurance card on WhatsApp before I arrive",
    "the desk has them ready and I wait less at registration",
    "Should", "R2", 5, ["BE", "FE", "DB", "SEC", "QA"], [], PLAN_HOSP,
    [
        ("a patient with a booking sends a PDF and two photos on WhatsApp",
         "the assistant asks what they are and the patient picks `Referral letter`, `Old report` or `Insurance card` for each",
         "each file is stored in S3 with SSE-KMS under the tenant prefix, malware-scanned, linked to the person and visit, and listed on the check-in screen"),
        ("a file larger than 10 MB (our limit; a file WhatsApp itself refuses never reaches us) or of a type other than PDF, JPEG or PNG", "it is received",
         "it is refused with a message in the patient's language and not stored"),
        ("the malware scan flags a file", "the scan completes",
         "the file is quarantined, never shown to staff, and the patient is asked to send it again"),
        ("a file", "staff open it",
         "it opens through a pre-signed URL valid for 5 minutes, and each view is audited"),
        ("the assistant receives a document", "it replies",
         "it does not read, summarise or interpret the clinical content"),
    ],
    "Pre-registration uploads are in the BRD for F8. OCR and selfie KYC are deferred (kept-out list). Not verified: WhatsApp Cloud API media size limits for documents; confirm before fixing the 10 MB value.",
))

S.append(story(
    "E08-S06", "Keep registration working when ABDM is down", "Registration desk",
    "registration and booking to continue when ABDM is slow or down, with clear messages",
    "an outage in a national system never stops our OPD",
    "Must", "R2", 5, ["BE", "INT", "OPS", "QA"], ["E08-S02", "E08-S04"], PLAN_HOSP,
    [
        ("ABDM calls fail for 50% of requests over 60 s", "the circuit breaker evaluates",
         "it opens, ABHA options are hidden in chat with a `temporarily unavailable` note, and the counter shows a banner"),
        ("the breaker is open", "a registration happens",
         "it completes with name and date of birth, and an `abha_pending` flag lets staff link ABHA later"),
        ("ABDM error codes", "they are returned",
         "each is mapped to a stable problem code and a bilingual message, and unknown codes map to 503 `abdm_unavailable` with the raw code kept in logs only"),
        ("a deployment", "it runs in staging",
         "it points to the ABDM sandbox (`dev.abdm.gov.in`, `X-CM-ID: sbx`); production points to `apis.abdm.gov.in`, and a production tenant can never be configured with sandbox credentials"),
    ],
))

S.append(story(
    "E08-S07", "Pass ABDM functional testing with an empanelled agency", IMPL,
    "a complete M1 functional-test evidence pack and a passed test by an empanelled agency",
    "SlotSense AI can apply to leave the ABDM sandbox",
    "Must", "R2", 5, ["QA", "INT", "DOC"], ["E08-S02", "E08-S03", "E08-S04"], PLAN_HOSP,
    [
        ("the M1 test cases, including CRT_ABHA_102", "the internal dry run completes",
         "every case passes in the sandbox with screenshots, request IDs and timestamps captured in the evidence pack"),
        ("the empanelled agency runs the tests", "a case fails",
         "a defect is logged, fixed, retested internally, and the agency retest is booked; QA checks the defect record, the internal retest result and the booking in the evidence pack (a record check, not an automated test)"),
        ("the agency issues its report", "it is received",
         "the report is stored in the compliance evidence store with expiry and owner"),
        ("the start of R2 development", "the certification plan is made",
         "functional testing is scheduled so the total ABDM path (2 to 4 months) fits before R2 go-live, and the dated plan is filed in the evidence pack (a record check)"),
    ],
    "Go-live steps: functional testing by an empanelled agency, NHA review and demo, WASA, sandbox exit form, Health Tech Committee demo, production credentials (research notes). Not verified: current empanelled agency list and fees.",
))

S.append(story(
    "E08-S08", "Pass the WASA security audit", IMPL,
    "a web application security assessment of the ABDM-facing system by a CERT-In empanelled firm and a Safe to Host certificate",
    "we meet ABDM's go-live security requirement",
    "Must", "R2", 5, ["SEC", "QA", "OPS", "DOC"], ["E08-S07"], PLAN_HOSP,
    [
        ("the audit scope (patient web app, gateway, ABDM callbacks, staff screens that show ABHA)",
         "it is agreed with the firm",
         "scope, environments and test accounts are documented, and the test environment holds synthetic data only"),
        ("the audit reports findings", "they are triaged",
         "all critical and high findings are fixed and retested before the certificate is issued, shown by the firm's retest report in the evidence pack (a record check)"),
        ("a Safe to Host certificate", "it is issued",
         "it is stored with its date in the evidence pack, and a renewal reminder exists for 12 months after the issue date or any major change to the audited scope (a record check)"),
        ("a major change to ABDM-facing code after certification", "it is merged",
         "the release checklist asks whether a WASA re-test is needed and records the answer"),
    ],
    "WASA by a CERT-In empanelled agency (F8). Not verified: whether STQC reports are still accepted (one source says not); confirm with NHA.",
))

S.append(story(
    "E08-S09", "Complete sandbox exit and the NHA demo", IMPL,
    "the sandbox exit form filed and the NHA Health Tech Committee demo passed",
    "we receive production ABDM credentials",
    "Must", "R2", 3, ["OPS", "SEC", "DOC"], ["E08-S07", "E08-S08"], PLAN_HOSP,
    [
        ("the functional test report and Safe to Host certificate", "the exit form is prepared",
         "it includes both documents, the GSTIN and a signed undertaking, and the courier tracking ID is recorded; QA checks the filed copy in the evidence pack (a record check)"),
        ("the Health Tech Committee demo", "it is scheduled",
         "a scripted demo in the sandbox covers verify, create, Scan & Share and error handling, and the script and a dated rehearsal record are in the evidence pack (a record check)"),
        ("production client ID and secret arrive by email", "they are received",
         "they are stored in the vault, the email is deleted from shared inboxes, and the first production call is a read-only health check"),
    ],
))

S.append(story(
    "E08-S10", "Count ABHA verifications for reports", "Quality and NABH coordinator",
    "monthly counts of ABHA verifications, creations and Scan & Share tokens per branch",
    "we can report ABDM adoption without being billed for it",
    "Should", "R2", 2, ["BE", "FE", "QA"], ["E08-S02", "E08-S04"], PLAN_HOSP,
    [
        ("ABHA events in a month", "the report opens",
         "it shows counts per branch and type (verified, created, Scan & Share, failed) with no names or ABHA numbers"),
        ("the E05 ledger", "ABHA events are recorded",
         "they are written as non-billable count events and never appear on an invoice"),
        iso("Quality and NABH coordinator", "ABHA counts"),
    ],
))

S.append(story(
    "E08-S11", "Block Aadhaar numbers everywhere in the platform", "Data protection officer (DPO)",
    "every text path checked for Aadhaar numbers and masked before storage, logs, traces and LLM prompts",
    "we never hold Aadhaar numbers, as the Aadhaar Act requires",
    "Must", "R2", 3, ["BE", "AI", "SEC", "QA"], [], PLAN_HOSP,
    [
        ("Presidio with the `IN_AADHAAR` recogniser enabled (it is off by default) and a Verhoeff check",
         "a patient types an Aadhaar number in chat",
         "it is replaced with `[AADHAAR]` before the message is stored, logged, sent to Langfuse or included in any prompt"),
        ("a staff member pastes an Aadhaar number into a notes field", "they save",
         "it is masked and the staff member is told why"),
        ("a weekly scan job", "it runs over Postgres text columns, S3 text objects and CloudWatch logs",
         "any hit raises a P1 incident to the DPO with location only, not the number"),
        ("the recogniser", "the eval set of 200 synthetic Aadhaar-like and non-Aadhaar 12-digit numbers runs in CI",
         "recall is 100% and false positives are under 2%"),
    ],
    "Presidio India recognisers are off by default and there is no ABHA recogniser (brief section 11); custom ABHA and UHID recognisers are P6 work. Aadhaar Act s.8A(4) and s.29.",
))

EPIC = {
    "id": "E08",
    "feature": "F8",
    "title": "Identity check 2: ABHA verification, pre-registration and Scan & Share",
    "group": "Patient identity",
    "goal": "Verify or create ABHA through ABDM V3 M1 during booking, store ABHA as a verified identifier, accept pre-registration documents on WhatsApp, answer Scan & Share within ABDM's 30-second window with a booking-filled token, and never store Aadhaar; with the certification path (functional tests, WASA, NHA demo) planned as stories.",
    "pain": "Registration queues: a time-motion study of 1,565 patients in eight public hospitals found Scan & Share associated with mean registration wait falling from 7.2 to 1.2 minutes (BMC HSR 2026); no private-hospital data exists; new PM-JAY empanelment reportedly requires an ABDM-enabled HMIS from 1 March 2026 (F8).",
    "in_scope": [
        "HFR ID per branch and counter QR codes",
        "ABHA verify by OTP and ABHA creation via V3 M1",
        "Scan & Share token reply and WhatsApp queue position",
        "Pre-registration document uploads on WhatsApp",
        "ABDM outage handling",
        "Functional testing, WASA, sandbox exit and NHA demo",
        "Verification counts for reports",
        "Platform-wide Aadhaar masking",
    ],
    "out_of_scope": [
        "ABDM M2 and M3 (health records linking and fetch)",
        "Aadhaar e-KYC or storing Aadhaar",
        "Aadhaar-app offline QR or face check",
        "OCR and selfie KYC",
        "Child ABHA creation",
    ],
    "plans": "Hospital and Hospital chain",
    "metered": "Nothing billed; verifications counted for reports",
    "tenant_settings": "HFR ID per branch and counter QR codes",
    "release": "R2",
    "priority": "Must",
    "depends_on": ["P2", "P4", "P6", "P7", "P8", "E01", "E02", "E03", "E05", "E06", "E07", "E13"],
    "compliance": [
        "ABDM V3 M1 APIs and go-live process (functional test, WASA, NHA demo)",
        "Aadhaar Act s.8A(4) and s.29",
        "DPDP Act 2023 consent and data minimisation",
        "NABH 6th ed. AAC.2.b (unique ID at registration)",
    ],
    "nfrs": [],
    "success_metrics": [
        "Scan & Share `on-share` sent within 10 s of receipt for 99% of requests",
        "Zero Aadhaar numbers found by the weekly scan",
        "ABDM production credentials received before R2 go-live (certification path 2 to 4 months)",
        "Registration wait measured at pilot counters before and after (no private-hospital baseline exists)",
    ],
    "risks": [
        "Not verified: whether the one-facility-one-HRP limit still applies in 2026, and an official NHA statement on one client ID for many facilities in production",
        "Certification delays (vendors report 8 to 16 weeks); mitigation: start functional testing early in R2",
        "ABDM outages; mitigation: E08-S06 fallback, registration never blocked",
        "Not verified: DHIS incentive status after September 2026",
    ],
    "stories": S,
}
