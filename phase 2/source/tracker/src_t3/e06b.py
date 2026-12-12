"""E06 family booking, stories S06-S10."""

from common import A11Y, A11Y_R1STAFF, A11Y_TEST_EN, AUDIT, BEE, CMP, FEE, PG, UI, XT, T, story

S06 = story(
    "E06-S06",
    T(
        "DB",
        "Add history sharing to family links and accept the profile-claim OTP purpose",
        "Add `family_links.can_view_history boolean not null default false` as data LLD 3.5 specifies (in revision 0013 "
        "if it has not shipped, otherwise the next free revision) and make sure `otp_challenges.purpose` accepts "
        "`profile_claim` (data LLD 3.3). A claimed dependant's caregiver link ends `revoked` with `revoked_at`; there is "
        "no separate released state (RENAMES.md). Reversible. "
        "Done when: E06-S06-AC1 and AC4 states are storable, covered by `test_migrations.py`.",
        3,
        [1, 4],
        ["E06-S01-T01", "E06-S09-T01"],
    ),
    T(
        "BE",
        "Implement profile claims with OTP plus name and date-of-birth match, age rule and review on failure",
        "Add `apps/backend/src/clinic/patients/app/claims.py` and patient endpoints "
        "`POST /api/patient/v1/family/claims` and `POST /api/patient/v1/family/claims/{claim_id}/verify` (rate class O). "
        "Start: OTP to the claimant's own number through `identity.contracts.PatientSessions.start_otp` "
        "(purpose `profile_claim`; 6 digits, 5 minutes, 3 attempts, 15-minute lock). Verify: exact normalised full name "
        "and date of birth against a person linked to another holder; the person must be 18 or over in the tenant's "
        "time zone, else 422 `CLAIM_AGE_RESTRICTED` with the reason. Success, in one unit of work: the claimant's number "
        "becomes (or finds) an `account_holders` row with a `self` link to the person, the caregiver link ends with "
        "status `revoked` (reason `claimed` in the audit entry), an `identity_verifications` row (method `name_dob_match`) is written, and both numbers get a utility "
        "message through `channels.contracts.Outbound`. A mismatch answers with one generic message (no hint of the "
        "field); the third failure refuses the claim and opens a `handoff_tickets` row with reason `identity_review` in "
        "the front-desk `work_queues`. Future bookings stay valid; the claimed person leaves the caregiver's picker; if "
        "the claimant allows it, the caregiver keeps an active link with `can_book` false, `receives_reminders` as "
        "chosen and `can_view_history` true, otherwise sees no history. Audit action `family.profile_claimed` on success and refusal. " + AUDIT + " "
        "Done when: E06-S06-AC1 to AC5 pass `apps/backend/tests/integration/test_profile_claims.py`.",
        12,
        [1, 2, 3, 4, 5],
        ["T01", "E06-S02-T02", "P8-S03-T02"],
    ),
    T(
        "FE",
        "Wire the claim and history-sharing calls in the patient app",
        "Regenerate `packages/api-client` for the claim endpoints; add schemas and mutations in "
        "`apps/patient/features/family/claim-api.ts` with `Idempotency-Key`, OTP error mapping (`OTP_INVALID`, "
        "`OTP_EXPIRED`, `OTP_LOCKED` with wait time) and 422 `CLAIM_AGE_RESTRICTED`. "
        "Done when: Vitest tests cover the E06-S06-AC2 and AC3 mappings.",
        3,
        [2, 3],
        ["T02"],
        FEE,
    ),
    T(
        "FE",
        "Build the claim flow and the caregiver's view of a claimed member",
        "Build `apps/patient/app/[lang]/family/claim/page.tsx` (number, OTP with `autocomplete=\"one-time-code\"`, full "
        "name, date of birth, generic mismatch message, age-restriction explanation, a share-history choice) and show "
        f"a claimed member on the caregiver's `/family` as claimed (link revoked) and absent from the booking picker, "
        f"with history only when shared; {A11Y}. "
        "Done when: E06-S06-AC1, AC3 and AC4 are met on desktop and phone projects.",
        6,
        [1, 3, 4],
        ["T03"],
        UI,
    ),
    T(
        "SEC",
        "Review profile claims for takeover and enumeration risks",
        "Threat-review the claim flow: OTP bound to the claimant's own number, no field-level hints, attempt limits per "
        "number and per person, generic timing, no enumeration of dependants, audit content, and the revoked caregiver link "
        "losing booking rights. Verifies CTL-12, CTL-13, CTL-26 and CTL-57. "
        "Done when: E06-S06-AC1, AC2, AC3 and AC5 are confirmed with no open high finding.",
        4,
        [1, 2, 3, 5],
        ["T02"],
    ),
    T(
        "DOC",
        "Document the profile-claim endpoints",
        "Add the claim endpoints to `docs/api/patient-api.md`: flow, OTP policy, 422 `CLAIM_AGE_RESTRICTED`, what the "
        "caregiver sees after a claim. "
        "Done when: the guide matches the OpenAPI for E06-S06-AC1 to AC4.",
        1,
        [1, 2, 3, 4],
        ["T02"],
        BEE,
    ),
    T(
        "QA",
        "Automate profile-claim criteria end to end",
        f"Integration tests ({PG}): successful claim, caregiver link `revoked` with reason `claimed` in the audit, and two "
        "notifications (AC1); three mismatches with one generic message and a review ticket (AC2); a 17-year-old "
        "refused with 422 `CLAIM_AGE_RESTRICTED` (AC3); "
        "caregiver picker and history visibility with and without sharing (AC4); audit rows for success and refusal "
        "without phone or OTP (AC5). Playwright `apps/patient/tests/e2e/family-claim.spec.ts` on phone and desktop. "
        "Done when: E06-S06-AC1 to AC5 pass.",
        8,
        [1, 2, 3, 4, 5],
        ["T02", "T04"],
    ),
)

