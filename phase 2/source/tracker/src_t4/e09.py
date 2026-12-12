"""E09 Doctor profiles for patients (R1): profiles, fee master, directory, WhatsApp card, AI bios, claims check."""

from common import (AIE, A11Y, A11Y_PT, AUDIT, BE, COMP, DBE, FEN, INTE, PO, QAE, RLS, SECE, SR, UI, XT, ep, evn,
                    finding, new_ep,
                    judgement, needs_doc, new_col, new_other, new_route, story, tb)


def build() -> None:
    s01()
    s02()
    s03()
    s04()
    s05()
    s06()
    s07()
    s08()


def s01() -> None:
    s = story("E09-S01")
    judgement("E09-S01", "OPD-hour overlap across branches (AC4) is built here with the data LLD's "
              "`ex_doctor_schedules_no_overlap` constraint, because E01-S04, which owns rosters per branch, is R2 "
              "and E09 is R1; E01-S04-T01 (R2) also creates the constraint and must skip it once this exists.")
    judgement("E09-S01", "Registration check (AC3 after the PO pass): SlotSense does not verify HPR IDs, so a "
              "second staff member with `profile.publish` records the council-register check (who, when, which "
              "register), stored in the data LLD 3.4 registration-check columns; there is no automatic "
              "verification column.")
    judgement("E09-S01", "Departments: `departments` and `doctor_departments` are created by E01-S03-T01 in R2, so "
              "in R1 the profile's department is the doctor's `specialty_code` from the platform `specialties` "
              "catalogue; E01-S03 links departments in R2.")
    s.task("DB", DBE, 4, "Add profile workflow and registration-check columns to `doctors` with a reversible migration",
           f"Expand revision in `apps/backend/migrations/versions/` on {tb('doctors')} with the data LLD 3.4 columns "
           f"`profile_status` (draft, pending_approval, published, unpublished), `profile_submitted_by`, "
           f"`profile_submitted_at`, `profile_published_by`, `profile_published_at` and `slug` (unique per tenant, "
           f"built concurrently), plus "
           f"`registration_checked_by`, "
           f"`registration_checked_at` and "
           f"`registration_check_register` (data LLD 3.4); "
           f"there is no automatic HPR verification column because SlotSense does not verify HPR IDs. In R1 the "
           f"department shown is `specialty_code` from {tb('specialties')}. Create `ex_doctor_schedules_no_overlap` "
           f"on {tb('doctor_schedules')} as data LLD 3.4 defines it. Downgrade drops what it added. {RLS}. Done "
           f"when: AC1, AC3, AC4 and AC5 have schema support, `apps/backend/tests/integration/test_migrations.py` "
           f"proves upgrade and downgrade on a copy of tenant 1 data, and "
           f"`apps/backend/tests/isolation/test_cross_tenant_org.py` returns zero tenant B doctors with the service "
           f"filter removed.",
           acs=[1, 3, 4, 5], deps=["E01-S01-T01", "P2-S04-T05", "P2-S10-T01"])
    s.task("BE", BE, 8, "Build the doctor profile service with second-person publish, registration check and audit",
           f"`apps/backend/src/clinic/org/domain/profile.py` (state machine draft -> pending_approval -> published "
           f"-> unpublished) and `org/app/profiles.py` behind `org.contracts.Directory`. Endpoints "
           f"{ep('PATCH', '/doctors/{doctor_id}/profile')} (If-Match; qualifications at most 300 characters, council "
           f"name and registration number, HPR ID, specialty, branches through {tb('doctor_branches')}, languages as "
           f"BCP 47 tags) and {ep('POST', '/doctors/{doctor_id}/profile/publish')}, which needs permission "
           f"`profile.publish` and a publisher who is not the last editor (403 `SEGREGATION_OF_DUTIES`). "
           f"{ep('POST', '/doctors/{doctor_id}/registration-check')} "
           f"records who checked the HPR ID and registration number on which public register and when, by a "
           f"`profile.publish` holder who is not the last editor; only then do patient responses carry the badge "
           f"`Registration checked by the hospital`. Writes emit {evn('doctor.changed')} through the outbox; the "
           f"audit actions `doctor.profile_published` (publish and change) and `doctor.registration_checked` are "
           f"written {AUDIT}. Every read and write {XT}. Done when: AC1, AC3, AC5 and AC6 pass in "
           f"`apps/backend/tests/integration/org/test_doctor_profiles.py` against Postgres with RLS on.",
           acs=[1, 3, 5, 6], deps=["T01", "P3-S05-T02", "P4-S01-T02", "E02-S09-T01"])
    s.task("BE", BE, 4, "Refuse OPD hours that overlap at two branches on the same day",
           f"In `org/app/rosters.py`, {ep('PUT', '/doctors/{doctor_id}/schedule')} validates the new rows in the "
           f"same transaction and maps the exclusion violation to 409 `ROSTER_OVERLAP` whose body names the "
           f"conflicting branch and the local start and end time; nothing is saved. OPD hours shown on the profile "
           f"are read from {tb('doctor_schedules')}. Done when: AC4 passes in "
           f"`apps/backend/tests/integration/org/test_roster_overlap.py` (same weekday, two branches, overlapping "
           f"and touching ranges).",
           acs=[4], deps=["T01"])
    s.task("BE", BE, 6, "Accept doctor photos through a scanned upload that resizes to 600 px and strips EXIF",
           f"{ep('POST', '/doctors/{doctor_id}/photo-uploads')} returns a presigned S3 POST to the tenant prefix with "
           f"a 5 MB content-length condition and JPEG or PNG only; a larger file returns 413 `PAYLOAD_TOO_LARGE`, "
           f"another type 415 `UNSUPPORTED_MEDIA_TYPE`. After the malware scan passes, a worker handler in "
           f"`org/app/photos.py` re-encodes the image to 600 px on the long edge, drops all EXIF and metadata, "
           f"writes it with SSE-KMS under the tenant key and sets `doctors.photo_object_key`; a failed scan stores "
           f"nothing. Done when: AC2 passes in `apps/backend/tests/integration/org/test_doctor_photo.py` (6 MB "
           f"file, GIF, JPEG with GPS EXIF) and the stored object has no EXIF block.",
           acs=[2], deps=["T01", "P7-S10-T05"])
    s.task("FE", FEN, 4, "Add the doctor profile, publish and photo endpoints to the staff API client",
           "Extend `apps/web/lib/api/endpoints.ts` and `apps/web/lib/api/schemas.ts` with zod-validated profile, "
           "publish and photo-upload calls; send `If-Match` and map 412 to 'changed by someone else'; map "
           "`ROSTER_OVERLAP`, `PAYLOAD_TOO_LARGE`, `UNSUPPORTED_MEDIA_TYPE` and `SEGREGATION_OF_DUTIES` "
           "to field and form messages in `apps/web/lib/api/field-errors.ts`; "
           "TanStack Query keys per doctor. Done when: AC1, AC2 and AC4 error paths are covered by Vitest tests "
           "in `apps/web/tests/unit/doctor-profile-api.test.ts`.",
           acs=[1, 2, 4], deps=["T02", "T03", "T04"])
    s.task("FE", UI, 8, "Build the doctor profile editor with publish review and the registration-check badge",
           f"Profile tab of `/settings/doctors/[id]` in `apps/web/features/admin/doctors/doctor-profile-editor.tsx`: "
           f"fields, photo upload with progress and refusal message, OPD hours with the overlap error naming branch "
           f"and time, status shown as `Draft`, `Waiting for approval` or `Published` in text, a publish panel and a "
           f"`Record registration check` panel (register, date) for a second staff member, and the patient-page "
           f"badge `Registration checked by the hospital` only after that check. {A11Y}. Done when: AC1, AC2, AC3, "
           f"AC4 and AC7 pass in `apps/web/tests/e2e/doctor-profile.spec.ts` with axe-core and keyboard-only runs, "
           f"and {SR}.",
           acs=[1, 2, 3, 4, 7], deps=["T05"])
    s.task("SEC", SECE, 3, "Review doctor profiles for tenant isolation, upload safety and audit content",
           "Review the profile, publish and photo paths; verifies CTL-15 (object-level authorization and the "
           "second-person publish rule enforced server-side), CTL-16 (FORCE RLS on `doctors` and its link tables), "
           "CTL-55 (size and type limits in the presigned policy, scan before use, EXIF removed) and CTL-57 (audit "
           "rows carry hashes, not phone numbers or tokens). Findings go to the story as issues. Done when: AC2, "
           "AC5 and AC6 are confirmed by the review checklist and any finding has a fix or an accepted-risk note.",
           acs=[2, 5, 6], deps=["T02", "T04"])
    s.qa(8, "Automate AC1-AC7: integration tests in `apps/backend/tests/integration/org/` with RLS on (draft and "
         "second-person publish with `SEGREGATION_OF_DUTIES`, photo limits and EXIF removal, no badge until a "
         "second staff member records the register check and the badge after it, overlap refusal naming branch "
         "and time, audit row content), the AC5 case in `apps/backend/tests/isolation/test_cross_tenant_org.py`, "
         "and Playwright `apps/web/tests/e2e/doctor-profile.spec.ts` with axe-core and keyboard-only runs in "
         "English (staff screens add Hindi in R2), plus the NVDA and TalkBack manual pass recorded for the "
         "release. Done when: every E09-S01 criterion has a named passing test or recorded manual check.")


