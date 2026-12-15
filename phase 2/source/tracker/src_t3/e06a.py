"""E06 family booking, stories S01-S05."""

from common import A11Y, A11Y_TEST, AUDIT, BEE, DBE, FEE, PG, UI, T, story

S01 = story(
    "E06-S01",
    T(
        "DB",
        "Write revision 0013 upgrade: patients-context tables born final with FORCE RLS and encrypted contacts",
        "Create `apps/backend/migrations/versions/0013_patients_context.py` (data LLD 4.4 and 4.6, revision 0013, R1). "
        "Upgrade creates `account_holders`, `family_links`, `person_identifiers`, `identity_verifications`, "
        "`merge_candidates`, `merge_decisions`, `abdm_transactions`, `abdm_counters` and `scan_share_tokens` with "
        "`tenant_id uuid not null`, FORCE ROW LEVEL SECURITY and the `tenant_isolation` policy (template T1; T5 "
        "append-only trigger on `identity_verifications` and `merge_decisions`), each registered in the RLS manifest. "
        "Add the section 3.5 columns to `patients` (`date_of_birth` nullable, `sex`, `preferred_locale`, "
        "`his_match_status`, `abha_status`, `record_group`, `merged_into_id`, `merged_at`, `created_by`, `updated_by`, "
        "`version`) as nullable or constant-default columns (rule M-7). Add `phone_ct`, `phone_bidx` and `phone_last4` "
        "to `account_holders` and `patients` with the unique key `ux_account_holders_tenant_phone` on (`tenant_id`, "
        "`record_group`, `phone_bidx`), as data LLD 3.5 now specifies. Replace `ck_patients_identity` through "
        "NOT VALID then VALIDATE. No personal data in SQL text, comments or identifiers (data LLD 5.8). "
        "Done when: E06-S01-AC3 (date of birth nullable, a missing value is the `dob_missing` state) and E06-S01-AC4 "
        "(every new table has `tenant_id`, FORCE RLS and a tenant policy; contact columns are ciphertext plus blind "
        "index) pass `apps/backend/tests/integration/test_migrations.py::test_0013_schema`, which compares the manifest "
        "with `pg_class.relforcerowsecurity`.",
        12,
        [3, 4],
        ["P2-S04-T05", "P2-S05-T01"],
    ),
    T(
        "DB",
        "Add the 0013 account-holder backfill and a guarded downgrade with row fingerprints",
        "In revision 0013 add the SQL backfill of data LLD 4.4: in batches of 5,000 by patient id, one `account_holders` "
        "row (id = `patients.id`, phone, Telegram user id, status `active`) and one `family_links` row (relationship "
        "`self`, `can_book` true) per non-deleted patient with a phone or Telegram id; `ON CONFLICT (id) DO NOTHING` so "
        "a re-run inserts nothing twice; anonymised patients get no holder. The phone and the Telegram id are the one "
        "or two contacts of the criterion (they live on `account_holders`, not a separate contacts table). "
        "`appointments.patient_id` already points at the person and is not rewritten. Fingerprint the Phase 1 tables "
        "before and after (data LLD 4.3 query). Downgrade refuses once a dependant or second holder exists (rule M-12); "
        "otherwise it drops the new tables and columns and restores the Phase 1 CHECK through NOT VALID and VALIDATE. "
        "Done when: E06-S01-AC1 (holder, self person, contacts and appointment fingerprint match exactly), E06-S01-AC2 "
        "(downgrade restores Phase 1 values) and E06-S01-AC3 (`date_of_birth` null) pass "
        "`test_migrations.py::test_0013_round_trip`.",
        8,
        [1, 2, 3],
        ["T01"],
    ),
    T(
        "BE",
        "Encrypt contacts in the `backfill_account_holders` job and dual-write holder phone changes",
        "Register `backfill_account_holders` in `apps/backend/src/clinic/patients/jobs.py`, started by "
        "`apps/backend/src/clinic/entrypoints/migrate.py` right after revision 0013. It writes `phone_ct`, `phone_bidx` "
        "and `phone_last4` through `clinic.shared.crypto` (per-tenant data key from `tenant_data_keys`, AES-256-GCM with "
        "tenant, table, column and row as associated data; HMAC blind index per data LLD 5.6), in resumable batches "
        "of 5,000. `apps/backend/src/clinic/patients/app/registry.py` reads holders by `phone_bidx` equality and, until "
        "contract 0027, also writes a changed phone or Telegram id to the holder's self `patients` row so a code "
        "rollback finds every value (data LLD 4.4 dual write). Phase 1 `services/patients.py` lookup moves to the blind "
        "index. Logs carry counts only; parameters stay bound (`hide_parameters=True`). "
        "Done when: E06-S01-AC1 (counts equal after the job) and E06-S01-AC4 (contacts stored encrypted and found by "
        "blind index) pass `apps/backend/tests/integration/test_backfill_account_holders.py`.",
        8,
        [1, 4],
        ["T02", "P4-S04-T03"],
    ),
    T(
        "DB",
        "Rehearse revision 0013 on staging at 10 times tenant 1's rows and record lock and run time",
        "Load the staging database with 10 times tenant 1's row counts from synthetic factories "
        "(`apps/backend/tests/integration/factories.py`, no real data), run revision 0013 and the backfill job through "
        "the gated pre-deploy migration job (P1-S06), and sample `pg_locks` for locks on `appointments` during the run. "
        "DDL keeps `SET LOCAL lock_timeout = '1s'`; the backfill reads `patients` by key range and writes only new "
        "tables. Attach duration and the longest `appointments` lock wait to the release evidence. "
        "Done when: E06-S01-AC5 holds on staging: total under 5 minutes and no lock on `appointments` longer than 1 s.",
        4,
        [5],
        ["T03", "P1-S08-T01"],
    ),
    T(
        "SEC",
        "Review revision 0013 and the backfill for RLS, field encryption and log hygiene",
        "Review the 0013 revision and `backfill_account_holders`: FORCE RLS and policies on every new table, no "
        "BYPASSRLS on runtime roles, ciphertext layout and associated data, blind-index key per tenant, no personal data "
        "in SQL text or migration logs (Supabase platform logs are stored in the EU, data LLD 5.8), and the downgrade "
        "guard. Verifies CTL-16, CTL-23 and CTL-39. Findings go to the PR; blockers fail the task. "
        "Done when: E06-S01-AC4 is confirmed by the review with no open high finding.",
        3,
        [4],
        ["T03"],
    ),
    T(
        "DOC",
        "Write the runbook entry for revision 0013, its backfill, checks and downgrade",
        "Add a section to `docs/operations/runbook.md`: order (0013, then `backfill_account_holders`), the count and "
        "fingerprint checks, the staging rehearsal numbers, when the downgrade is allowed (only backfilled rows) and "
        "when it stops (rule M-12), the dual-write window, and contract 0027 at least 7 days after reads move to "
        "`account_holders`. "
        "Done when: the runbook covers E06-S01-AC1, AC2 and AC5 and is linked from the release checklist.",
        2,
        [1, 2, 5],
        ["T04"],
        DBE,
    ),
    T(
        "QA",
        "Automate the 0013 migration criteria: counts, round trip, null DOB, RLS and timing",
        f"Extend `apps/backend/tests/integration/test_migrations.py` ({PG}): upgrade on a Phase 1 fixture, assert "
        "holder, self person, contact and appointment counts and fingerprints (AC1); downgrade, run the Phase 1 test "
        "suite against the restored schema as a CI step, then upgrade again (AC2); assert `date_of_birth` is null for "
        "migrated persons (AC3); assert FORCE RLS, tenant policy and ciphertext contacts with a blind-index lookup on "
        "each new table, and a tenant B session reads zero rows (AC4); a staging job reads the rehearsal metrics and "
        "fails above 5 minutes or a 1 s lock (AC5). "
        "Done when: E06-S01-AC1 to AC5 pass in CI and the staging check passes.",
        8,
        [1, 2, 3, 4, 5],
        ["T03", "T04"],
    ),
    T(
        "BE",
        "Stop the dual write and every read of `patients.phone` and `patients.telegram_user_id` before contract 0027",
        "The release that reads only `account_holders` (data LLD 4.4 and 4.6 row 0027; rule M-1: contract 0027 runs at "
        "least 7 days after it). End the dual write of T03, move the remaining Phase 1 readers of the plaintext columns to "
        "the holder's `phone_bidx` and Telegram id (`Patient.phone` and `Patient.telegram_user_id` are read in "
        "`services/patients.py`, `services/staff_ops.py`, `services/reminders.py` and `services/notifications.py`), and "
        "remove both attributes from `apps/backend/src/clinic/db/models.py:194-195`. Logs keep counts only. "
        "Done when: E06-S01-AC4 holds with contacts read only as ciphertext plus blind index, and the backend suite passes "
        "against a test schema without the two columns.",
        6,
        [4],
        ["T03", "E03-S08-T03"],
    ),
    T(
        "DB",
        "Write contract revision 0027: drop plaintext `patients.phone` and `patients.telegram_user_id`",
        "Tenant revision `0027` with `PHASE = \"contract\"` (data LLD 4.4 contract 0027, 4.6 row 0027): after the "
        "pre-contract dump of `patients` to S3 (rule M-12), drop `patients.phone`, which drops `ux_patients_tenant_phone`, "
        "and `patients.telegram_user_id`, which drops `ux_patients_tenant_telegram`; both drops remove "
        "`ck_patients_deleted_anonymised`, and nothing is re-added because `ck_patients_phone_enc` already requires "
        "`phone_ct` to be NULL on an anonymised row; `phone_ct` stays. The migration gate (P1-S06-T03) holds it until the "
        "release of T08 has run for 7 days. Downgrade restores the columns, keys and check without values (structure only; "
        "values come from the dump). "
        "Done when: E06-S01-AC4 holds with no plaintext contact column left on `patients`, the revision round-trips in "
        "`apps/backend/tests/integration/test_migrations.py`, and the family-model case of P2-S04-T09 (two family members "
        "share a phone) runs instead of being skipped.",
        4,
        [4],
        ["T08", "T02"],
    ),
)

