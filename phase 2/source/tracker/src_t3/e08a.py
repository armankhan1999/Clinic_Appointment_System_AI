"""E08 ABHA, Scan & Share and ABDM certification, stories S01-S05."""

from common import A11Y, A11Y_TEST, AUDIT, BEE, FEE, INTE, PG, UI, XT, T, story

S01 = story(
    "E08-S01",
    T(
        "DB",
        "Constrain counter ids and freeze them once QR codes are issued",
        "As data LLD 3.5 specifies, give `abdm_counters` `ck_abdm_counters_code` (`code ~ '^[A-Za-z0-9]{1,20}$'`), "
        "`qr_issued_at`, `retired_at` with `ck_abdm_counters_retired` and the `retired` status (revision 0013 if it has "
        "not shipped, otherwise the next free revision), and add a trigger that refuses an update of `code` once `qr_issued_at` is set (retire and create a "
        "new counter instead). Reversible. "
        "Done when: E08-S01-AC2 and AC3 are enforced by the database, covered by `test_migrations.py`.",
        2,
        [1, 2, 3],
        ["E06-S01-T01"],
    ),
    T(
        "BE",
        "Manage counters per branch and produce the Scan & Share QR payload",
        "Add `apps/backend/src/clinic/patients/app/abdm_counters.py` and serve `GET` and "
        "`POST /api/v1/branches/{branch_id}/abdm-counters` and `POST .../{counter_id}/retire` (Branch admin and IT "
        "roles): the branch must have an HFR ID (E01-S01); counter ids of 1-20 letters or digits, else a field error; a "
        "rename after QR issue returns 409 `CONFLICT` with the retire-and-create advice; the QR payload is "
        "`share-profile?hip-id=<HFR ID>&counter-id=<counter>`, rendered as a printable SVG (a QR library is a new "
        "dependency needing approval). Audit action `abdm.counter.changed`. " + XT + " "
        "Done when: E08-S01-AC1, AC2, AC3 and AC5 pass `apps/backend/tests/integration/test_abdm_counters.py`.",
        6,
        [1, 2, 3, 5],
        ["T01", "E01-S01-T01", "P3-S05-T02", "P2-S10-T02"],
    ),
    T(
        "INT",
        "Route ABDM callbacks by `X-HIP-ID` and answer unknown facilities with 200 and an alert",
        "In the gateway (`apps/backend/src/clinic/patients/api/abdm_webhooks.py`) resolve the tenant and branch for "
        "every ABDM callback from `X-HIP-ID` through a platform route keyed by HFR ID (`platform.channel_routes`, route "
        "kind `abdm_hip` if section 3.2 lacks it), never from the body; an unknown HFR ID gets HTTP 200, stores nothing "
        "about the sender, increments `abdm_unrouted` and alerts. Register the bridge URL once per environment with "
        "`PATCH /gateway/v3/bridge/url` (BE-26). "
        "Done when: E08-S01-AC4 passes `apps/backend/tests/integration/test_abdm_routing.py`.",
        6,
        [4],
        ["T02", "P2-S03-T01", "P4-S04-T02"],
    ),
    T(
        "FE",
        "Wire counter management and QR download calls",
        "Add the counter queries and mutations to `apps/web/features/settings/branches/abdm-api.ts` with field-error "
        "and 409 mapping. "
        "Done when: Vitest covers E08-S01-AC2 and AC3 mapping.",
        2,
        [2, 3],
        ["T02"],
        FEE,
    ),
    T(
        "FE",
        "Build the ABDM facility settings with counters and printable QR codes",
        "On `apps/web/app/(staff)/settings/branches/[branchId]/page.tsx` add `abdm-counters.tsx`: HFR ID shown, add and "
        f"retire counters, a printable QR sheet per counter; {A11Y}. "
        "Done when: E08-S01-AC1, AC2, AC3 and AC6 are met on desktop and tablet projects.",
        6,
        [1, 2, 3, 6],
        ["T04"],
        UI,
    ),
    T(
        "SEC",
        "Review facility binding and counter isolation",
        "Review that the tenant comes only from `X-HIP-ID` routing, unknown facilities leak nothing, and counters are "
        "tenant-isolated. Verifies CTL-30 and CTL-34. "
        "Done when: E08-S01-AC4 and AC5 are confirmed with no open high finding.",
        3,
        [4, 5],
        ["T03"],
    ),
    T(
        "DOC",
        "Document counters, the QR format and the HFR onboarding step",
        "Add the counter endpoints and QR format to `docs/api/staff-api.md`, and the HFR software-linkage step for each "
        "branch to the onboarding checklist guide `docs/operations/onboarding.md`. "
        "Done when: the documents cover E08-S01-AC1 to AC4.",
        1,
        [1, 2, 3, 4],
        ["T03"],
        INTE,
    ),
    T(
        "QA",
        "Automate counter and routing criteria",
        f"Integration tests ({PG}): two counters with correct QR payloads (AC1); invalid ids refused (AC2); rename "
        "after issue refused (AC3); unknown HFR ID gets 200 and an alert with nothing stored (AC4); cross-tenant case "
        f"(AC5). Playwright `apps/web/tests/e2e/abdm-counters.spec.ts` with {A11Y_TEST} (AC6). "
        "Done when: E08-S01-AC1 to AC6 pass.",
        8,
        [1, 2, 3, 4, 5, 6],
        ["T03", "T05"],
    ),
)

