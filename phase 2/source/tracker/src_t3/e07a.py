"""E07 two identifiers and duplicate-record guard, stories S01-S05."""

from common import A11Y, A11Y_R1STAFF, A11Y_TEST_EN, AUDIT, BEE, FEE, PG, UI, XT, T, story

S01 = story(
    "E07-S01",
    T(
        "BE",
        "Require a full date of birth before any booking is confirmed and parse dates with read-back",
        "Add `apps/backend/src/clinic/patients/domain/dob.py`: parse `12/01/56`, `12-1-1956` and similar as day, month, "
        "year (Indian order), return the normalised date (`12 Jan 1956`) and a `needs_readback` flag; a two-digit "
        "year is never stored unless the read-back is confirmed. In `apps/backend/src/clinic/scheduling/app/booking.py` "
        "`book(hold, person, identifiers_confirmed)` refuses with 409 `IDENTIFIERS_REQUIRED` while the person has no "
        "`date_of_birth` (migrated Phase 1 persons) or the confirmation flag is missing, so no channel can confirm a "
        "booking without both identifiers. "
        "Done when: E07-S01-AC1 and AC4 pass `apps/backend/tests/unit/test_dob_parsing.py` and "
        "`apps/backend/tests/integration/test_two_identifiers.py`.",
        6,
        [1, 4],
        ["E06-S01-T03"],
    ),
    T(
        "BE",
        "Gate check-in on a two-identifier confirmation and record each confirmation",
        "Serve `POST /api/v1/appointments/{appointment_id}/arrive` (LLD 7.3, every plan) in R1 with a required "
        "`identifiers_confirmed: true` and the method (`desk_visual`, `read_back`); without it the API returns 409 "
        "`IDENTIFIERS_REQUIRED` and writes nothing. In R2, E13-S01-T03 adds OPD tokens to this same route and keeps the "
        "409 gate. Every confirmation (desk check-in, chat Confirm tap "
        "after the summary, Flow submit) writes an `identity_verifications` row (method `name_dob_match`, outcome, "
        "performed_by) and audit action `identity.identifiers_confirmed` with channel and method. " + AUDIT + " "
        "Done when: E07-S01-AC3 and AC5 pass `test_two_identifiers.py`.",
        6,
        [3, 5],
        ["T01", "P3-S05-T02"],
    ),
    T(
        "AI",
        "Collect a missing date of birth by form and show both identifiers before Confirm",
        "In `apps/backend/src/clinic/assistant/graph/subgraphs/booking.py` and `family_identity.py`: when the chosen "
        "person has no date of birth, send the date-of-birth Flow or web form (`start_flow`; dates are captured by forms, "
        "not by the model, LLD 9.8) and read the parsed date back before the summary. The confirmation summary is "
        "rendered by code as `Kamla Devi, 12 Jan 1956` with doctor, date and time, and the Confirm button carries a "
        "token bound to that summary message so a Confirm only acts after the text was shown. Add evaluation cases for "
        "the missing-DOB path. "
        "Done when: E07-S01-AC1, AC2 and AC4 pass the subgraph tests and the evaluation cases pass the P6-S06 gate.",
        6,
        [1, 2, 4],
        ["T01", "E06-S03-T02"],
    ),
    T(
        "FE",
        "Wire the arrive call with the identifier confirmation in the staff console",
        "Add the arrive mutation to `apps/web/features/today/use-day-actions.ts` through `packages/api-client` with "
        "`identifiers_confirmed` and method, and map 409 `IDENTIFIERS_REQUIRED` to the inline message (frontend LLD "
        "12.13). "
        "Done when: Vitest tests cover the E07-S01-AC3 request and error mapping.",
        2,
        [3],
        ["T02"],
        FEE,
    ),
    T(
        "FE",
        "Show name and date of birth with a required `Two identifiers confirmed` action at check-in and booking",
        "In `apps/web/features/today/appointment-row.tsx` add the check-in panel showing full name and date of birth "
        "and a required `Two identifiers confirmed` action; in staff `apps/web/features/booking/booking-flow.tsx` and "
        "patient `apps/patient/features/booking/` show both identifiers on the confirmation step and a date-of-birth "
        f"field that reads back two-digit years. Staff screens: {A11Y_R1STAFF}. Patient screens: {A11Y}. "
        "Done when: E07-S01-AC1, AC2, AC3, AC4 and AC6 are met on staff desktop and tablet and patient phone projects.",
        6,
        [1, 2, 3, 4, 6],
        ["T04"],
        UI,
    ),
    T(
        "SEC",
        "Review the two-identifier gate on every booking and check-in path",
        "Review that the gate cannot be skipped on chat, Flow, patient API, staff booking and arrive, that the Confirm "
        "token is bound to the rendered summary, and that verification rows and audit hold no identifier values. "
        "Verifies CTL-12 and CTL-49. "
        "Done when: E07-S01-AC2, AC3 and AC5 are confirmed with no open high finding.",
        2,
        [2, 3, 5],
        ["T02", "T03"],
    ),
    T(
        "DOC",
        "Document the arrive endpoint and `IDENTIFIERS_REQUIRED`",
        "Add `POST /api/v1/appointments/{appointment_id}/arrive` and the 409 `IDENTIFIERS_REQUIRED` code to "
        "`docs/api/staff-api.md` and the problem-code list. "
        "Done when: the guide matches the OpenAPI for E07-S01-AC3.",
        1,
        [3],
        ["T02"],
        BEE,
    ),
    T(
        "QA",
        "Automate two-identifier criteria on chat, desk and patient web",
        f"Integration tests ({PG}): a migrated person without DOB cannot be confirmed on any channel until the DOB is "
        "given (AC1); confirmation text and summary-bound Confirm (AC2); arrive refused with 409 `IDENTIFIERS_REQUIRED` "
        "without confirmation (AC3); "
        "parsing and read-back for `12/01/56` and `12-1-1956` (AC4); audit row with channel and method (AC5). "
        "Evaluation scenarios for the missing-DOB chat path. Playwright `apps/web/tests/e2e/check-in-identifiers.spec.ts` "
        f"with {A11Y_TEST_EN} (AC6; Hindi staff text from R2). "
        "Done when: E07-S01-AC1 to AC6 pass.",
        8,
        [1, 2, 3, 4, 5, 6],
        ["T03", "T05"],
    ),
)