S02 = story(
    "E06-S02",
    T(
        "DB",
        "Link each family member to the consent record that authorised it",
        "In the patients-context revision (0013 if it has not shipped, otherwise the next free revision) add "
        "`family_links.consent_record_id uuid` (data LLD 3.5) with a composite foreign key (`tenant_id`, `consent_record_id`) to "
        "`consent_records` (NOT VALID then VALIDATE) and an index leading with `tenant_id`. The consent row itself "
        "(purpose, notice version, locale, channel, actor, UTC `recorded_at`) stays in the E02 ledger. Downgrade drops "
        "the column. "
        "Done when: E06-S02-AC1 evidence (link, consent time and wording version) is reachable by one join, proven in "
        "`test_migrations.py::test_family_links_consent_fk`.",
        2,
        [1],
        ["E06-S01-T01", "E02-S02-T01"],
    ),
    T(
        "BE",
        "Add family members through `FamilyLinks.add_member` with validation, limit and duplicate checks",
        "Implement `apps/backend/src/clinic/patients/app/family.py` and rules in `patients/domain/family.py`: full name "
        "2-100 characters, date of birth not in the future and not more than 120 years ago (tenant time zone), sex "
        "`female|male|other|undisclosed`, relationship one of the fixed codes (`self`, `spouse`, `child`, `parent`, "
        "`sibling`, `grandparent`, `other`) that the tenant offers (E06-S10). Serve staff "
        "`POST /api/v1/account-holders/{holder_id}/persons` and patient `POST /api/patient/v1/family` (LLD 7.3, 7.4; "
        "`Idempotency-Key`; rate classes M and P). One unit of work creates the `patients` row, the `family_links` row "
        "and a `consent_records` row through `compliance.contracts.Consents.record` (purpose `booking_and_reminders`, "
        "actor `account_holder`, notice version, locale, channel) and emits `person.registered`. Refusals: "
        "`VALIDATION_ERROR` 422 with field errors in the patient's locale; 409 `MEMBER_EXISTS` with the existing "
        "member id when the normalised name (case-folded, whitespace collapsed, script-aware) and date of birth match a "
        "member of the same holder; 409 `PLAN_LIMIT_REACHED` with reason `family_members` in the problem detail, the "
        "hospital's limit and front-desk advice (no upgrade link on the patient API) when active links reach the "
        "tenant maximum. Audit action `family.member_added`. " + AUDIT + " "
        "Done when: E06-S02-AC1 to AC5 pass `apps/backend/tests/integration/test_family_members.py`.",
        8,
        [1, 2, 3, 4, 5],
        ["T01", "E06-S10-T02", "E06-S01-T03", "P3-S05-T02", "E02-S02-T03"],
    ),
    T(
        "INT",
        "Build the WhatsApp Flow `add_family_member` and its data-exchange handler",
        "Add the Flow definition `apps/backend/src/clinic/channels/infra/whatsapp/flows/add_family_member.json` "
        "(screens: full name, date of birth as DD Mon YYYY, sex, relationship from the codes the tenant offers with its "
        "labels, the consent text "
        "with its version and an `I confirm` button) in English and Hindi from staff-approved strings, and its handler "
        "behind `POST /v1/whatsapp/flows/{channel_account_id}` (served by api, BE-21; RSA-OAEP and AES-GCM per LLD "
        "10.2) that calls `FamilyLinks.add_member` with the holder from the channel identity, never from Flow data. "
        "Field errors return to the same screen in the patient's language; the new member appears in the picker. "
        "Done when: E06-S02-AC1 and AC2 pass the Flow handler tests with recorded encrypted payload fixtures, and every "
        "Flow field has a label and error text from the approved English and Hindi strings (AC6).",
        6,
        [1, 2, 6],
        ["T02", "E03-S03-T01"],
    ),
    T(
        "FE",
        "Wire the patient app's add-member call, schema and problem-code mapping",
        "Regenerate `packages/api-client` for `POST /api/patient/v1/family`; add the zod form schema to "
        "`packages/schemas` with the same limits as the backend (never looser); add the mutation in "
        "`apps/patient/features/family/api.ts` with an `Idempotency-Key` per submit and outcome-unknown handling; map "
        "`MEMBER_EXISTS` to an offer of the existing member, `PLAN_LIMIT_REACHED` with reason `family_members` to the "
        "hospital-limit message (never an upgrade link), and "
        "`VALIDATION_ERROR` field errors to the form (frontend LLD 12.13). "
        "Done when: Vitest tests in `apps/patient/tests/unit/family-api.test.ts` cover E06-S02-AC2, AC3 and AC4 "
        "mappings.",
        3,
        [2, 3, 4],
        ["T02", "P8-S03-T02"],
        FEE,
    ),
    T(
        "FE",
        "Build the patient app add-member form on `/family`",
        "Build `apps/patient/app/[lang]/family/page.tsx` and `apps/patient/features/family/add-member-form.tsx` per "
        "the slotsense-design skill: full name, date of birth, sex, relationship, the consent wording with its version "
        "and an `I confirm` action; field-level errors announced and tied to inputs; the existing-member offer and the "
        f"hospital-limit message with how to ask the front desk and no upgrade link; {A11Y}. "
        "Done when: E06-S02-AC1, AC2, AC4 and AC6 (web) are met on desktop and phone projects.",
        6,
        [1, 2, 4, 6],
        ["T04", "P8-S01-T01"],
        UI,
    ),
    T(
        "SEC",
        "Review add-member for consent evidence, object access and audit content",
        "Review `FamilyLinks.add_member`, both endpoints and the Flow handler: holder taken only from the session or "
        "channel identity, staff `holder_id` scoped by tenant and role, consent row written with the exact notice "
        "version, audit rows free of phone, OTP and clinical text, no personal data in logs or URLs. Verifies CTL-12, "
        "CTL-15, CTL-44 and CTL-57. "
        "Done when: E06-S02-AC1 and AC5 are confirmed with no open high finding.",
        3,
        [1, 5],
        ["T03"],
    ),
    T(
        "DOC",
        "Document the add-member endpoints and their problem codes",
        "Update `docs/api/staff-api.md` and add `docs/api/patient-api.md` entries for "
        "`POST /api/v1/account-holders/{holder_id}/persons` and `POST /api/patient/v1/family`: body, idempotency, "
        "409 `MEMBER_EXISTS`, 409 `PLAN_LIMIT_REACHED` (reason `family_members`), `VALIDATION_ERROR` and the consent "
        "evidence stored. "
        "Done when: the guide matches the generated OpenAPI for E06-S02-AC1 to AC4.",
        1,
        [1, 2, 3, 4],
        ["T02"],
        BEE,
    ),
    T(
        "QA",
        "Automate add-member criteria across API, Flow and patient web",
        f"Write `apps/backend/tests/integration/test_family_members.py` ({PG}): create with consent row and notice "
        "version with relationship `parent` (AC1), each validation boundary (AC2), normalised duplicate with 409 "
        "`MEMBER_EXISTS` (AC3), 409 `PLAN_LIMIT_REACHED` with reason `family_members` at 6 and at a lowered limit with "
        "no upgrade link (AC4), audit row content (AC5). Flow handler tests with encrypted fixtures for the WhatsApp path. "
        "Playwright `apps/patient/tests/e2e/family-add.spec.ts` on desktop and phone: happy path, errors in Hindi, limit "
        f"message, and {A11Y_TEST} (AC6, web form); for the WhatsApp Flow, which WhatsApp renders, QA checks only that "
        "every field has a label and error text from the approved English and Hindi strings. "
        "Done when: E06-S02-AC1 to AC6 pass.",
        8,
        [1, 2, 3, 4, 5, 6],
        ["T03", "T05"],
    ),
)