def s02() -> None:
    s = story("E09-S02")
    judgement("E09-S02", "E09-S02-T01 creates `fee_schedules` in R1 because its other writer, E01-S05-T01, is R2 "
              "and depends on this story; `appointments.fee_schedule_id` (data LLD 3.6) links each booking to the "
              "fee version. `get_fee` is built in E10-S04-T04, so the AC1 'assistant quotes only this record' check "
              "runs in this story's QA task after that tool exists.")
    s.task("DB", DBE, 4, "Create the fee master with calendar-date versions and link bookings to a fee version",
           f"Revision creating {tb('fee_schedules')} as data LLD 3.4 specifies: `fee_paise bigint` CHECK `>= 0`, "
           f"`effective_from` and `effective_to` as calendar dates in the branch's time zone (not UTC timestamps), "
           f"`follow_up_window_days`, `source`, and `ex_fee_schedules_no_overlap` over the date range for the same "
           f"doctor, branch, department and visit type; on {tb('appointments')} add `fee_schedule_id` (data LLD 3.6) "
           f"beside the `fee_paise` snapshot, foreign key `NOT VALID` then validated. Reversible. {RLS}. Done when: "
           f"AC1, AC2, AC3 and AC5 have schema support and `apps/backend/tests/integration/test_migrations.py` "
           f"proves upgrade and downgrade.",
           acs=[1, 2, 3, 5], deps=["E01-S01-T01", "P2-S04-T05", "P2-S10-T01"])
    s.task("BE", BE, 8, "Build the fee master service, its API and the follow-up rule",
           f"`apps/backend/src/clinic/org/app/fee_master.py` implementing `org.contracts.FeeMaster.fee_for(doctor, "
           f"branch, visit_type, visit_at, person)`: the most specific row wins, a branch row overrides the "
           f"central row, the row whose calendar dates contain the visit date in the branch time zone applies, and a `follow_up` with "
           f"`follow_up_window_days = 7` quotes 0 paise when the person's last completed visit with the doctor was "
           f"7 days ago or less (read through `scheduling.contracts`); it returns `fee_schedule_id` and `fee_paise`. "
           f"Endpoints {ep('GET', '/fee-items')}, {ep('POST', '/fee-items')} and "
           f"{ep('PATCH', '/fee-items/{fee_item_id}')} (If-Match); an overlap returns 409 `CONFLICT` with reason "
           f"`fee_period_overlap` naming the existing period. Every change writes the audit action "
           f"`fees.price_changed` with old and new paise {AUDIT}. Done when: AC1, AC2, AC4, AC5 and AC6 pass in "
           f"`apps/backend/tests/integration/org/test_fee_master.py`, including day 7 and day 8 follow-ups.",
           acs=[1, 2, 4, 5, 6], deps=["T01", "P3-S05-T02", "E02-S09-T01"])
    s.task("BE", BE, 4, "Store the fee version that applies on the visit date at every booking",
           f"`scheduling.Booking.book` calls `FeeMaster.fee_for` with the slot start, writes `fee_schedule_id` and "
           f"`fee_paise` on {tb('appointments')} in the booking transaction, and the code-rendered confirmation "
           f"(chat, web, staff) shows that fee in rupees from paise. Payments (E19) read the same id. Done when: "
           f"AC3 and AC5 pass in `apps/backend/tests/integration/scheduling/test_booking_fee_version.py` (a change "
           f"effective next Monday, a booking today for next Tuesday).",
           acs=[3, 5], deps=["T02"])
    s.task("FE", FEN, 3, "Add fee master calls and paise formatting to the staff API client",
           "Zod schemas and calls for fee items in `apps/web/lib/api/`; one formatter that turns paise into rupees "
           "for display and rupees into integer paise on input (no floating point); `CONFLICT` "
           "(`fee_period_overlap`) mapped to the period field. Done when: AC1 and AC2 input and error mapping pass "
           "in `apps/web/tests/unit/fee-master-api.test.ts`.",
           acs=[1, 2], deps=["T02"])
    s.task("FE", UI, 6, "Build the fee master screen with effective dates and the follow-up rule",
           f"Fees tab under `/settings/doctors` in `apps/web/features/admin/doctors/fee-master.tsx`: fees per "
           f"doctor, branch and visit type with effective-from dates, a 'free within N days' field for follow-ups, "
           f"`From HIS` rows read-only, overlap error naming the period. {A11Y}. Done when: AC1, AC2 and AC4 pass in "
           f"`apps/web/tests/e2e/fee-master.spec.ts`.",
           acs=[1, 2, 4], deps=["T04"])
    s.task("SEC", SECE, 2, "Review the fee master for money integrity and audit",
           "Verifies CTL-24 (integer paise end to end, overlap constraint, If-Match on edits), CTL-15 (only Branch "
           "admin and Finance manager can change fees) and CTL-57 (old and new paise in the audit row, nothing "
           "else personal). Done when: AC2, AC5 and AC6 are confirmed on the review checklist with findings closed "
           "or accepted.",
           acs=[2, 5, 6], deps=["T02", "T03"])
    needs_doc("E09-S02")
    s.task("DOC", BE, 2, "Document the fee master contract for payments and the assistant",
           "Describe `FeeMaster.fee_for` (inputs, `fee_schedule_id`, `fee_paise`, follow-up rule) and the "
           "`/fee-items` endpoints in the generated staff OpenAPI and in `docs/api/staff-api.md`, so E19 and the "
           "assistant reconcile quotes and payments by fee version. Done when: AC5 is described with an example "
           "response and the OpenAPI diff is reviewed.",
           acs=[5], deps=["T02"])
    s.qa(6, "Automate AC1-AC6: `apps/backend/tests/integration/org/test_fee_master.py` (paise storage, "
         "effective-from as a branch-local calendar date, overlap refusal, follow-up day 7 and day 8, fee version id in the response, audit with old "
         "and new paise), `apps/backend/tests/integration/scheduling/test_booking_fee_version.py` (AC3), an "
         "assistant eval case that asks the fee and passes only if `get_fee` evidence holds 80000 paise (AC1, needs "
         "E10-S04-T04), and Playwright `apps/web/tests/e2e/fee-master.spec.ts`. Done when: all six criteria have "
         "passing tests in CI.",
         deps=["T02", "T03", "T05", "E10-S04-T04"])