S02 = story(
    "E07-S02",
    T(
        "BE",
        "Build the token and slip print model with tenant-chosen identifiers",
        "Add `apps/backend/src/clinic/scheduling/app/slips.py` and `GET /api/v1/appointments/{appointment_id}/slip`: "
        "token number (the OPD token label where F13 is on, otherwise the appointment `ref`), full name and full date "
        "of birth always; HIS UHID, ABHA address and ABHA number (masked to the last 4 digits from "
        "`person_identifiers.value_last4`) when `clinic_settings.settings_doc` key `identity.token_identifiers` lists "
        "them. The `TokenIdentifiers` settings model refuses any configuration without name and date of birth. "
        "Done when: E07-S02-AC1, AC2 and AC4 pass `apps/backend/tests/integration/test_slips.py`.",
        4,
        [1, 2, 4],
        ["E07-S01-T02", "E07-S03-T02"],
    ),
    T(
        "FE",
        "Wire the slip query and print trigger",
        "Add the slip query to `apps/web/features/today/api.ts` and a print action that waits for the data before "
        "calling `window.print()`. "
        "Done when: Vitest covers E07-S02-AC1 data loading.",
        2,
        [1],
        ["T01"],
        FEE,
    ),
    T(
        "FE",
        "Build the 80 mm printable token and slip",
        "Build `apps/web/features/today/print-slip.tsx` with print CSS for 80 mm paper (`@page` size and margins): "
        "token number, full name wrapping onto two lines and never truncated or ellipsised, full date of birth, and "
        "the optional identifiers with the ABHA number masked. "
        "Done when: E07-S02-AC1, AC2 and AC3 are met in print emulation.",
        4,
        [1, 2, 3],
        ["T02"],
        UI,
    ),
    T(
        "SEC",
        "Review slip contents and access",
        "Review that the slip endpoint follows the branch scope, the ABHA number is masked server-side (never sent "
        "unmasked to the browser), and nothing beyond the configured identifiers is printed. Verifies CTL-15 and CTL-42. "
        "Done when: E07-S02-AC2 is confirmed with no open high finding.",
        2,
        [2],
        ["T01"],
    ),
    T(
        "DOC",
        "Document the slip endpoint and the token identifier setting",
        "Add the slip endpoint and `identity.token_identifiers` to `docs/api/staff-api.md`. "
        "Done when: the guide matches E07-S02-AC1, AC2 and AC4.",
        1,
        [1, 2, 4],
        ["T01"],
        BEE,
    ),
    T(
        "QA",
        "Automate slip criteria including the 80 mm wrap",
        f"Integration tests ({PG}) for default and extended identifiers and the refused configuration (AC1, AC2, AC4). "
        "Playwright `apps/web/tests/e2e/print-slip.spec.ts` with `page.emulateMedia({ media: 'print' })` at 80 mm "
        "width: a 45-character name wraps onto two lines with no overflow or ellipsis (AC3). "
        "Done when: E07-S02-AC1 to AC4 pass.",
        6,
        [1, 2, 3, 4],
        ["T01", "T03"],
    ),
)