S07 = story(
    "E06-S07",
    T(
        "DB",
        "Add the age-of-majority consent flag to `patients`",
        "Add `patients.consent_review_due_at timestamptz` (nullable) as data LLD 3.5 specifies, in revision 0013 if it "
        "has not shipped, otherwise the next free revision. No purpose is added: guardian consent uses "
        "`booking_and_reminders` with `actor_kind` `guardian` and `on_behalf_of_minor` true, which `consent_records` "
        "already allows (RENAMES.md maps the criterion's `health_services` to it). "
        "Done when: E06-S07-AC1 and AC3 are storable, covered by `test_migrations.py`.",
        2,
        [1, 3],
        ["E06-S01-T01", "E02-S02-T01"],
    ),
    T(
        "BE",
        "Record guardian consent for under-18 members and exclude minors from marketing audiences",
        "When `FamilyLinks.add_member` adds a person under 18 (tenant time zone), write a `consent_records` row through "
        "`compliance.contracts.Consents.record` with purpose `booking_and_reminders` (the criterion's `health_services`), "
        "`actor_kind` `guardian`, `on_behalf_of_minor` true and the consent text version, and set `family_links.is_guardian`. Add "
        "`apps/backend/src/clinic/engagement/app/audiences.py` with `eligible_for_marketing(patient)` that excludes "
        "anyone under 18 whatever the holder's marketing consent, used by every marketing template or campaign "
        "audience; the template sender of E03-S04-T03 calls the same rule before any marketing-category send. "
        "Done when: E06-S07-AC1 and AC2 pass `apps/backend/tests/integration/test_children_consent.py`.",
        6,
        [1, 2],
        ["T01", "E06-S02-T02"],
    ),
    T(
        "BE",
        "Run the daily `consent.age_of_majority` job and ask the new adult for own consent",
        "Register `consent.age_of_majority` (daily 01:30 tenant local, LLD 8.5) in "
        "`apps/backend/src/clinic/compliance/jobs.py`: set `patients.consent_review_due_at` once for persons who turned "
        "18; the next booking or assistant interaction for that person shows the consent notice to the person and "
        "records their own consent before continuing. Runs per tenant inside the tenant's transaction context. "
        "Done when: E06-S07-AC3 passes `test_children_consent.py::test_age_of_majority`.",
        3,
        [3],
        ["T01", "P2-S09-T01"],
    ),
    T(
        "BE",
        "Serve the DPO's children consent report as counts without names",
        "Add `GET /api/v1/compliance/consents/report?segment=children` (DPO role, rate class R) in "
        "`apps/backend/src/clinic/compliance/api/staff.py`: counts of current consents per purpose and branch for "
        "persons under 18, computed in SQL with no names, phones or ids in the response. "
        "Done when: E06-S07-AC4 passes `test_children_consent.py::test_report_counts_only`.",
        3,
        [4],
        ["T02"],
    ),
    T(
        "FE",
        "Add the children filter to `/compliance/consents`",
        "Add a Children segment to `apps/web/features/compliance/consents/` showing counts per purpose and branch "
        f"as a table with column headers; {A11Y_R1STAFF}. "
        "Done when: E06-S07-AC4 is shown to the DPO with no personal data.",
        3,
        [4],
        ["T04"],
        UI,
    ),
    T(
        "SEC",
        "Compliance review of children's consent and the marketing block",
        "Check against DPDP Act s.9 and DPDP Rules 2025 (children; Rules 3, 5-16 from 13 May 2027): guardian consent "
        "evidence, marketing exclusion of minors, the age-of-majority hand-over, and the report's data minimisation. "
        "Record as Not verified that booking falls inside the Fourth Schedule exemption until counsel confirms. "
        "Verifies CTL-44. "
        "Done when: E06-S07-AC1 to AC3 are confirmed in a written review.",
        3,
        [1, 2, 3],
        ["T02", "T03"],
        CMP,
    ),
    T(
        "DOC",
        "Document the children consent report endpoint",
        "Add `GET /api/v1/compliance/consents/report` to `docs/api/staff-api.md` with its segment parameter and the "
        "no-names rule. "
        "Done when: the guide matches the OpenAPI for E06-S07-AC4.",
        1,
        [4],
        ["T04"],
        BEE,
    ),
    T(
        "QA",
        "Automate children consent criteria",
        f"Integration tests ({PG}): guardian consent row for an under-18 member (AC1); a marketing audience with an "
        "adult and a child under the same holder excludes the child (AC2); the daily job flags an 18th birthday once "
        "and the next interaction asks for consent (AC3); the report returns counts only (AC4). Playwright check of the "
        "Children segment. "
        "Done when: E06-S07-AC1 to AC4 pass.",
        6,
        [1, 2, 3, 4],
        ["T03", "T05"],
    ),
)