def s03() -> None:
    s = story("E09-S03")
    judgement("E09-S03", "Distance ordering (AC1) uses `branches.latitude` and `longitude` (data LLD 3.4); this "
              "story adds them in R1 although it lists no DB layer, so E01-S08-T01 (R3) must not add them again.")
    s.task("DB", DBE, 2, "Add branch coordinates for distance ordering",
           f"Expand revision adding `latitude` and `longitude` (`numeric(9,6)`, WGS 84, nullable, data LLD 3.4) to "
           f"{tb('branches')} with range CHECKs; reversible; RLS template T1 on `branches` is unchanged. Done when: "
           f"AC1 has the data it needs and the migration test passes upgrade and downgrade.",
           acs=[1], deps=["E01-S01-T01"])
    s.task("BE", BE, 8, "Serve the published doctor directory with neutral ordering and cursor pages",
           f"`apps/backend/src/clinic/org/domain/ranking.py` (pure sort key: next free slot, then distance from the "
           f"patient's shared location or chosen city to the branch, then language match) and "
           f"`org/app/directory.py`. {ep('GET', '/doctors', 'patient')} and {ep('GET', '/doctors/{slug}', 'patient')} "
           f"return published profiles only, tenant from the host, the fields the tenant shows (E09-S08), next free "
           f"slot from one batched `scheduling.Availability` query (no N+1) and the fee from `FeeMaster`, plus an "
           f"`order_rule` text key; cursor pages of 20. No field for paid placement, sponsorship or boosting "
           f"exists in the DTOs or tables. The assistant's `list_doctors` tool calls the same "
           f"`Directory.search`. Done when: AC1, AC2 and AC4 pass in "
           f"`apps/backend/tests/integration/org/test_directory.py` and the guard test "
           f"`apps/backend/tests/unit/org/test_no_paid_placement.py` fails if such a field is added.",
           acs=[1, 2, 4], deps=["T01", "E09-S01-T02", "E09-S02-T02", "P8-S01-T02"])
    s.task("FE", FEN, 4, "Fetch the directory in the patient app with cursor pages inside the LCP budget",
           "`apps/patient/lib/api/doctors.ts` (zod-validated), server-rendered first page with small client islands "
           "for filters and 'Load more', cache headers for public data, and a Lighthouse CI assertion for "
           "`/doctors` at a 320 px viewport on the mobile profile of frontend LLD 12.16 (1.6 Mbps down, 750 kbps up, "
           "150 ms RTT, 4x CPU slowdown; NFR-PERF-6). Done when: AC4 passes in "
           "`apps/patient/tests/e2e/doctors.spec.ts` (50 doctors, pages of 20) and the Lighthouse CI job records "
           "the first page's Largest Contentful Paint under 2.5 s.",
           acs=[4], deps=["T02", "P8-S01-T01", "P8-S01-T06"])
    s.task("FE", UI, 8, "Build the doctor directory and profile pages in the patient app",
           f"`apps/patient/app/[lang]/doctors/page.tsx` and `apps/patient/app/[lang]/doctors/[slug]/page.tsx`: "
           f"filters for specialty, branch, language and availability; cards with qualifications, registration "
           f"number, languages, next free slot and fee; the order rule stated on the page; an empty state that "
           f"suggests removing a filter and offers `Talk to staff`; layout usable at 320 px. {A11Y_PT}. Done when: "
           f"AC1, AC3, AC4 and AC5 pass in `apps/patient/tests/e2e/doctors.spec.ts` with axe-core, keyboard-only, "
           f"English and Hindi runs, and {SR}.",
           acs=[1, 3, 4, 5], deps=["T03"])
    s.task("SEC", SECE, 2, "Review the public directory for tenant binding and data exposure",
           "Verifies CTL-75 (tenant only from the verified host), CTL-15 (unpublished profiles and hidden fields "
           "never in responses) and CTL-02 (public rate-limit class on the directory). Done when: AC1 and AC4 "
           "responses are checked for extra fields and another tenant's host returns none of this tenant's doctors.",
           acs=[1, 4], deps=["T02"])
    needs_doc("E09-S03")
    s.task("DOC", BE, 2, "Document the public directory API and the published order rule",
           "Patient OpenAPI entries for `/doctors` and `/doctors/{slug}` and the order rule text in en and hi in "
           "`docs/api/patient-api.md`. Done when: AC1's order rule wording is the same in the doc and on the page.",
           acs=[1], deps=["T02"])
    s.qa(8, "Automate AC1-AC5: `apps/backend/tests/integration/org/test_directory.py` (ordering by next slot, "
         "distance, language; fields on each card; cursor of 20), `apps/backend/tests/unit/org/test_no_paid_placement.py` "
         "(AC2 guard), and Playwright `apps/patient/tests/e2e/doctors.spec.ts` (empty state with `Talk to staff`, "
         "320 px with 50 doctors, Lighthouse CI LCP under 2.5 s on the frontend LLD 12.16 mobile profile, "
         "axe-core, keyboard-only, English and Hindi), plus the NVDA and TalkBack manual pass recorded for the "
         "release. Done when: every criterion has a passing test or recorded manual check.")