S03 = story(
    "E07-S03",
    T(
        "DB",
        "Keep `person_identifiers` kinds and the active unique key as data LLD 3.5 specifies",
        "Confirm revision 0013 creates `person_identifiers.kind` with `uhid`, `his_patient_id`, `abha_number`, "
        "`abha_address` and `legacy_mrn` (no `mobile`: the mobile stays an encrypted contact on `account_holders` and "
        "`patients.phone_ct`, `phone_bidx`, `phone_last4`) and `ux_person_identifiers_value` on (`tenant_id`, `kind`, "
        "`issuer`, `value_bidx`) WHERE `status = 'active'`; no schema change beyond data LLD 3.5. "
        "Done when: E07-S03-AC1 uniqueness holds in `test_migrations.py::test_person_identifiers_unique`.",
        2,
        [1],
        ["E06-S01-T01"],
    ),
    T(
        "BE",
        "Store typed identifiers encrypted with a blind index, refuse a second UHID owner, audit every change",
        "Add `apps/backend/src/clinic/patients/app/identifiers.py`: normalise per kind (ABHA number 14 digits, ABHA "
        "address lower case, UHID, HIS patient ID and legacy MRN trimmed), encrypt with `clinic.shared.crypto` into "
        "`value_ct`, write `value_bidx`, `value_last4`, `issuer` (the HIS connector for hospital identifiers, `abdm` for "
        "ABHA), `status`, `verified_at` and `verified_via`; an active (tenant, kind, issuer, blind index) belongs to one "
        "patient. The mobile is never an identifier kind. Serve `POST /api/v1/persons/{person_id}/"
        "identifiers` (LLD 7.3) and `DELETE /api/v1/persons/{person_id}/identifiers/{identifier_id}`. A UHID already "
        "active for another person in the tenant (same issuer) is refused with 409 `CONFLICT` and opens a `merge_candidates` row "
        "(detected_by `registration`, reasons `same_identifier`) for E07-S06. Audit action `identity.identifier_added` "
        "(and the removal). " + AUDIT + " " + XT + " "
        "Done when: E07-S03-AC1, AC3, AC4 and AC5 pass `apps/backend/tests/integration/test_identifiers.py`.",
        8,
        [1, 3, 4, 5],
        ["T01", "E06-S01-T03", "P3-S05-T02"],
    ),
    T(
        "BE",
        "Reject Aadhaar numbers in identifier and form fields and redact them in form free text",
        "Chat messages are already scrubbed to `[AADHAAR]` by P6-S03-T05 (one owner for the chat path). This task adds "
        "`apps/backend/src/clinic/shared/aadhaar.py`, reusing that checksum check (12 digits, with or without spaces or "
        "hyphens, passing Verhoeff): identifier fields and the registration and family forms reject a match with the "
        "message `We do not store Aadhaar numbers` (English and Hindi), and form free-text fields are redacted before "
        "storage and logging, with the structlog processor as a backstop. E08-S11 adds the weekly scan. "
        "Done when: E07-S03-AC2 passes `apps/backend/tests/unit/test_aadhaar_guard.py` and an integration test on "
        "identifier and form saves, with chat covered by the P6-S03 tests.",
        6,
        [2],
        ["P6-S03-T05"],
    ),
    T(
        "SEC",
        "Review identifier storage and the Aadhaar guard",
        "Review field encryption and blind-index keys, uniqueness and the duplicate path, cross-tenant refusal, and "
        "that no Aadhaar number reaches a table, log, trace or queue (Aadhaar Act s.8A(4), s.29). Verifies CTL-16, "
        "CTL-39 and CTL-45. "
        "Done when: E07-S03-AC1, AC2 and AC4 are confirmed with no open high finding.",
        4,
        [1, 2, 4],
        ["T02", "T03"],
    ),
    T(
        "DOC",
        "Document identifier endpoints and the Aadhaar rule",
        "Add the identifier add and remove endpoints, the five kinds and their issuers, masking and the Aadhaar refusal to "
        "`docs/api/staff-api.md`. "
        "Done when: the guide matches E07-S03-AC1 to AC3.",
        1,
        [1, 2, 3],
        ["T02"],
        BEE,
    ),
    T(
        "QA",
        "Automate identifier and Aadhaar criteria",
        f"Integration tests ({PG}): each of the five kinds stored as ciphertext with blind index, issuer, status and "
        "verification fields, an active duplicate (tenant, kind, issuer, blind index) refused, and no mobile kind "
        "accepted (AC1); Verhoeff-valid 12-digit numbers rejected in identifier fields, redacted in form free text, and "
        "redacted in chat through the P6-S03 scrub, with a grep of captured logs showing none (AC2); second UHID owner refused with a review "
        "item (AC3); cross-tenant case in the isolation suite (AC4); audit rows (AC5). "
        "Done when: E07-S03-AC1 to AC5 pass.",
        8,
        [1, 2, 3, 4, 5],
        ["T02", "T03"],
    ),
)