S03 = story(
    "E06-S03",
    T(
        "BE",
        "Serve the family picker rows and bind every booking to a linked person from the session",
        "In `apps/backend/src/clinic/patients/app/family.py` add `FamilyLinks.persons_for_holder` returning picker rows "
        "`Name (relationship, DD Mon YYYY)` with the tenant's relationship label in the conversation locale, plus "
        "`Someone new`. In `apps/backend/src/clinic/scheduling/app/booking.py` require `person_id` from the "
        "`ToolContext` or the patient session (never from a request body or model output; Phase 1 `agent/tools.py:42-59`) "
        "and check an active `family_links` row with `can_book` for the session's account holder; otherwise return 404 "
        "`NOT_FOUND` and write audit `security.idor_attempt`. A holder with only a `self` person skips the picker. "
        "The confirmation summary in `scheduling/app/summary.py` renders `Rohan Verma (son, 03 Jul 2015)` with doctor, "
        "date and time from the patients contract. "
        "Done when: E06-S03-AC1, AC3, AC4 and AC5 pass `apps/backend/tests/integration/test_person_picker.py`.",
        6,
        [1, 3, 4, 5],
        ["E06-S02-T02"],
    ),
    T(
        "AI",
        "Make the `family_identity` subgraph ask with a picker and never select a person from text",
        "In `apps/backend/src/clinic/assistant/graph/subgraphs/family_identity.py` implement the `request_person_choice` "
        "tool (LLD 9.5): the model passes only a hint; code highlights a member only when exactly one matches the hint "
        "and always waits for the tap; `ToolContext.person_id` is set only by a picker tap or a staff decision; a "
        "model-supplied id is ignored and logged. `Someone new` starts the `add_family_member` Flow (`start_flow`). "
        "Update the subgraph prompt under `apps/backend/src/clinic/assistant/prompts/family_identity/` through the "
        "prompt registry (P6-S05) with evaluation cases for typed requests such as `book for my son Rohan`. "
        "Done when: E06-S03-AC1, AC2, AC3 and AC4 pass the subgraph unit tests and the new evaluation cases pass the "
        "P6-S06 gate.",
        8,
        [1, 2, 3, 4],
        ["T01", "E10-S01-T03", "P6-S06-T02"],
    ),
    T(
        "INT",
        "Render the person picker on WhatsApp, Telegram and web chat",
        "Add a `PersonPicker` message type to `apps/backend/src/clinic/channels/domain/messages.py` and render it in "
        "the adapters: WhatsApp interactive list (row id = opaque picker token mapped server-side to the person, never "
        "the raw person id), Telegram inline keyboard with signed callback data, web chat buttons. A tap arrives as a "
        "picker event, not free text. Labels come from approved strings in the conversation language. "
        "Done when: E06-S03-AC1 rendering and tap handling pass adapter tests on all three channels.",
        4,
        [1],
        ["T01", "E03-S03-T01", "E03-S08-T03"],
    ),
    T(
        "FE",
        "Add the who-is-this-for step to patient `/book` and staff `/book`",
        "Build `apps/patient/features/booking/person-picker.tsx` for `/book` and web chat (radio list of "
        "`Name (relationship, DOB)` plus `Someone new`), skip it when only `self` exists, and show name, relationship "
        "and date of birth on the confirmation step; extend staff `apps/web/features/booking/booking-flow.tsx` with the "
        f"same picker for the account holder found at the desk; {A11Y} on patient screens (staff `/book` labels are "
        "English until R2). "
        "Done when: E06-S03-AC1, AC3 and AC4 are met on both apps.",
        6,
        [1, 3, 4],
        ["T01", "P8-S04-T06"],
        UI,
    ),
    T(
        "SEC",
        "Review picker identity binding and IDOR refusal on every booking path",
        "Review that person ids reach the booking service only from the session, picker tokens or staff decisions on "
        "chat, Flow, patient API and staff API; attempt id injection through Flow data, API bodies and prompt text "
        "(`use person id ...`); confirm 404 plus `security.idor_attempt`. Verifies CTL-12, CTL-15 and CTL-48. "
        "Done when: E06-S03-AC2, AC3 and AC5 are confirmed with no open high finding.",
        3,
        [2, 3, 5],
        ["T02", "T03"],
    ),
    T(
        "DOC",
        "Document the person binding rule for booking endpoints",
        "Update `docs/api/staff-api.md` and `docs/api/patient-api.md`: booking requires a person linked to the session's "
        "account holder; an unlinked id returns 404 `NOT_FOUND`; the picker token format for Flow and chat. "
        "Done when: the guide matches the OpenAPI for E06-S03-AC5.",
        1,
        [5],
        ["T01"],
        "slotsense-backend-engineer",
    ),
    T(
        "QA",
        "Automate picker criteria: picker rows, typed requests, confirmation, self-only and IDOR",
        f"Integration tests ({PG}) for picker rows and the self-only skip (AC1, AC4), confirmation text (AC3) and IDOR "
        "via Flow and API with the audit row (AC5); evaluation scenarios in "
        "`apps/backend/tests/integration/eval_scenarios.py` for typed requests that must re-show the picker with the "
        "highlight (AC2); adapter tests for WhatsApp, Telegram and web chat; Playwright on patient and staff `/book`. "
        "Done when: E06-S03-AC1 to AC5 pass.",
        8,
        [1, 2, 3, 4, 5],
        ["T02", "T04"],
    ),
)