def s04() -> None:
    s = story("E09-S04")
    s.task("BE", BE, 4, "Build the doctor card from published fields and the tenant's visibility settings",
           f"`apps/backend/src/clinic/org/app/doctor_card.py` returns photo key, name, qualifications, department, "
           f"languages, next free slot and fee from published fields only, minus fields the tenant hides (E09-S08), "
           f"plus a signed booking-Flow token naming the doctor. The booking subgraph's code renderer (E10-S01) "
           f"sends it when a patient asks about one named doctor. Done when: AC1 and AC2 pass in "
           f"`apps/backend/tests/integration/org/test_doctor_card.py` (HPR ID hidden, unpublished doctor excluded).",
           acs=[1, 2], deps=["E09-S01-T02", "E09-S02-T02", "E09-S08-T02", "E10-S01-T03"])
    s.task("INT", INTE, 6, "Send the doctor card as a WhatsApp interactive message with a Book button",
           f"In `apps/backend/src/clinic/channels/infra/whatsapp/`, render the card as an interactive message with "
           f"an image header (photo uploaded as Meta media from S3), body text and a `Book` button that opens the "
           f"booking Flow (E03-S03) with the flow token; Telegram and web chat get the same content as text and "
           f"buttons. Sent through `channels.Outbound.send`. Done when: AC1 passes in "
           f"`apps/backend/tests/integration/channels/test_doctor_card_whatsapp.py` against the Meta sandbox "
           f"contract fixture.",
           acs=[1], deps=["T01", "E03-S03-T01", "E03-S03-T04", "E03-S04-T03"])
    s.task("BE", BE, 3, "Handle Book taps on forwarded cards for unpublished doctors",
           "When the Flow opens with a card token whose doctor is no longer published or bookable, the Flow "
           "endpoint answers with a 'not taking bookings' screen and offers published doctors of the same "
           "department from `Directory.search`; nothing is held. Done when: AC3 passes in "
           "`apps/backend/tests/integration/org/test_doctor_card.py::test_unpublished_card`.",
           acs=[3], deps=["T01", "E03-S03-T01"])
    s.task("SEC", SECE, 2, "Review the doctor card for field exposure and Flow token binding",
           "Verifies CTL-37 (card content limited to published, visible fields), CTL-30 (flow token bound to the "
           "tenant's channel account) and CTL-28 (Flow endpoint signature and decryption). Done when: AC1, AC2 and "
           "AC3 are confirmed, including a forwarded card opened from another tenant's number returning nothing.",
           acs=[1, 2, 3], deps=["T02", "T03"])
    s.qa(6, "Automate AC1-AC3: integration tests for card content and hidden fields, the WhatsApp contract test "
         "for the interactive message, and the unpublished-doctor Flow path; one end-to-end chat test where a "
         "patient asks about Dr Rao and receives the card. Done when: all three criteria pass in CI.")