S04 = story(
    "E07-S04",
    T(
        "BE",
        "Match exactly on verified ABHA and UHID before registering, and pause on a date-of-birth conflict",
        "In `apps/backend/src/clinic/patients/app/matching.py` add `Matching.exact(kind, value)` (one blind-index "
        "equality on `person_identifiers`, data LLD 5.6). `Registry.register` (`POST /api/v1/persons`, chat and Flow "
        "registration) runs it first for verified ABHA number, ABHA address and UHID: a hit returns the existing "
        "person and creates nothing; a hit whose date of birth differs pauses registration, opens a "
        "`merge_candidates` row and returns `DUPLICATE_SUSPECTED` with both records for staff. Matching runs inside the "
        "tenant's transaction, so it never crosses tenants. "
        "Done when: E07-S04-AC1 to AC3 pass `apps/backend/tests/integration/test_exact_match.py` and AC4 (p95 under "
        "100 ms at 1 million persons) passes `apps/backend/tests/perf/test_exact_match.py`.",
        6,
        [1, 2, 3, 4],
        ["E07-S03-T02"],
    ),
    T(
        "BE",
        "Add the HIS patient-lookup port with a 5 s budget, `his_match_pending` and a 15-minute retry",
        "Declare `HisPatientLookup` in `apps/backend/src/clinic/patients/app/ports.py` (find by UHID or ABHA); the "
        "composition root binds it to the integration contract when a connector is master for patients (E04-S03, R2) "
        "and to a no-op otherwise. On a 5 s timeout registration continues on the local match, sets "
        "`patients.his_match_status = 'pending'` (the backlog's `his_match_pending`) and adds a `scheduled_jobs` timer; "
        "`patients.his_match_retry` retries within 15 minutes and opens a `merge_candidates` row (detected_by "
        "`his_sync`) when the HIS returns a different record. "
        "Done when: E07-S04-AC5 passes `test_exact_match.py::test_his_lookup_timeout` with a fake connector at the port.",
        6,
        [5],
        ["T01", "P4-S08-T02"],
    ),
    T(
        "SEC",
        "Review exact matching for tenant scope and identity safety",
        "Review that exact matching uses only blind-index equality inside the tenant, never links on a date-of-birth "
        "conflict, and that the HIS port cannot write demographics. Verifies CTL-12, CTL-16 and CTL-39. "
        "Done when: E07-S04-AC2 and AC3 are confirmed with no open high finding.",
        2,
        [2, 3],
        ["T01"],
    ),
    T(
        "DOC",
        "Document exact-match behaviour of person registration",
        "Update `docs/api/staff-api.md` for `POST /api/v1/persons`: exact match first, `DUPLICATE_SUSPECTED` on a "
        "date-of-birth conflict, and the `his_match_status` values. "
        "Done when: the guide matches E07-S04-AC1, AC2 and AC5.",
        1,
        [1, 2, 5],
        ["T02"],
        BEE,
    ),
    T(
        "QA",
        "Automate exact-match criteria including performance and HIS timeout",
        f"Integration tests ({PG}): ABHA address hit returns the existing person (AC1); DOB conflict pauses with a "
        "review item (AC2); the same ABHA in tenant B does not match (AC3); perf test at 1 million synthetic persons "
        "(AC4); fake HIS at the port timing out at 5 s sets pending and the retry opens a review item (AC5). "
        "Done when: E07-S04-AC1 to AC5 pass.",
        6,
        [1, 2, 3, 4, 5],
        ["T02"],
    ),
)