S08 = story(
    "E06-S08",
    T(
        "BE",
        "Edit or remove a family member; send OTP-confirmed date-of-birth changes to front-desk review",
        "Serve patient `PATCH /api/patient/v1/family/{person_id}` and `DELETE /api/patient/v1/family/{link_id}` and "
        "staff `PATCH /api/v1/persons/{person_id}` (If-Match) and `DELETE /api/v1/family-links/{link_id}` (LLD 7.3, "
        "7.4) in `apps/backend/src/clinic/patients/app/family.py`. Removal is refused with 409 `CONFLICT` naming the "
        "appointment when the person has a future appointment in a slot-occupying status (`pending_payment`, "
        "`pending_his`, `booked`, `booked_pay_at_counter`); otherwise the link becomes `revoked` with `revoked_at`, the "
        "`patients` row stays under retention class RC-ID and the member leaves the picker. A date-of-birth change "
        "needs an OTP to the holder (purpose `family_change`) and then only creates a `patient_change_requests` row "
        "(T07) for front-desk review; the stored date of birth does not change until a Registration desk or Front-desk "
        "executive approves it (T08). If the SMS and WhatsApp OTP sends both fail or pass 10 s, nothing is recorded, "
        "the caregiver is told to retry or ask the front desk, and `otp_send_failed` is counted per provider. Audit "
        "action `family.member_updated`. " + AUDIT + " "
        "Done when: E06-S08-AC1 to AC5 pass `apps/backend/tests/integration/test_family_edit.py`.",
        8,
        [1, 2, 3, 4, 5],
        ["E06-S02-T02", "E06-S09-T01", "T07"],
    ),
    T(
        "FE",
        "Wire edit, remove and OTP-step calls in the patient app",
        "Add mutations to `apps/patient/features/family/api.ts` for edit, remove and the OTP step with "
        "`Idempotency-Key` and If-Match; map `CONFLICT` (appointment named), OTP errors and the send-failure problem to "
        "messages. "
        "Done when: Vitest tests cover the E06-S08-AC2 and AC4 mappings.",
        3,
        [2, 4],
        ["T01"],
        FEE,
    ),
    T(
        "FE",
        "Build edit and remove dialogs with the OTP step on `/family`",
        "Add `apps/patient/features/family/edit-member-dialog.tsx` and a remove confirmation that names the person; "
        "the OTP step uses `autocomplete=\"one-time-code\"` and paste; the refusal names the appointment; the send "
        f"failure tells the caregiver to retry or ask the front desk, and a saved date-of-birth change says it is waiting "
        f"for front-desk review; {A11Y}. "
        "Done when: E06-S08-AC1 to AC4 are met on desktop and phone projects.",
        6,
        [1, 2, 3, 4],
        ["T02"],
        UI,
    ),
    T(
        "SEC",
        "Review member edits for OTP protection and audit history",
        "Review that a date-of-birth change cannot bypass the OTP or the front-desk approval, the OTP goes only to the "
        "holder's verified number, only Registration desk and Front-desk roles can approve, removal never deletes the "
        "person record, and audit rows keep before and after hashes without personal values. "
        "Verifies CTL-13, CTL-15 and CTL-57. "
        "Done when: E06-S08-AC3 and AC5 are confirmed with no open high finding.",
        2,
        [3, 5],
        ["T01", "T08"],
    ),
    T(
        "DOC",
        "Document member edit and removal endpoints",
        "Update `docs/api/patient-api.md` and `docs/api/staff-api.md` for the edit and removal endpoints, the OTP step, "
        "the front-desk change-request endpoints and the 409 refusal. "
        "Done when: the guide matches the OpenAPI for E06-S08-AC1 to AC3.",
        1,
        [1, 2, 3],
        ["T01"],
        BEE,
    ),
    T(
        "QA",
        "Automate member edit and removal criteria",
        f"Integration tests ({PG}): removal without future appointments (AC1); refusal naming the appointment for "
        "each slot-occupying status (AC2); a date-of-birth change after the OTP creates a review item and leaves the "
        "stored value unchanged until a desk user approves, then keeps the old value in history and re-scores "
        "duplicates, while a rejection changes nothing (AC3); fake SMS and WhatsApp adapters timing out at 10 s leave the record unchanged and count the failure per "
        "provider (AC4); audit content (AC5). Playwright on `/family` and on the desk review list. "
        "Done when: E06-S08-AC1 to AC5 pass.",
        6,
        [1, 2, 3, 4, 5],
        ["T01", "T03", "T08", "T10"],
    ),
    T(
        "DB",
        "Create `patient_change_requests` for date-of-birth changes awaiting front-desk review",
        "Add `patient_change_requests` in the next free revision (not in the data LLD): `tenant_id`, `patient_id`, "
        "`field` (`date_of_birth`), `proposed_value` (date), `requested_by_account_holder_id`, `otp_verified_at`, "
        "`status` (`pending`, `approved`, `rejected`), `decided_by`, `decided_at`, `reason`; FORCE RLS template T1, an "
        "index on (`tenant_id`, `status`, `created_at`) and one pending request per person and field. Reversible while "
        "empty. "
        "Done when: E06-S08-AC3 pending changes are storable, covered by `test_migrations.py`.",
        3,
        [3],
        ["E06-S01-T01"],
    ),
    T(
        "BE",
        "Approve or reject date-of-birth change requests at the front desk and re-run matching",
        "Serve `GET /api/v1/patient-change-requests` and `POST /api/v1/patient-change-requests/{request_id}/approve` "
        "and `.../reject` (Registration desk and Front-desk executive roles, `If-Match`, branch scope) in "
        "`apps/backend/src/clinic/patients/app/change_requests.py`: approval writes the new `date_of_birth` in one unit "
        "of work, keeps the old value in history (audit before hash, `patients.version`) and then calls "
        "`Matching.score_duplicates` (E07-S05); rejection changes nothing; the holder is told the outcome. Audit action "
        "`family.member_updated` with the decision. " + AUDIT + " "
        "Done when: E06-S08-AC3 and AC5 pass `apps/backend/tests/integration/test_family_edit.py::test_dob_review`.",
        6,
        [3, 5],
        ["T07", "E07-S05-T03", "P3-S05-T02"],
    ),
    T(
        "FE",
        "Wire the change-request list and decisions in the staff console",
        "Add queries and mutations to `apps/web/features/patients/change-requests-api.ts` with `If-Match` and 412 "
        "handling. "
        "Done when: Vitest covers the E06-S08-AC3 decision calls.",
        2,
        [3],
        ["T08"],
        FEE,
    ),
    T(
        "FE",
        "Show pending date-of-birth changes for desk approval",
        "Add `apps/web/features/patients/change-requests.tsx` to `/patients` and the person profile: current and "
        f"proposed date of birth, who asked and when, Approve and Reject with a reason; {A11Y_R1STAFF}. "
        "Done when: E06-S08-AC3 is usable by a Registration desk user.",
        4,
        [3],
        ["T09"],
        UI,
    ),
)