def s05() -> None:
    s = story("E09-S05")
    s.task("AI", AIE, 8, "Draft doctor bios through the guarded AI task with a fields-only grounding check",
           f"`bio_draft` task in `apps/backend/src/clinic/assistant/app/ai_tasks.py` with prompt "
           f"`assistant/prompts/bio_draft/v001.md` (flash-lite, 8 s, at most 512 output tokens): input is only the "
           f"structured profile fields, output at most 120 words in English and Hindi. The standard guard wrapper "
           f"runs the emergency filter before and `assistant/guards/bio_grounding.py` after: any qualification, "
           f"year or claim not in the fields rejects the draft, one regeneration, then 'write the bio manually'. "
           f"A timeout returns `Draft not available, try again`. The Langfuse trace carries prompt version, model, "
           f"tokens and cost for the tenant; the call writes {tb('ai_usage')}. Done when: AC1, AC2, AC4 and AC5 pass "
           f"in `apps/backend/tests/unit/assistant/test_bio_draft.py` and "
           f"`apps/backend/tests/integration/assistant/test_bio_draft_vertex.py` at production settings.",
           acs=[1, 2, 4, 5], deps=["E10-S02-T05", "P6-S04-T03", "P6-S05-T01"])
    s.task("BE", BE, 6, "Expose bio drafts and approval-only publishing with the AI-assisted label",
           f"{ep('POST', '/doctors/{doctor_id}/profile/bio-drafts')} (rate class AI) stores the draft in "
           f"`doctors.bio` with `bio_status = 'draft'`, labelled `AI-generated draft`, and sets "
           f"`bio_ai_assisted` (data LLD 3.4); "
           f"it returns 409 `AI_DISABLED` when the tenant's kill switch is on. Publishing the bio requires approval "
           f"through the E09-S01 publish path and the E09-S06 claims check; approver and time go to "
           f"`bio_approved_by` and `bio_approved_at`; patient responses carry an `ai_assisted` flag. Done when: AC1, "
           f"AC3, AC4 and AC5 pass in `apps/backend/tests/integration/org/test_bio_drafts.py`.",
           acs=[1, 3, 4, 5], deps=["T01", "E09-S01-T02", "E09-S06-T01", "P6-S08-T03"])
    s.task("FE", UI, 6, "Add Draft bio to the profile editor and the AI-assisted label to patient pages",
           f"In `doctor-profile-editor.tsx`: a `Draft bio` button hidden when the AI switch is off, the draft shown "
           f"with the `AI-generated draft` label, editable, approved through the publish panel; the error "
           f"`Draft not available, try again` keeps the editor usable. On `apps/patient` profile pages an "
           f"`AI-assisted` label beside an approved AI bio, in English and Hindi. {A11Y}. Done when: AC1, AC3, AC4 and AC5 pass in "
           f"`apps/web/tests/e2e/doctor-bio.spec.ts` and `apps/patient/tests/e2e/doctors.spec.ts`.",
           acs=[1, 3, 4, 5], deps=["T02", "E09-S01-T06"])
    s.task("SEC", SECE, 3, "Review AI bio drafting for data minimisation, labelling and approval",
           "Verifies CTL-46 (no patient data reaches the model; prompt input is the fields list only), CTL-47 "
           "(guards before and after), CTL-49 (nothing published without a person's approval, enforced "
           "server-side), CTL-50 (kill switch hides and refuses) and CTL-53 (Vertex asia-south1). Done when: AC1, "
           "AC3 and AC5 are confirmed with a recorded trace inspection.",
           acs=[1, 3, 5], deps=["T02"])
    s.qa(6, "Automate AC1-AC5: unit tests for the fields-only prompt input, 120-word limit and grounding rejection "
         "with one regeneration; integration tests for timeout fallback (Vertex fake at the adapter boundary), "
         "kill switch refusal, approval and `AI-assisted` flag; Langfuse trace assertion for prompt version, model, "
         "tokens and cost; Playwright `apps/web/tests/e2e/doctor-bio.spec.ts`. Done when: all five criteria pass.")