S02 = story(
    "E08-S02",
    T(
        "INT",
        "Build the ABDM V3 client for ABHA verification by OTP",
        "Add `apps/backend/src/clinic/patients/infra/abdm/client.py`: gateway session by client credentials with "
        "`X-CM-ID`, token cached in Valkey with a single-flight refresh and never logged; a fresh `REQUEST-ID` per call "
        "stored in `abdm_transactions`; OTP request and verify for ABHA number, ABHA address or mobile, and the "
        "mobile-login path that returns several ABHAs (endpoint bodies Not verified: read the sandbox specification "
        "first); OTPs RSA-encrypted with ABDM's public key using the padding set in `ABDM_RSA_OAEP_HASH` (the "
        "sandbox accepting the encrypted OTP is the QA evidence for the padding); `CallPolicy` `abdm.otp_verify` with a 10 s timeout and no automatic retry; "
        "failures count toward the per-environment breaker. "
        "Done when: E08-S02-AC1, AC3, AC4 and AC5 pass client tests against a recorded sandbox double.",
        12,
        [1, 3, 4, 5],
        ["E08-S01-T03", "P4-S05-T02"],
    ),
    T(
        "BE",
        "Verify and link ABHA to a person, with mismatch review, attempt lock and outage fallback",
        "Add `apps/backend/src/clinic/patients/app/abha.py` and serve staff `POST /api/v1/persons/{person_id}/abha/otp` "
        "and `.../otp/{txn_id}/verify`, and patient `POST /api/patient/v1/abha/verifications` and "
        "`.../{txn_id}/confirm` (LLD 7.3, 7.4; entitlement F8). On success compare the profile's name (phonetic, E07 "
        "scorer), full date of birth and sex with the person: a match stores ABHA number and address through "
        "`Identifiers.add` (`verified_via` `abdm_otp`), writes `identity_verifications` (method `abha_otp`), sets "
        "`abha_status` `linked` and emits `abha.linked`; a mismatch links nothing and opens a `merge_candidates` review "
        "item with the front-desk message. Several ABHAs are chosen by tap from masked numbers and names. After 3 wrong "
        "OTPs a fourth is refused and our own lock blocks new ABHA OTP requests for that person for 15 minutes (429 "
        "`OTP_LOCKED`, the P8-S03 policy); when ABDM's own OTP limits refuse a request the caregiver is told to retry "
        "later or use the counter. A timeout or 5xx lets booking continue without ABHA "
        "with `abha_status` `pending` and the counter message. Audit action `abdm.abha_verified` with the masked ABHA "
        "number. " + AUDIT + " OTPs never reach logs or traces. "
        "Done when: E08-S02-AC1 to AC6 pass `apps/backend/tests/integration/test_abha_verify.py`.",
        8,
        [1, 2, 3, 4, 5, 6],
        ["T01", "E07-S03-T02", "E07-S05-T02", "P8-S03-T02"],
    ),
    T(
        "INT",
        "Add the `abha_verify` WhatsApp Flow with OTP kept out of chat and the inbox",
        "Add `apps/backend/src/clinic/channels/infra/whatsapp/flows/abha_verify.json` (ABHA number or address, OTP "
        "screen, masked multi-ABHA picker) and its data-exchange handler calling `Abha` with the person from the "
        "session's picker choice; the OTP field is stripped before anything is written to `webhook_inbox` or "
        "`messages`; the assistant only starts the Flow (`start_flow`) and never sees the OTP. "
        "Done when: E08-S02-AC1, AC3 and AC4 pass Flow handler tests with encrypted fixtures and a check that no "
        "stored row holds the OTP.",
        6,
        [1, 3, 4],
        ["T02", "E03-S03-T01"],
    ),
    T(
        "FE",
        "Wire ABHA verification calls in the patient app and the registration desk",
        "Regenerate clients; add mutations in `apps/patient/features/abha/api.ts` and "
        "`apps/web/features/registration/abha-api.ts` with `Idempotency-Key`, `OTP_INVALID`, `OTP_EXPIRED`, "
        "429 `OTP_LOCKED` (15-minute wait, P8-S03 policy), ABDM refusals (retry later or use the counter) and "
        "`ABDM_UNAVAILABLE` mapping. "
        "Done when: Vitest covers E08-S02-AC4 and AC5 mapping.",
        3,
        [4, 5],
        ["T02"],
        FEE,
    ),
    T(
        "FE",
        "Build ABHA verification on patient `/abha` and the `/registration` desk",
        "Build `apps/patient/app/[lang]/abha/page.tsx` and `apps/web/features/registration/abha-verify.tsx`: enter ABHA "
        "number or address, OTP with `autocomplete=\"one-time-code\"`, masked multi-ABHA picker, the front-desk message "
        f"on mismatch, and `ABHA can be linked at the counter` when ABDM is down; {A11Y}. "
        "Done when: E08-S02-AC1 to AC5 are visible on patient phone and staff desktop projects.",
        8,
        [1, 2, 3, 4, 5],
        ["T04"],
        UI,
    ),
    T(
        "SEC",
        "Review ABHA verification for OTP handling, linking rules and audit",
        "Review OTP encryption and that OTPs never appear in logs, traces, inbox or messages; that linking needs the "
        "three-field match; attempt limits; masked ABHA in audit. Verifies CTL-13, CTL-34, CTL-45 and CTL-46. "
        "Done when: E08-S02-AC1, AC4 and AC6 are confirmed with no open high finding.",
        4,
        [1, 4, 6],
        ["T02", "T03"],
    ),
    T(
        "DOC",
        "Document ABHA verification endpoints and ABDM environment variables",
        "Add the ABHA verification endpoints to `docs/api/staff-api.md` and `docs/api/patient-api.md`, and "
        "`ABDM_ENV`, `ABDM_GATEWAY_BASE_URL`, `ABDM_ABHA_BASE_URL`, `ABDM_CLIENT_ID`, `ABDM_CLIENT_SECRET`, "
        "`ABDM_CM_ID` and `ABDM_RSA_OAEP_HASH` to `apps/backend/.env.example` (names from LLD 11.2). "
        "Done when: the documents cover E08-S02-AC1 and AC5.",
        2,
        [1, 5],
        ["T02"],
        INTE,
    ),
    T(
        "QA",
        "Automate ABHA verification criteria against a sandbox double and a sandbox run",
        f"Integration tests ({PG}) with the ABDM double at the client boundary: match links verified identifiers (AC1); "
        "DOB mismatch opens a review item and links nothing (AC2); three ABHAs chosen by tap only (AC3); fourth OTP "
        "refused, new ABHA OTP requests for that person blocked for 15 minutes with 429 `OTP_LOCKED`, an ABDM refusal "
        "shown as retry later or counter, and a log and trace scan showing no OTP (AC4); 10 s timeout and 5xx continue "
        "the booking and count toward the breaker (AC5); audit content (AC6). A live test in "
        "`apps/backend/tests/live/test_abdm_sandbox.py` repeats AC1 and AC4 in the ABDM sandbox; the sandbox accepting "
        "the RSA-encrypted OTP is recorded as the padding evidence. Playwright on `/abha`. "
        "Done when: E08-S02-AC1 to AC6 pass.",
        12,
        [1, 2, 3, 4, 5, 6],
        ["T03", "T05"],
    ),
)