S05 = story(
    "E07-S05",
    T(
        "DB",
        "Add matcher inputs, blocking indexes and score breakdown columns",
        "As data LLD 3.5 specifies, add in the next free revision `patients.pincode` (CHECK `^[1-9][0-9]{5}$`), "
        "`patients.name_phonetic` and `patients.name_translit` (blocking keys written by the service), indexes on (`tenant_id`, `record_group`, "
        "`date_of_birth`), (`tenant_id`, `record_group`, `name_phonetic`) and (`tenant_id`, `record_group`, `pincode`) "
        "built CONCURRENTLY, and `merge_candidates.field_scores_doc jsonb` and `merge_candidates.matcher_version`. "
        "Reversible; no personal data in index names. "
        "Done when: the columns exist for E07-S05-AC1, AC5 and AC6, covered by `test_migrations.py`.",
        4,
        [1, 5, 6],
        ["E06-S01-T01"],
    ),
    T(
        "BE",
        "Write the deterministic scorer: transliteration, phonetic name, DOB, sex, mobile and pincode",
        "Add `apps/backend/src/clinic/patients/domain/matching.py` and `transliteration.py` (pure Python, no I/O): "
        "script-aware normalisation maps Devanagari and Latin spellings to one form before phonetic encoding; field "
        "comparisons for name, date of birth, sex, mobile (by `phone_bidx` and `phone_last4` of the contact) and "
        "pincode give a score from 0 to 1 with a per-field "
        "breakdown; a known shared or placeholder mobile (platform list including `9999999999`, plus "
        "`identity.placeholder_mobiles` in settings) contributes zero weight. Weights and threshold come from "
        "`clinic_settings.settings_doc` key `identity.matcher` with a version id. An Import Linter forbidden contract "
        "keeps `clinic.patients.domain` free of `clinic.assistant`, `google` and `langgraph`. No new dependency (a "
        "transliteration library would need approval). "
        "Done when: E07-S05-AC1, AC3, AC4 and AC6 pass `apps/backend/tests/unit/test_matcher.py`.",
        8,
        [1, 3, 4, 6],
        ["T01"],
    ),
    T(
        "BE",
        "Run `Matching.score_duplicates` with blocking on every new or edited person and open review items only",
        "Add `Matching.score_duplicates(person)` to `apps/backend/src/clinic/patients/app/matching.py`: candidates "
        "from blocking keys (same date of birth, or same `name_phonetic` and birth year, or same pincode and "
        "`name_phonetic`), scored by the domain scorer; a score at or above the tenant threshold upserts the ordered "
        "pair into `merge_candidates` with `field_scores_doc` and `matcher_version`. It never merges: outputs are a "
        "score, a review item or nothing. Triggered on `person.registered`, on demographic edits and by a nightly "
        "per-tenant job. "
        "Done when: E07-S05-AC1 and AC2 pass `apps/backend/tests/integration/test_matching.py` and AC5 (p95 under "
        "200 ms at 1 million persons) passes `apps/backend/tests/perf/test_matching.py`.",
        6,
        [1, 2, 5],
        ["T02"],
    ),
    T(
        "SEC",
        "Review the matcher for no automatic merge and no LLM",
        "Review that no code path merges from a score, the matcher imports no model client, placeholder numbers are "
        "neutralised, and score breakdowns hold no identifier values. Verifies CTL-12 and CTL-23. "
        "Done when: E07-S05-AC2 and AC6 are confirmed with no open high finding.",
        2,
        [2, 6],
        ["T03"],
    ),
    T(
        "QA",
        "Automate matcher criteria with a synthetic labelled set and a 1-million-person perf run",
        f"Unit and integration tests ({PG}): the `Sunita` and `Suneeta Sharma` example with breakdown and review item "
        "(AC1); a 1.0 score creates no merge (AC2); `9999999999` gives zero mobile weight (AC3); Devanagari and Latin "
        "pairs score as the same name (AC4); perf at 1 million synthetic persons (AC5); Import Linter contract and "
        "versioned weights per tenant (AC6). "
        "Done when: E07-S05-AC1 to AC6 pass.",
        8,
        [1, 2, 3, 4, 5, 6],
        ["T03"],
    ),
)

TASKS = S01 + S02 + S03 + S04 + S05