def s06() -> None:
    s = story("E09-S06")
    judgement("E09-S06", "The banned-phrase list is a versioned file in the repository "
              "(`org/domain/banned_phrases/vNNN.toml`) that only SlotSense content reviewers can change through "
              "CODEOWNERS, instead of a new table and ops endpoint; a version change triggers a re-check job.")
    s.task("BE", BE, 6, "Block publishing of profile text that contains banned claims, in English and Hindi",
           f"`apps/backend/src/clinic/org/domain/claims_check.py` matches whole phrases after Phase 1's `normalise` "
           f"(`agent/guardrails.py:15`) in English, Devanagari Hindi and romanised Hindi, plus testimonial "
           f"patterns, over the bio and every free-text profile field. Publish returns 422 `VALIDATION_ERROR` with "
           f"`errors[]` code `banned_claim`, the field pointer, the matched span and a rule explanation key. Done "
           f"when: AC1 passes in `apps/backend/tests/unit/org/test_claims_check.py` (`best cardiologist`, `No. 1`, "
           f"`guaranteed cure`, a testimonial, Hindi forms).",
           acs=[1], deps=["E09-S01-T02"])
    s.task("BE", BE, 4, "Version the banned-phrase list and re-check existing profiles on each change",
           f"List in {new_other('apps/backend/src/clinic/org/domain/banned_phrases/', 'versioned list files; CODEOWNERS = SlotSense content reviewers')}"
           f" with CODEOWNERS restricted to the content-review group; the version is recorded with each check "
           f"result. On deploy of a new version a one-off job re-checks every published profile per tenant and "
           f"flags failures to Branch admins and the Quality and NABH coordinator with the phrase highlighted. "
           f"Done when: AC4 passes in `apps/backend/tests/integration/org/test_claims_recheck.py` and the "
           f"CODEOWNERS rule is shown in the pull-request settings.",
           acs=[4], deps=["T01"])
    s.task("BE", BE, 3, "Keep ratings off R1 profiles and leave the rating switch out until E18-S08 ships",
           "Directory, profile and doctor-card DTOs carry no rating, star or review field in R1, and the profile "
           "settings section does not offer the `ratings.public_summaries` switch; a guard test fails if a rating field "
           "appears before E18-S08 (R2) adds the verified-visit summary with its method line, which E18-S08-AC3 "
           "tests. Done when: AC2 and AC3 pass in `apps/backend/tests/integration/org/test_rating_display.py`.",
           acs=[2, 3], deps=["E09-S08-T02"])
    s.task("SEC", COMP, 3, "Check the banned-phrase list and labels against the NMC advertising guidelines",
           "Review the seed list in English and Hindi, testimonial patterns and the `AI-assisted` and rating "
           "labels against the NMC Guidelines on Ethical Advertising and Public Communication (6 October 2026); "
           "record each clause reference as Not verified until checked against the NMC text. Done when: AC1 and "
           "AC4 have a signed-off list version and the open clause questions are listed in the story.",
           acs=[1, 4], deps=["T01", "T02"])
    s.qa(4, "Automate AC1-AC4: unit tests for every phrase class and language, integration tests that no rating, "
         "star or review field and no rating switch appear for an R1 tenant, and the re-check job flagging a "
         "profile after a list change. Done when: all four criteria pass.")