S09 = story(
    "E06-S09",
    T(
        "DB",
        "Accept the family OTP purposes and confirm the holder phone index",
        "Make sure `otp_challenges.purpose` accepts `family_consent` (E06-S09) and `family_change` (E06-S08), which data "
        "LLD 3.3 lists in the CHECK born final in revision 0010 (widen through NOT VALID then VALIDATE only if 0010 "
        "shipped without them), and confirm `ux_account_holders_tenant_phone` on (`tenant_id`, `record_group`, "
        "`phone_bidx`) exists from 0013 for holder search. "
        "Done when: the purposes are accepted and `test_migrations.py` covers the CHECK.",
        1,
        [2],
        ["E06-S01-T01"],
    ),
    T(
        "BE",
        "Find a family by mobile through the blind index within the user's branch scope",
        "In `apps/backend/src/clinic/patients/app/registry.py` serve `POST /api/v1/persons/search` with a 10-digit "
        "mobile normalised to E.164 `+91`, looked up by `account_holders.phone_bidx` and `patients.phone_bidx` "
        "equality (never LIKE), returning the holder and members with name, relationship and date of birth. Results "
        "follow the role's scope from P3-S05: staff see the tenant's families across branches as their role allows; "
        "RLS keeps other tenants out. Number in the POST body only. " + XT + " "
        "Done when: E06-S09-AC1 (p95 under 300 ms on 1 million holders, measured with "
        "`apps/backend/tests/perf/test_family_search.py`), AC3 and AC4 pass.",
        6,
        [1, 3, 4],
        ["E06-S01-T03", "P3-S05-T02", "P2-S10-T02"],
    ),
    T(
        "BE",
        "Capture the holder's consent at the counter by OTP or recorded verbal consent",
        "Extend `POST /api/v1/account-holders/{holder_id}/persons` with `consent_method`: `otp` sends a code to the "
        "holder's number (purpose `family_consent`) and adds the member only after verification; `verbal` requires the "
        "checkbox and writes `consent_records` with `actor_kind` `staff_verbal` and the staff user id. The method is "
        "stored on the consent row (`evidence_ref`). Audit action `family.member_added`. "
        "Done when: E06-S09-AC2 passes `apps/backend/tests/integration/test_family_desk.py`.",
        4,
        [2],
        ["T01", "E06-S02-T02"],
    ),
    T(
        "FE",
        "Wire family search and counter add-member calls in the staff console",
        "Regenerate `packages/api-client`; add query keys and mutations in `apps/web/features/patients/api.ts` for "
        "search by mobile (POST body) and add-member with consent method, `Idempotency-Key` and problem mapping. "
        "Done when: Vitest tests cover E06-S09-AC1 and AC2 request shapes.",
        3,
        [1, 2],
        ["T02", "T03"],
        FEE,
    ),
    T(
        "FE",
        "Build the family panel on `/patients` and `/patients/[personId]`",
        "Build `apps/web/features/patients/family-panel.tsx`: search by mobile, the holder and members with name, "
        "relationship and date of birth, add-member dialog with the consent method choice (OTP to the holder or the "
        f"verbal-consent checkbox); {A11Y_R1STAFF}. "
        "Done when: E06-S09-AC1, AC2 and AC5 are met on desktop and tablet projects.",
        8,
        [1, 2, 5],
        ["T04"],
        UI,
    ),
    T(
        "SEC",
        "Review desk family search and verbal consent for scope and evidence",
        "Review branch and role scoping of family search, the blind-index lookup (no number in URLs or logs), "
        "verbal-consent evidence tied to the staff id, and cross-tenant refusal. Verifies CTL-12, CTL-15, CTL-16 and "
        "CTL-44. "
        "Done when: E06-S09-AC2, AC3 and AC4 are confirmed with no open high finding.",
        3,
        [2, 3, 4],
        ["T02", "T03"],
    ),
    T(
        "DOC",
        "Document desk family search and the consent method",
        "Update `docs/api/staff-api.md` for `POST /api/v1/persons/search` by mobile and the `consent_method` field. "
        "Done when: the guide matches the OpenAPI for E06-S09-AC1 and AC2.",
        1,
        [1, 2],
        ["T03"],
        BEE,
    ),
    T(
        "QA",
        "Automate desk family criteria including performance, scope, isolation and accessibility",
        f"Integration tests ({PG}): search result content (AC1) plus the p95 perf test; both consent methods (AC2); a "
        "chain user of branch A sees what the role allows and never another tenant (AC3); the cross-tenant case in the "
        "isolation suite (AC4). Playwright `apps/web/tests/e2e/family-panel.spec.ts` with "
        f"{A11Y_TEST_EN} (AC5). "
        "Done when: E06-S09-AC1 to AC5 pass.",
        8,
        [1, 2, 3, 4, 5],
        ["T03", "T05"],
    ),
)