S03 = story(
    "E08-S03",
    T(
        "INT",
        "Add ABHA enrolment by Aadhaar OTP to the ABDM client, synchronous and unqueued",
        "Extend `apps/backend/src/clinic/patients/infra/abdm/client.py` with the M1 enrolment calls (endpoint names "
        "Not verified until the sandbox specification is read): fetch and show the `abha-enrollment` consent text "
        "version 1.4, RSA-encrypt the Aadhaar number inside the request handler and send it at once, never through a "
        "queue, inbox, idempotency record, checkpoint or dead-letter queue; map ABDM-1124 to `ABHA_MOBILE_LIMIT`; "
        "return the ABHA number, address and ABDM's card download link. "
        "Done when: E08-S03-AC2, AC3 and AC5 pass client tests with a recorded sandbox double.",
        8,
        [2, 3, 5],
        ["E08-S02-T01"],
    ),
    T(
        "BE",
        "Serve ABHA creation for adults after consent, holding the Aadhaar number only for the call",
        "Serve `POST /api/v1/abha/enrolments` and `.../{txn_id}/verify` and the patient equivalents (LLD 7.3, 7.4): "
        "offered only to persons 18 or over, else `ABHA_NOT_ELIGIBLE` and the option is hidden; enrolment starts only "
        "after the consent text is accepted, recorded in `consent_records` (purpose `abdm_linking`, notice version); "
        "the request model holds the Aadhaar number as a secret type excluded from logging, error bodies and the "
        "idempotency store, cleared after the call; success stores ABHA number and address as verified identifiers "
        "and returns the card link. Audit action `abdm.abha_created` with masked ABHA only. "
        "Done when: E08-S03-AC1 to AC5 pass `apps/backend/tests/integration/test_abha_create.py`.",
        8,
        [1, 2, 3, 4, 5],
        ["T01", "E02-S02-T03"],
    ),
    T(
        "FE",
        "Wire ABHA creation calls without keeping the Aadhaar number in client state",
        "Add enrolment mutations to `apps/patient/features/abha/api.ts` and the desk client: the Aadhaar value is sent "
        "once and dropped from form state, never put in storage, query caches or URLs; map `ABHA_MOBILE_LIMIT` and "
        "`ABHA_NOT_ELIGIBLE`. "
        "Done when: Vitest covers E08-S03-AC2, AC3 and AC4 handling.",
        3,
        [2, 3, 4],
        ["T02"],
        FEE,
    ),
    T(
        "FE",
        "Build the Create ABHA flow with ABDM's consent screen",
        "Build `apps/patient/features/abha/create-abha.tsx` and the desk equivalent: consent text in the patient's "
        "language, Aadhaar field (`inputmode=\"numeric\"`, `autocomplete=\"off\"`), OTP, ABHA address choice, the "
        "six-ABHA message with an offer to link an existing one, the card link, and no Create option for under-18 "
        f"persons; {A11Y}. "
        "Done when: E08-S03-AC1, AC3, AC4 and AC5 are met on phone and desktop projects.",
        8,
        [1, 3, 4, 5],
        ["T03"],
        UI,
    ),
    T(
        "SEC",
        "Run the Aadhaar leakage test across every store after enrolment",
        "Design and run the leakage test: send marked synthetic Aadhaar numbers through chat, Flow, patient web, desk "
        "and voice-free API paths, then scan Postgres text columns, S3 objects, CloudWatch logs, Langfuse traces and "
        "SQS dead-letter queues with the `aadhaar.scan` logic (E08-S11). Verifies CTL-34, CTL-45 and CTL-46 "
        "(Aadhaar Act s.8A(4), s.29). "
        "Done when: E08-S03-AC2 and AC6 show zero occurrences in the staging report.",
        6,
        [2, 6],
        ["T02", "E08-S11-T03"],
    ),
    T(
        "DOC",
        "Document ABHA creation endpoints and the Aadhaar handling rule",
        "Add the enrolment endpoints, eligibility, consent and the never-stored Aadhaar rule to "
        "`docs/api/staff-api.md` and `docs/api/patient-api.md`. "
        "Done when: the documents cover E08-S03-AC1 to AC5.",
        1,
        [1, 2, 3, 4, 5],
        ["T02"],
        BEE,
    ),
    T(
        "QA",
        "Automate ABHA creation criteria including the cross-store Aadhaar scan",
        f"Integration tests ({PG}) with the ABDM double: consent shown and required (AC1); the Aadhaar number absent "
        "from database, logs, traces, queues and idempotency rows after the call (AC2); ABDM-1124 message and link "
        "offer (AC3); under-18 option hidden and refused (AC4); identifiers and card link (AC5); the leakage scan as a "
        "CI job that seeds marked numbers and fails on any hit (AC6). Playwright on the create flow. "
        "Done when: E08-S03-AC1 to AC6 pass.",
        8,
        [1, 2, 3, 4, 5, 6],
        ["T02", "T04", "T05"],
    ),
)