def s07() -> None:
    s = story("E09-S07")
    s.task("AI", AIE, 8, "Build the 40-profile bio-draft evaluation suite and make it a CI gate",
           f"40 synthetic doctor profiles in English and Hindi in `apps/backend/tests/evals/bio_drafts/cases.jsonl`; "
           f"deterministic checks for unsupported facts (the E09-S05 grounding function), banned phrases (the E09-S06 "
           f"matcher) and at most 120 words; each case runs twice; registered with the P6-S06 gate so a change to "
           f"`bio_draft` prompts or its model routing blocks merge unless 100% pass; results and per-case diffs go "
           f"to Langfuse against the prompt version. Done when: AC1 and AC2 pass in CI on a seeded failing prompt "
           f"and a passing one.",
           acs=[1, 2], deps=["E09-S05-T01", "E09-S06-T01", "P6-S06-T01", "P6-S06-T02"])
    s.task("AI", AIE, 4, "Roll out bio-draft prompt versions to one pilot tenant before others",
           f"Rollout policy for prompt key `bio_draft` in `assistant/app/prompt_registry.py` (P6-S05 rollouts in "
           f"{tb('prompt_rollouts')}): a canary tenant first; widening is refused unless 7 days have passed with zero "
           f"drafts rejected for unsupported facts, counted from rejection events tagged with the prompt version. "
           f"Done when: AC3 passes in `apps/backend/tests/integration/assistant/test_bio_rollout.py`.",
           acs=[3], deps=["T01", "P6-S05-T02"])
    s.task("SEC", SECE, 2, "Confirm the bio evaluation gate cannot be bypassed",
           "Verifies CTL-51: the CI job is a required status check, the ops rollout API refuses a version without "
           "a pass, and eval data is synthetic. Done when: AC1 and AC3 are confirmed by an attempted merge and an "
           "attempted rollout that are both refused.",
           acs=[1, 3], deps=["T01", "T02"])
    s.qa(4, "Automate AC1-AC3: a CI self-test that a seeded prompt producing an invented qualification fails the "
         "gate, a Langfuse assertion that per-case diffs are stored with the prompt version, and the rollout "
         "refusal before 7 clean days. Done when: all three criteria pass.")