S10 = story(
    "E06-S10",
    T(
        "DB",
        "Keep the fixed relationship codes on `family_links`",
        "Confirm revision 0013 creates the `family_links.relationship` CHECK with exactly the fixed codes of data LLD "
        "3.5 (`self`, `spouse`, `child`, `parent`, `sibling`, `grandparent`, `other`), which every tenant shares; "
        "tenants change only labels and which codes are offered, never the codes, so no schema change is made. "
        "Done when: E06-S10-AC1 and AC4 (codes cannot be added) hold in `test_migrations.py::test_relationship_codes`.",
        1,
        [1, 4],
        ["E06-S01-T01"],
    ),
    T(
        "BE",
        "Validate and serve family settings: relationship labels and offered codes, member limit 1-6, over-limit count",
        "Add `FamilySettings` (Pydantic) to `apps/backend/src/clinic/platform/domain/settings.py` under "
        "`clinic_settings.settings_doc` keys `family.relationships` (per fixed code: offered flag and English and "
        "Hindi label) and `family.max_members`; defaults on `tenant.created`: all seven codes offered, limit 6. "
        "`PATCH /api/v1/tenant/settings` (If-Match) refuses a limit outside 1-6 with `VALIDATION_ERROR` citing "
        "ABDM-1124, refuses a label without both languages, refuses any unknown or renamed code, and keeps the code on "
        "existing links when a code stops being offered (it is only removed from new additions); when the limit is "
        "lowered keeps existing links and returns `accounts_over_limit` (count of holders above it). Emits "
        "`tenant.settings_changed`; audit action `settings.family.updated`. " + AUDIT + " "
        "Done when: E06-S10-AC1 to AC5 pass `apps/backend/tests/integration/test_family_settings.py`.",
        6,
        [1, 2, 3, 4, 5],
        ["T01", "P2-S06-T03"],
    ),
    T(
        "FE",
        "Wire the family settings read and update in the staff console",
        "Add the settings schema and mutation with If-Match to `apps/web/features/settings/api.ts`; map 412 to "
        "`changed by someone else` and field errors to the form. "
        "Done when: Vitest tests cover E06-S10-AC2 and AC4 error mapping.",
        2,
        [2, 4],
        ["T02"],
        FEE,
    ),
    T(
        "FE",
        "Build the family section of `/settings/general`",
        "Build `apps/web/features/settings/family-settings.tsx`: the seven fixed relationship codes with English and "
        "Hindi label fields and an Offered switch each (no add or rename), member limit 1-6, and the over-limit account "
        f"count after saving; {A11Y_R1STAFF}. "
        "Done when: E06-S10-AC1 to AC4 are visible and editable by a Branch admin.",
        4,
        [1, 2, 3, 4],
        ["T03"],
        UI,
    ),
    T(
        "DOC",
        "Document the family tenant settings",
        "Update the settings reference in `docs/api/staff-api.md` (fixed codes, offered flags, bilingual labels, "
        "defaults, 1-6 range, lowering behaviour). "
        "Done when: the reference matches E06-S10-AC1 to AC4.",
        1,
        [1, 2, 3, 4],
        ["T02"],
        BEE,
    ),
    T(
        "QA",
        "Automate family settings criteria",
        f"Integration tests ({PG}): a new tenant has the seven fixed codes offered and limit 6 (AC1); 8 refused (AC2); "
        "lowering to 4 with holders at 5 keeps members, blocks additions and reports the count (AC3); a label without "
        "Hindi refused, a new or renamed code refused, and a code switched off keeps existing links (AC4); audit row "
        "(AC5). Playwright `apps/web/tests/e2e/family-settings.spec.ts`. "
        "Done when: E06-S10-AC1 to AC5 pass.",
        4,
        [1, 2, 3, 4, 5],
        ["T02", "T04"],
    ),
)

TASKS = S06 + S07 + S08 + S09 + S10