S04 = story(
    "E08-S04",
    T(
        "DB",
        "Track the queue token and the on-share delivery on Scan & Share rows",
        "As data LLD 3.5 specifies, add to `scan_share_tokens` (revision 0013 if it has not shipped, otherwise the next "
        "free revision): `queue_token_id` (composite foreign key to `queue_tokens`, added NOT VALID and validated once "
        "revision 0017 exists), `received_at`, `on_share_status` (`pending`, `acknowledged`, `missed`) and "
        "`on_share_attempts`; `uq_scan_share_tokens_txn` keeps one token per ABDM request. Reversible. "
        "Done when: E08-S04-AC1, AC3 and AC4 are storable, covered by `test_migrations.py`.",
        2,
        [1, 3, 4],
        ["E06-S01-T01", "E13-S01-T01"],
    ),
    T(
        "INT",
        "Accept the share callback fast and send `on-share` within the window",
        "Serve `POST /v1/abdm/api/v3/hip/patient/share` on the gateway: verify the callback token against the "
        "gateway's published keys (mechanism Not verified: confirm in the sandbox), resolve the branch by `X-HIP-ID`, "
        "write `webhook_inbox` keyed by `REQUEST-ID`, answer 200 at once and enqueue on `inbox-integration` ahead of "
        "other work. The `on-share` sender calls `POST /api/hiecm/patient-share/v3/on-share` with token number and "
        "expiry, expects 202, retries until 25 s after receipt, then marks `missed`, logs the ABDM-1007 risk and "
        "alerts. The raw payload is never logged and the inbox body is purged after processing. "
        "Done when: E08-S04-AC1, AC3, AC4 and AC6 pass `apps/backend/tests/integration/test_scan_share.py` with the "
        "ABDM double.",
        8,
        [1, 3, 4, 6],
        ["T01", "E08-S01-T03", "P4-S04-T02"],
    ),
    T(
        "BE",
        "Match the shared profile, issue a booked or walk-in token, and notify the patient",
        "Add `apps/backend/src/clinic/patients/app/scan_share.py`: keep only abhaAddress, name, gender, year or full "
        "date of birth, phone, and optional abhaNumber and address, encrypted in `profile_ct`; match the person by ABHA "
        "address (blind index) or exact identifiers under E07 rules, or register one; a booking today at that branch "
        "gets its token through `scheduling.contracts.Queue.check_in` (E13-S01-T03) with an expiry, otherwise a walk-in token for "
        "the counter's queue; a repeated `REQUEST-ID` returns the same token; emits `scan_share.received` for the "
        "counter's `scan received` list; with WhatsApp consent the queue position goes as a utility template. Serves "
        "`GET /api/v1/scan-share/tokens` and `POST /api/v1/scan-share/tokens/{token_id}/register` (LLD 7.3). "
        "Done when: E08-S04-AC1 (10 s from receipt at p99, measured from gateway log timestamps, ABDM's network time "
        "not counted, in `apps/backend/tests/perf/test_scan_share.py`), AC2, AC3, AC5 "
        "and AC6 pass `test_scan_share.py`.",
        8,
        [1, 2, 3, 5, 6],
        ["T02", "E07-S04-T01", "E13-S01-T03", "P4-S07-T01"],
    ),
    T(
        "FE",
        "Subscribe the registration desk to Scan & Share arrivals",
        "Add the `scan_share.received` SSE handling (topic `queue:<branch>`) and the arrivals query to "
        "`apps/web/features/registration/scan-share-api.ts`, with 30-second polling fallback. "
        "Done when: Vitest covers the E08-S04-AC4 refresh path.",
        2,
        [4],
        ["T03"],
        FEE,
    ),
    T(
        "FE",
        "Show `scan received` arrivals at the counter",
        "Add `apps/web/features/registration/scan-share-list.tsx` on `/registration`: arrivals with token, match state "
        f"and a register action, including missed on-share replies; {A11Y}. "
        "Done when: E08-S04-AC2 and AC4 are usable by the Registration desk.",
        6,
        [2, 4],
        ["T04"],
        UI,
    ),
    T(
        "SEC",
        "Review the Scan & Share callback for authenticity, isolation and minimisation",
        "Review callback verification, facility routing, replay protection by `REQUEST-ID`, stored fields and the "
        "purge of raw payloads. Verifies CTL-28, CTL-30, CTL-34 and CTL-42. "
        "Done when: E08-S04-AC3 and AC6 are confirmed with no open high finding.",
        4,
        [3, 6],
        ["T02", "T03"],
    ),
    T(
        "DOC",
        "Write the Scan & Share runbook for missed replies",
        "Add to `docs/operations/runbook.md`: the ABDM-1007 alert, how counter staff register a `scan received` patient, "
        "and how to read `abdm_transactions` timings. "
        "Done when: the runbook covers E08-S04-AC4.",
        1,
        [4],
        ["T02"],
        INTE,
    ),
    T(
        "QA",
        "Automate Scan & Share criteria including the 10 s p99 budget",
        f"Integration tests ({PG}) with the ABDM double: booked patient token pre-filled and `on-share` within 10 s of "
        "receipt at p99 under load, measured from our gateway log timestamps (AC1); walk-in token and E07 matching "
        "(AC2); repeated `REQUEST-ID` returns the same token (AC3); an ABDM stub that withholds the 202 shows retries "
        "until 25 s, then missed, alerted and listed (AC4); WhatsApp queue position with consent "
        "(AC5); stored fields only and a log scan with no payload (AC6). Playwright for the counter list. "
        "Done when: E08-S04-AC1 to AC6 pass.",
        12,
        [1, 2, 3, 4, 5, 6],
        ["T03", "T05"],
    ),
)