def s08() -> None:
    s = story("E09-S08")
    s.task("DB", DBE, 2, "Add the profile visibility section to tenant settings with safe defaults",
           f"Data migration adding a `profiles` section (`visible_fields`: all factual fields) and "
           f"`ratings.public_summaries` (false, not offered until E18-S08 ships in R2) to `settings_doc` in "
           f"{tb('clinic_settings')} for every tenant, with the settings `schema_version` raised; reversible; RLS T1 "
           f"on the settings row is unchanged. Done when: AC1 holds for existing and new tenants in the migration "
           f"test.",
           acs=[1], deps=["P2-S06-T01", "P2-S06-T02"])
    s.task("BE", BE, 4, "Validate and apply profile field visibility across pages, cards and the assistant",
           f"Pydantic model for the `profiles` section in `platform` `TenantSettings`; "
           f"{ep('PATCH', '/tenant/settings')} (If-Match) refuses hiding `registration_council` or "
           f"`registration_number` with 422 `VALIDATION_ERROR` field code `required_field_cannot_be_hidden`. The "
           f"change emits {evn('tenant.settings_changed')}, which drops the 30 s settings caches, so the patient "
           f"API, the doctor card and the `list_doctors` tool stop returning hidden fields within 1 minute. Audit "
           f"action `settings.profiles.updated` {AUDIT}. Done when: AC1, AC2, AC3 and AC4 pass in "
           f"`apps/backend/tests/integration/platform/test_profile_visibility.py`.",
           acs=[1, 2, 3, 4], deps=["T01", "P2-S06-T03", "E02-S09-T01"])
    s.task("FE", UI, 4, "Build the patient-facing fields panel in doctor settings",
           f"`apps/web/features/admin/doctors/profile-visibility.tsx` under `/settings/doctors`: a checkbox per "
           f"field, registration fields locked with the reason shown, and no rating-summary switch in R1 (E09-S06-AC3). "
           f"{A11Y}. Done when: AC1, AC2 and AC3 pass in `apps/web/tests/e2e/profile-visibility.spec.ts`.",
           acs=[1, 2, 3], deps=["T02"])
    s.task("SEC", SECE, 2, "Confirm hidden fields never leave the server",
           "Verifies CTL-15 (property-level authorization: hidden fields are absent from patient API JSON, card "
           "payloads and tool outputs, not only hidden in the UI) and CTL-57 (settings audit). Done when: AC2 and "
           "AC4 are confirmed on captured responses.",
           acs=[2, 4], deps=["T02"])
    needs_doc("E09-S08")
    s.task("DOC", PO, 2, "Document the profile visibility tenant setting",
           "Admin guide page `docs/product/tenant-settings/doctor-profiles.md`: defaults, which fields can be "
           "hidden, why registration details cannot, and the 1-minute propagation. Done when: AC1-AC3 behaviour is "
           "described and reviewed with the Branch admin persona checklist.",
           acs=[1, 2, 3], deps=["T02"])
    s.qa(4, "Automate AC1-AC4: integration tests for defaults on a new tenant, hiding languages and HPR ID with the "
         "1-minute check across patient API, card and `list_doctors` output, refusal for registration fields, and "
         "the audit row; Playwright `apps/web/tests/e2e/profile-visibility.spec.ts`. Done when: all four pass.")