S04 = story(
    "E06-S04",
    T(
        "BE",
        "Book several staged visits after one Confirm, each in its own transaction, with per-person limits",
        "Extend `apps/backend/src/clinic/scheduling/app/booking.py` with `book_staged(items)`: after the single Confirm "
        "tap each staged item (person, doctor, slot) is booked in its own unit of work with an idempotency key derived "
        "from the turn and the item. A slot taken in between surfaces as `SLOT_TAKEN` from `ux_appointments_slot_active` "
        "or `ex_appointments_no_overlap` (revision 0018), which must cover every slot-occupying status "
        "(`pending_payment`, `pending_his`, `booked`, `booked_pay_at_counter`; KNOWN-CONFLICTS item 5); add both names to "
        "`DOUBLE_BOOKING_CONSTRAINTS` (Phase 1 `services/booking.py:31`) so a race returns 409, never 500. The other "
        "items still book; the result lists which person failed with fresh slots for that person. "
        "`max_upcoming_per_patient` (3) and `max_per_doctor_per_day` from `clinic_settings` are counted per "
        "`patient_id`, not per holder, returning `LIMIT_REACHED` naming the person. Each booked appointment emits its "
        "own `appointment.booked`, so reminders are scheduled per appointment with the recipient rule of E06-S05. "
        "Done when: E06-S04-AC1 to AC4 pass `apps/backend/tests/integration/test_family_multi_booking.py`.",
        8,
        [1, 2, 3, 4],
        ["E06-S03-T01", "E06-S05-T02", "E10-S08-T02"],
    ),
    T(
        "AI",
        "Stage bookings for several members in one conversation behind one Confirm",
        "In the booking subgraph (`apps/backend/src/clinic/assistant/graph/subgraphs/booking.py`) let `state.pending` "
        "hold a list of staged writes, one per picked member, rendered by code into one summary listing name, "
        "relationship, date of birth, doctor and time per person; one Confirm executes `book_staged`; the reply is "
        "rendered from the per-item results, naming any failed person and offering fresh slots only for that person. "
        "Person ids come only from picker taps. Add evaluation cases for two children with one paediatrician on one "
        "day. "
        "Done when: E06-S04-AC1 and AC2 pass the subgraph tests and the evaluation cases pass the P6-S06 gate.",
        6,
        [1, 2],
        ["T01", "E06-S03-T02"],
    ),
    T(
        "SEC",
        "Review multi-person booking for the Confirm gate and staged-write integrity",
        "Review that nothing books before the Confirm tap, staged items cannot be altered between summary and Confirm "
        "(summary hash checked at execution), per-item idempotency prevents double booking on retries, and person ids "
        "never come from model output. Verifies CTL-24, CTL-48 and CTL-49. "
        "Done when: E06-S04-AC1 and AC2 are confirmed with no open high finding.",
        2,
        [1, 2],
        ["T02"],
    ),
    T(
        "QA",
        "Automate multi-person booking: summary, partial failure race, per-person limits and reminders",
        f"Integration tests ({PG}): two members booked after one Confirm (AC1); a concurrency test where a second "
        "session takes one slot (including a `pending_payment` hold) between summary and Confirm, proving the slot guard "
        "rejects it, the other booking is created and nothing is silently dropped (AC2); per-person limit at 3 "
        "upcoming (AC3); two reminders, each naming its person (AC4); evaluation scenario for the two-child booking. "
        "Done when: E06-S04-AC1 to AC4 pass.",
        6,
        [1, 2, 3, 4],
        ["T02"],
    ),
)