S05 = story(
    "E08-S05",
    T(
        "DB",
        "Link uploaded documents to the visit",
        "Add `documents.appointment_id` (data LLD 3.10; composite foreign key to `appointments`, index leading with `tenant_id`) "
        "to the `documents` table that E15-S01-T01 creates, in "
        "revision 0024 if it has not shipped, otherwise the next free revision; `documents` already has `kind` "
        "(`referral_letter`, `previous_report`, `insurance_card`), `source` `patient_upload` and `scan_status`. "
        "Reversible. "
        "Done when: E08-S05-AC1 links are storable, covered by `test_migrations.py`.",
        2,
        [1],
        ["E06-S01-T01", "E15-S01-T01"],
    ),
    T(
        "INT",
        "Download WhatsApp media into quarantine with type and size checks",
        "In `apps/backend/src/clinic/channels/infra/whatsapp/media.py`: for an inbound document or image, fetch the "
        "media from Meta with the business token, refuse anything over our 10 MB limit or not PDF, JPEG or PNG by "
        "magic bytes (a file WhatsApp itself refuses never reaches us), and store accepted files in the tenant's S3 quarantine "
        "prefix with SSE-KMS; refusals reply in the patient's language and store nothing. "
        "Done when: E08-S05-AC1 and AC2 pass adapter tests with sample media.",
        6,
        [1, 2],
        ["E03-S02-T03"],
    ),
    T(
        "BE",
        "Classify, scan and link pre-visit documents and serve them to the check-in screen",
        "Add `apps/backend/src/clinic/care/app/pre_visit_documents.py`: the patient picks `Referral letter`, `Old "
        "report` or `Insurance card` by button; after the malware scan a clean file moves to its final key and a "
        "`documents` row links it to the person and the next appointment; an infected file stays quarantined (row kept "
        "as evidence), is never listed, and the patient is asked to send it again. Serve "
        "`GET /api/v1/appointments/{appointment_id}/documents` and `POST /api/v1/documents/{document_id}/url` (presigned "
        "GET valid 5 minutes, each view audited as `document.viewed`). " + AUDIT + " "
        "Done when: E08-S05-AC1, AC3 and AC4 pass `apps/backend/tests/integration/test_pre_visit_documents.py`.",
        6,
        [1, 3, 4],
        ["T01", "T02"],
    ),
    T(
        "AI",
        "Route document messages to code so the assistant never reads clinical content",
        "In the assistant input guard (`apps/backend/src/clinic/assistant/guards/`) route inbound media to the "
        "deterministic document-type buttons and acknowledgement text; the file and any caption are never passed to a "
        "model, summarised or interpreted; add a topology test that no path from a media message reaches a model node. "
        "Done when: E08-S05-AC5 passes the graph topology test and an evaluation case with a document message.",
        3,
        [5],
        ["T03", "E10-S02-T04"],
    ),
    T(
        "FE",
        "Wire the document list and view-URL calls for the check-in screen",
        "Add queries to `apps/web/features/today/documents-api.ts` for the appointment's documents and the presigned URL "
        "request, opening the URL only on demand. "
        "Done when: Vitest covers E08-S05-AC4 request handling.",
        2,
        [4],
        ["T03"],
        FEE,
    ),
    T(
        "FE",
        "List pre-visit documents on the check-in screen",
        "Add `apps/web/features/today/pre-visit-documents.tsx` to the check-in panel: type, received time and an open "
        f"action; quarantined files never appear; {A11Y}. "
        "Done when: E08-S05-AC1 and AC4 are usable by the Front-desk executive.",
        6,
        [1, 4],
        ["T05"],
        UI,
    ),
    T(
        "SEC",
        "Review the pre-visit upload pipeline and document access",
        "Review type and size checks, quarantine and scan, tenant-prefixed keys, 5-minute presigned URLs, per-view "
        "audit, and that no file content reaches a model. Verifies CTL-42, CTL-55 and CTL-56. "
        "Done when: E08-S05-AC1, AC3, AC4 and AC5 are confirmed with no open high finding.",
        4,
        [1, 3, 4, 5],
        ["T03", "T04"],
    ),
    T(
        "DOC",
        "Document the document list and view-URL endpoints",
        "Add both endpoints to `docs/api/staff-api.md` with the 5-minute URL rule. "
        "Done when: the guide covers E08-S05-AC4.",
        1,
        [4],
        ["T03"],
        BEE,
    ),
    T(
        "QA",
        "Automate pre-visit upload criteria",
        f"Integration tests ({PG}) with a fake Meta media endpoint and a test malware signature: a PDF and two photos "
        "stored, scanned and listed (AC1); an 11 MB file and a DOCX refused (AC2); an infected file quarantined and the "
        "patient asked again (AC3); 5-minute URL and audited view (AC4); no model call for document messages (AC5). "
        "Done when: E08-S05-AC1 to AC5 pass.",
        8,
        [1, 2, 3, 4, 5],
        ["T03", "T04", "T06"],
    ),
)

TASKS = S01 + S02 + S03 + S04 + S05