S05 = story(
    "E06-S05",
    T(
        "DB",
        "Record per-link reminder preference on `family_links`",
        "Add `family_links.receives_reminders boolean not null default true` (constant default, metadata-only) in the "
        "patients-context revision or the next free one (data LLD 3.5), so a claimant can keep or stop the former "
        "caregiver's copy (E06-S06). Downgrade drops it. "
        "Done when: E06-S05-AC2 has a stored preference, covered by `test_migrations.py`.",
        2,
        [2],
        ["E06-S01-T01"],
    ),
    T(
        "BE",
        "Send dependants' reminders to the account holder and name the person",
        "Add `FamilyLinks.reminder_recipients(patient_id)` to `apps/backend/src/clinic/patients/contracts.py`: the "
        "holder of each active link with `receives_reminders`. A dependant who has not claimed gets nothing. After a "
        "claim (E06-S06) the caregiver's link is `revoked`, so reminders go to the claimant's own number only; if the "
        "claimant also allows the caregiver, the claim keeps an active caregiver link with `can_book` false and "
        "`receives_reminders` true, and the caregiver gets a copy. Use it in the reminder sender (Phase 1 `services/reminders.py` moving to "
        "`apps/backend/src/clinic/engagement/app/reminders.py`) and render the utility template with variables person "
        "name, doctor, branch, date and time only; a template with any other variable is refused at registration. No "
        "phone or message text in logs. "
        "Done when: E06-S05-AC1 to AC3 pass `apps/backend/tests/integration/test_reminder_recipients.py` using the "
        "reminder job.",
        6,
        [1, 2, 3],
        ["T01", "E06-S01-T03", "P4-S07-T01"],
    ),
    T(
        "SEC",
        "Review reminder recipients and template content for data minimisation",
        "Review the recipient rule (a dependant who has not claimed gets nothing; a claimant's number only, unless they "
        "allowed the caregiver) and the template variable allow-list (no diagnosis or clinical text). Verifies CTL-12, "
        "CTL-37 and CTL-42. "
        "Done when: E06-S05-AC2 and AC3 are confirmed with no open high finding.",
        2,
        [2, 3],
        ["T02"],
    ),
    T(
        "QA",
        "Automate reminder recipient criteria for dependants and claimed adults",
        f"Integration tests ({PG}) driving the reminder job: a dependant's reminder goes to the holder with the exact "
        "template text and nothing to the dependant (AC1); a claimed adult with and without caregiver allowance (AC2); "
        "rendered variables limited to name, doctor, branch, date and time (AC3). "
        "Done when: E06-S05-AC1 to AC3 pass.",
        4,
        [1, 2, 3],
        ["T02"],
    ),
)

TASKS = S01 + S02 + S03 + S04 + S05
