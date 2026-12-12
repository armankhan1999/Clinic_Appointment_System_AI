# Backlog criteria changed by the product-owner pass (baseline vs current), per story

## P1-S03
- P1-S03-AC1: one image tag built from `apps/backend` | the four services are deployed | each runs the same image with a different command, and `api` and `gateway` sit in separate ALB target groups chosen by host name: requests for `hooks.<product-domain>` reach only `gateway`, and `/api/*` on the app and tenant hosts reaches only `api` (backend LLD 7.1, frontend LLD 12.2)

## P2-S01
- P2-S01-AC3: allowed transitions `onboarding -> active -> suspended -> active`, `active` or `suspended` `-> offboarding`, and `offboarding -> closed` | an operator requests `closed -> active` | the API returns 409 `invalid_tenant_transition` and the status is unchanged

## P2-S02
- P2-S02-AC3: a code path queries a tenant table without a tenant context | it runs | the database raises an error instead of returning rows and rejects writes, and the API answers 500 problem+json code `tenant_context_missing` with no data, logged with the route

## P2-S04
- P2-S04-AC3: constraints that were global in Phase 1 (`patients.phone`, `patients.telegram_user_id`, `appointments.ref`, `clinic_info.topic`, lower(`staff_users.username`)) | the migration runs | each becomes unique per tenant (leading `tenant_id`), so two hospitals can each hold the same phone number; once the family model (E06) moves contacts to account holders, phone and Telegram uniqueness holds only on the account holder (per tenant and record group, on the phone blind index) and `patients.phone` is no longer unique, so family members can share a number

## P2-S05
- P2-S05-AC3: the tenant 1 migration: `tenant_id` added with a constant default, and backfills whose values differ per row run in keyset batches of 5,000 rows (Proposed) | it is interrupted and re-run | every existing row carries tenant 1's ID through the constant default with no row rewrite and no batches, the per-row backfills resume with no duplicate or skipped rows, and the application keeps serving reads during the run

## P2-S06
- P2-S06-AC6: the screen used with a keyboard and a screen reader | the admin moves through the fields | every control has a label, the inherited or overridden state is announced, and text contrast is at least 4.5:1; the screen-reader part is a manual NVDA and TalkBack pass that QA records for each release (NFR-A11Y-1), and the rest is automated in CI

## P2-S08
- P2-S08-AC4: Valkey is unreachable | a limit is checked | each process falls back to a local limiter at 1/N of the tenant limit (N = replica count), except OTP and sign-in limits, which fail closed (503 `service_unavailable` until Valkey is back), and an alert fires within 5 minutes

## P3-S01
- P3-S01-AC6: the login and callback pages in English (staff screens add Hindi in R2, frontend LLD 12.14) | they are used with a keyboard and a screen reader | every field and error is labelled and announced, focus is visible and contrast is at least 4.5:1; the screen-reader part is a manual NVDA and TalkBack pass that QA records for each release (NFR-A11Y-1), and the rest is automated in CI

## P3-S03
- P3-S03-AC3: the cut-over flag `LEGACY_PASSWORD_LOGIN=false` | it is set | the Phase 1 username and password endpoint returns 410 `legacy_login_disabled`, and setting the flag back to `true` restores local login within 5 minutes during the first 30 days (rollback path)

## P3-S08
- P3-S08-AC3: an operator | they try to approve their own request | the approval is refused with 403 `segregation_of_duties`

## P4-S05
- P4-S05-AC2: 50% of calls to one provider fail within 60 s (Proposed) | the next call is made | the breaker is open, the call fails fast with `provider_unavailable` (503 when an API caller sees it), and one probe is allowed every 30 s until a success closes it

## P4-S07
- P4-S07-AC5: a template variable is missing | the message is rendered | nothing is sent, the error names the template and variable, and the calling feature receives `template_render_failed` (422 when an API caller sees it)

## P5-S08
- P5-S08-AC6: the page used with a keyboard and a screen reader | a user reads component status | status is given in text as well as colour, and contrast is at least 4.5:1; the screen-reader part is a manual NVDA and TalkBack pass that QA records for each release (NFR-A11Y-1), and the rest is automated in CI

## P8-S01
- P8-S01-AC1: `apps/patient` built on Next.js 16 with the shared design-system package | a page loads | the browser talks only to its own origin: in production CloudFront routes `/api/*` on the patient host to the patient API (frontend decision FE-01), and the Next.js rewrite of `/api` is used only in local development (ADR-221)
- P8-S01-AC3: a mid-range Android phone on the Lighthouse CI mobile profile (frontend LLD 12.16: 1.6 Mbps down, 750 kbps up, 150 ms RTT, 4x CPU slowdown) | the booking page `/book` and a document link page `/d/[token]` load in Lighthouse CI | LCP is under 2.5 s at p75 (NFR-PERF-6) and first-load JavaScript is at most 100 KB compressed on each (Proposed, frontend LLD 12.16)
- P8-S01-AC5: keyboard-only and screen-reader use (NVDA and TalkBack) | the patient moves through the pages | focus is visible, landmarks and headings are announced and axe reports 0 serious or critical issues (NFR-A11Y-1); the screen-reader part is a manual NVDA and TalkBack pass that QA records for each release (NFR-A11Y-1), and the rest is automated in CI

## P8-S03
- P8-S03-AC6: the code entry screen | it is used with a screen reader | the input is labelled, accepts paste and one-time-code autofill, and errors are announced; the screen-reader part is a manual NVDA and TalkBack pass that QA records for each release (NFR-A11Y-1), and the rest is automated in CI

## P8-S04
- P8-S04-AC5: the widget | it is used with a keyboard and a screen reader | it can be opened, used and closed without a mouse, and new messages are announced; the screen-reader part is a manual NVDA and TalkBack pass that QA records for each release (NFR-A11Y-1), and the rest is automated in CI

## E01-S01
- E01-S01-AC5: the branch details screen in English (staff screens add Hindi in R2, frontend LLD 12.14) | it is used with a keyboard and a screen reader | every field has a label, errors are announced and contrast is at least 4.5:1; the screen-reader part is a manual NVDA and TalkBack pass that QA records for each release (NFR-A11Y-1), and the rest is automated in CI

## E01-S05
- E01-S05-AC6: the price list screen | it is used with a keyboard and a screen reader | table headers are announced, amounts are read as rupees and contrast is at least 4.5:1; the screen-reader part is a manual NVDA and TalkBack pass that QA records for each release (NFR-A11Y-1), and the rest is automated in CI

## E01-S06
- E01-S06-AC6: a new alert | it arrives in the console | it is announced to screen readers and shown in text as well as colour; the screen-reader part is a manual NVDA and TalkBack pass that QA records for each release (NFR-A11Y-1), and the rest is automated in CI

## E01-S08
- E01-S08-AC6: the results screen | it is used with a keyboard and a screen reader in English or Hindi | each slot is announced as doctor, branch, date and time, and contrast is at least 4.5:1; the screen-reader part is a manual NVDA and TalkBack pass that QA records for each release (NFR-A11Y-1), and the rest is automated in CI

## E02-S01
- E02-S01-AC6: the settings screen in English (staff screens add Hindi in R2, frontend LLD 12.14) | it is used with a keyboard and a screen reader | every control is labelled, errors are announced and contrast is at least 4.5:1; the screen-reader part is a manual NVDA and TalkBack pass that QA records for each release (NFR-A11Y-1), and the rest is automated in CI

## E02-S03
- E02-S03-AC6: the privacy menu in the patient web app | it is used with a screen reader | the withdraw control is labelled and the confirmation is announced; the screen-reader part is a manual NVDA and TalkBack pass that QA records for each release (NFR-A11Y-1), and the rest is automated in CI

## E02-S09
- E02-S09-AC1: new audit rows for tenant A | it is written | the writer only inserts them, and a sealer job (one per tenant, every minute, Proposed) adds each row to tenant A's hash chain within a few minutes of writing (rows older than 2 minutes are sealed in order, data LLD 5.7): `row_hash` is SHA-256 of the previous sealed row's hash plus the row's canonical JSON (RFC 8785), and the chain sequence has no gap
- E02-S09-AC2: 50 concurrent writes for tenant A | they commit | the chain has no fork or gap (one sealer per tenant orders the rows, so writers take no per-tenant lock) and the write overhead is under 5 ms at p95 (Proposed)

## E05-S04
- E05-S04-AC1: a draft price book with per-facility prices, per-facility allowances (WhatsApp conversations, AI voice minutes) and overage rates in micros of a rupee (shown and invoiced in paise) | an ops user submits it | a second ops user must approve it before it is published (two-person rule), and it takes effect from a set date
- E05-S04-AC3: a price or fee that is negative or not a whole number of paise, or an overage rate that is negative or not a whole number of micros | it is saved | the API returns 422 naming the field

## E05-S06
- E05-S06-AC4: a logo upload | it is over 512 KB, not PNG or SVG, or flagged by the malware scan | it is rejected (413 `payload_too_large` over 512 KB, 415 `unsupported_media_type` for any type other than PNG or SVG, 422 when the malware scan flags it) and nothing is stored; accepted SVGs are sanitised (scripts and external references removed) and every logo is optimised so the rendered file is at most 200 KB (same rule as E03-S10-AC2)

## E05-S07
- E05-S07-AC1: a delivered WhatsApp utility message (P4-S07) | its status is processed | exactly one `usage_events` row is written with tenant, facility, meter `whatsapp_message`, category `utility`, quantity 1, provider cost in micros of a rupee from the rate-card version (shown and invoiced in paise), the message's purpose as a reporting attribute (never a second charge), and the provider message ID as the source of the idempotency key
- E05-S07-AC2: the same provider status arrives 3 times | it is processed | only one usage event exists (unique per tenant on the idempotency key derived from the provider message ID, with the event time taken from the source event so every repeat carries the same key and time)
- E05-S07-AC4: the hourly roll-up (Proposed) | it runs | the past hour's usage events are added to the roll-up ledger per tenant, facility and meter, daily totals (IST days) and monthly totals are derived from it, and events arriving up to 3 days late (Proposed cut-off) are added to the open month
- E05-S07-AC5: the monthly provider bills (Meta, SMS, telephony, Vertex AI) | reconciliation runs | ledger totals match within 0.5% (NFR-COST-1), or a reconciliation ticket is opened before invoicing; QA tests it with one sample bill in each provider's format, and the first live month's result is kept as evidence

## E05-S08
- E05-S08-AC1: the usage page | the finance manager opens it | they see this month's usage per facility and meter, the allowance, the projected month-end figure and the estimated overage in ₹, from the hourly roll-up, with today's counts read from the usage ledger directly so they appear within 15 minutes
- E05-S08-AC5: the usage page | it is used with a keyboard and a screen reader | every chart has a table alternative, amounts use Indian digit grouping and contrast is at least 4.5:1; the screen-reader part is a manual NVDA and TalkBack pass that QA records for each release (NFR-A11Y-1), and the rest is automated in CI

## E05-S09
- E05-S09 notes changed

## E05-S11
- E05-S11-AC7: the ticket form | it is used with a keyboard and a screen reader | every field is labelled, errors are announced and contrast is at least 4.5:1; the screen-reader part is a manual NVDA and TalkBack pass that QA records for each release (NFR-A11Y-1), and the rest is automated in CI

## E03-S01
- E03-S01-AC1: a tenant with no WhatsApp number and an admin holding the `channels.manage` scope | the admin completes Meta's onboarding flow and returns to the console | the WABA ID, phone number ID, display name and billing currency are stored for the tenant, the access token is envelope-encrypted with KMS (ADR-212) and never returned by any API, and the number shows status `connected`; Meta's onboarding script loads only on `/settings/channels` under the CSP exception the solution architect approves (ADR-221), and no other console page loads a third-party script
- E03-S01-AC2: Meta reports the account's billing currency as anything other than INR | the admin tries to activate the number | activation is refused with 409 `whatsapp_currency_not_inr`, the console explains that India-sold accounts not on INR billing stop delivering on 1 January 2027, and no patient message is sent from that number
- E03-S01-AC3: a phone number ID that is already connected to another tenant | an admin of a second tenant tries to connect it | the request is refused with 409 `whatsapp_number_in_use` without naming the other tenant, and the attempt is audited
- E03-S01-AC7: the WhatsApp connection page | it is used with a keyboard only and with the NVDA and TalkBack screen readers | every control is reachable in logical order with a visible focus ring, every field and status has an accessible name (status is never shown by colour alone), text contrast is at least 4.5:1, an axe-core scan reports zero serious or critical issues, and every label renders in English, and also in Hindi on patient-facing screens and, from R2, on staff screens (frontend LLD 12.14); the keyboard, contrast and axe checks run in CI, and the NVDA and TalkBack check is a manual pass that QA records for each release
- E03-S01 notes changed

## E03-S04
- E03-S04-AC2: the service window with a patient is closed (last inbound message over 24 hours ago) | the system needs to send a reminder | only an approved template is used, and a free-form send is refused by the notification service with code `outside_service_window` (409 when the send was requested through the API)
- E03-S04-AC6: the templates page | it is used with a keyboard only and with the NVDA and TalkBack screen readers | every control is reachable in logical order with a visible focus ring, every field and status has an accessible name (status is never shown by colour alone), text contrast is at least 4.5:1, an axe-core scan reports zero serious or critical issues, and every label renders in English, and also in Hindi on patient-facing screens and, from R2, on staff screens (frontend LLD 12.14); the keyboard, contrast and axe checks run in CI, and the NVDA and TalkBack check is a manual pass that QA records for each release
- E03-S04 title changed

## E03-S06
- E03-S06-AC4: an SMS template is not DLT-registered for the tenant | an SMS fallback is due | the SMS is not sent, the failure is recorded with code `sms_template_not_registered` (409 when the send was requested through the API), and the tenant admin is alerted

## E03-S07
- E03-S07-AC4: a patient has requested 5 OTPs for one number within the last hour | they request a sixth | it is refused with HTTP 429 and a `Retry-After` header, and no SMS is sent (P8-S03-AC2: at most 5 codes per number per hour)
- E03-S07-AC5: the booking widget and web chat window at 320 px width | it is used with a keyboard only and with the NVDA and TalkBack screen readers | every control is reachable in logical order with a visible focus ring, every field and status has an accessible name (status is never shown by colour alone), text contrast is at least 4.5:1, an axe-core scan reports zero serious or critical issues, and every label renders in English, and also in Hindi on patient-facing screens and, from R2, on staff screens (frontend LLD 12.14); the keyboard, contrast and axe checks run in CI, and the NVDA and TalkBack check is a manual pass that QA records for each release
- E03-S07-AC6: the widget's network calls are inspected | a booking completes | no third-party trackers load; inside the hospital's page the chat uses a short-lived token in a request header, never a cookie; OTP and payment steps open in a new top-level tab on the tenant's patient domain, which sets the `HttpOnly`, `Secure`, `SameSite=Lax` session cookie, and where the frame cannot use that cookie the chat offers Continue in the patient app; the OTP never appears in any response body or log
- E03-S07 notes changed

## E03-S09
- E03-S09-AC1: Meta sends a status webhook with a `pricing` object for an outbound message | the worker records it | one usage event is written to the E05 metering ledger with tenant, facility, category (`utility`, `marketing`, `authentication`, `service`), billable flag, pricing type, the purpose recorded on the send (for example `reminder`, `queue_update`, `journey`, `survey`; a reporting attribute, never a second usage event or charge) and the message ID as idempotency key
- E03-S09-AC5: a month closes | the reconciliation job runs | metered WhatsApp counts per category are compared with Meta's analytics for each number (or, where that endpoint is not available, with the counts in the hospital's Meta billing export that operations upload), and any difference above 1% raises a reconciliation task for SlotSense operations

## E03-S10
- E03-S10-AC2: an admin uploads a logo | the file is over 512 KB or not PNG or SVG | it is refused with a field error (413 `payload_too_large` over 512 KB, 415 `unsupported_media_type` for any other type) and nothing is stored; accepted logos are stripped of metadata, SVGs are sanitised (scripts and external references removed), and every logo is optimised so the rendered file is at most 200 KB (same rule as E05-S06-AC4)
- E03-S10-AC4: a plan without web chat entitlement | an admin turns web chat on | the request is refused with 403 `feature_not_in_plan` and the plan that includes it is named
- E03-S10-AC6: the channel settings page | it is used with a keyboard only and with the NVDA and TalkBack screen readers | every control is reachable in logical order with a visible focus ring, every field and status has an accessible name (status is never shown by colour alone), text contrast is at least 4.5:1, an axe-core scan reports zero serious or critical issues, and every label renders in English, and also in Hindi on patient-facing screens and, from R2, on staff screens (frontend LLD 12.14); the keyboard, contrast and axe checks run in CI, and the NVDA and TalkBack check is a manual pass that QA records for each release

## E04-S01
- E04-S01-AC2: a Hospital-plan tenant that already has 1 active standard connector | the admin tries to activate a second one | activation is refused with 409 `plan_limit_reached` naming the Hospital chain plan; drafts may still be saved
- E04-S01-AC6: the connector list and detail pages | it is used with a keyboard only and with the NVDA and TalkBack screen readers | every control is reachable in logical order with a visible focus ring, every field and status has an accessible name (status is never shown by colour alone), text contrast is at least 4.5:1, an axe-core scan reports zero serious or critical issues, and every label renders in English, and also in Hindi on patient-facing screens and, from R2, on staff screens (frontend LLD 12.14); the keyboard, contrast and axe checks run in CI, and the NVDA and TalkBack check is a manual pass that QA records for each release

## E04-S04
- E04-S04-AC1: a tenant whose HIS is master for slots and a patient who taps Confirm | the booking service runs | it places a hold in the HIS through the adapter, then confirms it, stores the HIS appointment ID, and only then sends the confirmation; total p95 under 3 s, measured on the chosen vendor's sandbox and recorded by the QA task with the vendor named
- E04-S04-AC3: the HIS gets no answer within 8 s on each of 2 attempts (8 s per attempt) | the timeout elapses | the booking is stored as `pending_his` (never `confirmed`), the patient is told the hospital will confirm and given the hospital phone number, and a front-desk work item is created
- E04-S04 notes changed

## E04-S05
- E04-S05-AC1: the adapter interface `list_practitioners`, `list_slots`, `hold_slot`, `confirm_slot`, `cancel_appointment`, `find_patient`, `upsert_patient` | a new vendor adapter is built | it passes the shared contract test suite against the vendor sandbox (or, for a vendor without one, against recorded vendor responses that the hospital's IT admin signs off), including timeouts, 4xx and 5xx paths, before it can be published

## E04-S07
- E04-S07-AC1: a CSV of 2,000 doctor schedules is dropped to the tenant's S3 prefix (SFTP is offered only once an SFTP endpoint in ap-south-1 is confirmed) | the 15-minute batch runs | rows are validated against the mapped template, valid rows are upserted by source key and content hash, and the run completes within 15 minutes of the drop
- E04-S07 notes changed

## E04-S10
- E04-S10-AC5: the connector-health page | it is used with a keyboard only and with the NVDA and TalkBack screen readers | every control is reachable in logical order with a visible focus ring, every field and status has an accessible name (status is never shown by colour alone), text contrast is at least 4.5:1, an axe-core scan reports zero serious or critical issues, and every label renders in English, and also in Hindi on patient-facing screens and, from R2, on staff screens (frontend LLD 12.14); the keyboard, contrast and axe checks run in CI, and the NVDA and TalkBack check is a manual pass that QA records for each release

## E04-S12
- E04-S12-AC5: diagnoses or tests that need SNOMED CT, ICD-10 or LOINC codes | the mapping is configured | codes are validated against the code system version loaded for the tenant and unknown codes are rejected; a code system whose licence is not confirmed is not loaded, its codes are stored as the HIS sends them and marked `unvalidated`, and the mapping page says so
- E04-S12-AC6: the mapping editor | it is used with a keyboard only and with the NVDA and TalkBack screen readers | every control is reachable in logical order with a visible focus ring, every field and status has an accessible name (status is never shown by colour alone), text contrast is at least 4.5:1, an axe-core scan reports zero serious or critical issues, and every label renders in English, and also in Hindi on patient-facing screens and, from R2, on staff screens (frontend LLD 12.14); the keyboard, contrast and axe checks run in CI, and the NVDA and TalkBack check is a manual pass that QA records for each release
- E04-S12 notes changed

## E06-S02
- E06-S02-AC1: an account holder with 2 members on a tenant whose limit is 6 | they add `Kamla Devi`, 12 Jan 1956, female, relationship `parent` and tap I confirm | the person is created and linked with the relationship and a UTC consent timestamp, the consent wording version is stored, and the person appears in the picker
- E06-S02-AC3: the account already has a member with the same normalised name and date of birth | the same person is added again | it is refused with 409 `member_exists` and the existing member is offered
- E06-S02-AC4: the account holds the tenant's maximum number of members | another member is added | it is refused with 409 `plan_limit_reached` with reason `family_members` in the problem detail, and the message explains the hospital's limit and how to ask the front desk (no upgrade link is shown to patients)
- E06-S02-AC6: the add-member form in the patient web app | it is used with a keyboard only and with the NVDA and TalkBack screen readers | every control is reachable in logical order with a visible focus ring, every field and status has an accessible name (status is never shown by colour alone), text contrast is at least 4.5:1, an axe-core scan reports zero serious or critical issues, and every label renders in English, and also in Hindi on patient-facing screens and, from R2, on staff screens (frontend LLD 12.14); the keyboard, contrast and axe checks run in CI, and the NVDA and TalkBack check is a manual pass that QA records for each release; the WhatsApp Flow version is rendered by WhatsApp, so for it QA checks only that every field has a label and error text from the approved English and Hindi strings

## E06-S06
- E06-S06-AC1: a dependant aged 18 or over | they start a claim from their own number and pass an OTP plus full name and date of birth that match | they become the account holder of their own person, the caregiver's link ends with status `revoked` (reason `claimed` in the audit entry), and both are notified
- E06-S06-AC3: a dependant under 18 | they try to claim | it is refused with 422 `claim_age_restricted` and the reason is explained

## E06-S08
- E06-S08-AC3: a caregiver changes a member's date of birth | they save | after an OTP to the account holder the change goes to a front-desk review item, the stored date of birth changes only when a Registration desk or Front-desk executive approves it, the old value is kept in history, and E07 re-runs duplicate matching after approval

## E06-S09
- E06-S09-AC5: the family panel on the front-desk screen | it is used with a keyboard only and with the NVDA and TalkBack screen readers | every control is reachable in logical order with a visible focus ring, every field and status has an accessible name (status is never shown by colour alone), text contrast is at least 4.5:1, an axe-core scan reports zero serious or critical issues, and every label renders in English, and also in Hindi on patient-facing screens and, from R2, on staff screens (frontend LLD 12.14); the keyboard, contrast and axe checks run in CI, and the NVDA and TalkBack check is a manual pass that QA records for each release

## E06-S10
- E06-S10-AC1: default settings | a new tenant is created | the relationship codes are self, spouse, child, parent, sibling, grandparent and other (the fixed list every tenant shares, data LLD 3.5), all offered, and the member limit is 6
- E06-S10-AC4: an admin edits the display label of a relationship code or stops offering a code | they save | a label needs both English and Hindi text before it can be saved, codes cannot be added or renamed, and existing links keep their code

## E07-S01
- E07-S01-AC3: the front desk checks a patient in | the check-in screen opens | it shows name and date of birth with a required `Two identifiers confirmed` action, and the API refuses check-in without it with 409 `identifiers_required`
- E07-S01-AC6: the check-in identifier confirmation | it is used with a keyboard only and with the NVDA and TalkBack screen readers | every control is reachable in logical order with a visible focus ring, every field and status has an accessible name (status is never shown by colour alone), text contrast is at least 4.5:1, an axe-core scan reports zero serious or critical issues, and every label renders in English, and also in Hindi on patient-facing screens and, from R2, on staff screens (frontend LLD 12.14); the keyboard, contrast and axe checks run in CI, and the NVDA and TalkBack check is a manual pass that QA records for each release

## E07-S03
- E07-S03-AC1: an identifier of kind `abha_number`, `abha_address`, `uhid`, `his_patient_id` or `legacy_mrn` | it is saved | it is stored encrypted with an HMAC blind index, its issuer (the HIS connector for hospital identifiers, `abdm` for ABHA), status, `verified_at` and the verification method, and an active (tenant, kind, issuer, blind index) is unique, so one identifier belongs to one patient; the mobile number is not an identifier kind and stays an encrypted contact on the account holder (E06-S01)
- E07-S03 i_want changed

## E07-S06
- E07-S06-AC7: the merge-review screen | it is used with a keyboard only and with the NVDA and TalkBack screen readers | every control is reachable in logical order with a visible focus ring, every field and status has an accessible name (status is never shown by colour alone), text contrast is at least 4.5:1, an axe-core scan reports zero serious or critical issues, and every label renders in English, and also in Hindi on patient-facing screens and, from R2, on staff screens (frontend LLD 12.14); the keyboard, contrast and axe checks run in CI, and the NVDA and TalkBack check is a manual pass that QA records for each release

## E07-S10
- E07-S10-AC4: the identity settings page | it is used with a keyboard only and with the NVDA and TalkBack screen readers | every control is reachable in logical order with a visible focus ring, every field and status has an accessible name (status is never shown by colour alone), text contrast is at least 4.5:1, an axe-core scan reports zero serious or critical issues, and every label renders in English, and also in Hindi on patient-facing screens and, from R2, on staff screens (frontend LLD 12.14); the keyboard, contrast and axe checks run in CI, and the NVDA and TalkBack check is a manual pass that QA records for each release

## E08-S01
- E08-S01-AC6: the ABDM facility settings page | it is used with a keyboard only and with the NVDA and TalkBack screen readers | every control is reachable in logical order with a visible focus ring, every field and status has an accessible name (status is never shown by colour alone), text contrast is at least 4.5:1, an axe-core scan reports zero serious or critical issues, and every label renders in English, and also in Hindi on patient-facing screens and, from R2, on staff screens (frontend LLD 12.14); the keyboard, contrast and axe checks run in CI, and the NVDA and TalkBack check is a manual pass that QA records for each release

## E08-S02
- E08-S02-AC1: a person in the picker and an ABHA number or address entered by the caregiver | SlotSense requests an OTP from ABDM V3 and the caregiver enters it | the OTP is RSA-encrypted with ABDM's public key before sending (the sandbox accepting it is the QA evidence for the padding), verified by ABDM, the returned profile's name, date of birth and sex are compared with the person, and on match the ABHA number and address are stored as verified identifiers (E07-S03)
- E08-S02-AC4: 3 wrong OTPs | a fourth is entered | the attempt is refused and our own lock blocks new ABHA OTP requests for that person for 15 minutes (429 `otp_locked`, the P8-S03 policy); ABDM's own OTP limits apply on top, so when ABDM refuses a request the caregiver is told to retry later or use the counter; the OTP never appears in logs or traces

## E08-S04
- E08-S04-AC1: a patient with a booking today scans counter `OPD1` | ABDM POSTs the profile to `/api/v3/hip/patient/share` with intent `PROFILE_SHARE` | SlotSense returns HTTP 200 at once, matches the person by ABHA address or exact identifiers, and calls `on-share` with a token number and expiry pre-filled from the booking within 10 s of receipt at p99, measured in our gateway logs (ABDM's network time is not counted)
- E08-S04-AC4: the `on-share` call is not acknowledged with 202 | the reply is sent | it is retried until 25 s after receipt, then logged as missed (ABDM-1007 risk) with an alert, and the counter staff see the patient in a `scan received` list (QA tests this with an ABDM stub that withholds the 202)
- E08-S04 notes changed

## E08-S05
- E08-S05-AC2: a file larger than 10 MB (our limit; a file WhatsApp itself refuses never reaches us) or of a type other than PDF, JPEG or PNG | it is received | it is refused with a message in the patient's language and not stored

## E08-S06
- E08-S06-AC3: ABDM error codes | they are returned | each is mapped to a stable problem code and a bilingual message, and unknown codes map to 503 `abdm_unavailable` with the raw code kept in logs only

## E08-S07
- E08-S07-AC2: the empanelled agency runs the tests | a case fails | a defect is logged, fixed, retested internally, and the agency retest is booked; QA checks the defect record, the internal retest result and the booking in the evidence pack (a record check, not an automated test)
- E08-S07-AC4: the start of R2 development | the certification plan is made | functional testing is scheduled so the total ABDM path (2 to 4 months) fits before R2 go-live, and the dated plan is filed in the evidence pack (a record check)

## E08-S08
- E08-S08-AC2: the audit reports findings | they are triaged | all critical and high findings are fixed and retested before the certificate is issued, shown by the firm's retest report in the evidence pack (a record check)
- E08-S08-AC3: a Safe to Host certificate | it is issued | it is stored with its date in the evidence pack, and a renewal reminder exists for 12 months after the issue date or any major change to the audited scope (a record check)

## E08-S09
- E08-S09-AC1: the functional test report and Safe to Host certificate | the exit form is prepared | it includes both documents, the GSTIN and a signed undertaking, and the courier tracking ID is recorded; QA checks the filed copy in the evidence pack (a record check)
- E08-S09-AC2: the Health Tech Committee demo | it is scheduled | a scripted demo in the sandbox covers verify, create, Scan & Share and error handling, and the script and a dated rehearsal record are in the evidence pack (a record check)

## E09-S01
- E09-S01-AC3: a doctor's HPR ID and council registration number entered in the profile | the profile is published | they are shown without a badge until a second staff member with `profile.publish` records that they checked the number on the council's public register (who, when, which register, audited); only then the badge Registration checked by the hospital appears, and SlotSense does not verify HPR IDs automatically
- E09-S01-AC7: the doctor profile editor | it is used with a keyboard only and with the NVDA and TalkBack screen readers | every control is reachable in logical order with a visible focus ring, every field and status has an accessible name (status is never shown by colour alone), text contrast is at least 4.5:1, an axe-core scan reports zero serious or critical issues, and every label renders in English, and also in Hindi on patient-facing screens and, from R2, on staff screens (frontend LLD 12.14); the keyboard, contrast and axe checks run in CI, and the NVDA and TalkBack check is a manual pass that QA records for each release
- E09-S01 notes changed

## E09-S02
- E09-S02-AC1: a fee of Rs 800 for Dr Rao, Pune branch, visit type `new`, effective from 1 Feb | the finance manager saves it | it is stored as 80000 paise with effective-from 1 Feb as a calendar date in the branch's time zone (not a UTC timestamp), and the assistant quotes Rs 800 only from this record (prices only from SQL, ADR-215)

## E09-S03
- E09-S03-AC4: the directory on a mobile at 320 px with 50 doctors | the page loads | results are paginated by cursor at 20 per page and the first page's Largest Contentful Paint is under 2.5 s in Lighthouse CI on the mobile profile of frontend LLD 12.16 (1.6 Mbps down, 750 kbps up, 150 ms RTT, 4x CPU slowdown; NFR-PERF-6)
- E09-S03-AC5: the doctor directory and profile pages | it is used with a keyboard only and with the NVDA and TalkBack screen readers | every control is reachable in logical order with a visible focus ring, every field and status has an accessible name (status is never shown by colour alone), text contrast is at least 4.5:1, an axe-core scan reports zero serious or critical issues, and every label renders in English, and also in Hindi on patient-facing screens and, from R2, on staff screens (frontend LLD 12.14); the keyboard, contrast and axe checks run in CI, and the NVDA and TalkBack check is a manual pass that QA records for each release

## E09-S06
- E09-S06-AC3: an R1 tenant (rating summaries ship with E18-S08 in R2) | a profile is shown or the profile settings are opened | no rating, star or review appears and the rating-summary switch is not offered; from R2 the only rating a profile can show is E18's verified-visit summary with its method line, tested in E18-S08-AC3

## E09-S08
- E09-S08 i_want changed

## E10-S03
- E10-S03-AC1: production settings on Vertex AI `asia-south1` with `gemini-3.5-flash-lite` as default, `gemini-3.5-flash` only for turns the router marks hard, implicit caching disabled | the eval suite runs 3 times | p95 time from message received to reply sent is under 5 s, against 20.3 s today, and the release is blocked if it is not; each run records the time per stage (model calls, tools, channel send) so a miss caused by Vertex latency is told apart from our code
- E10-S03 notes changed

## E10-S04
- E10-S04-AC6: a patient asks to book a health-check package or a diagnostic test | the assistant answers | it gives the preparation instructions from the approved knowledge item for that test with its citation and hands the booking to staff through the handoff inbox (E10-S07), because booking tests and packages by chat is not in R1

## E10-S05
- E10-S05-AC5: the translation approval screen | it is used with a keyboard only and with the NVDA and TalkBack screen readers | every control is reachable in logical order with a visible focus ring, every field and status has an accessible name (status is never shown by colour alone), text contrast is at least 4.5:1, an axe-core scan reports zero serious or critical issues, and every label renders in English, and also in Hindi on patient-facing screens and, from R2, on staff screens (frontend LLD 12.14); the keyboard, contrast and axe checks run in CI, and the NVDA and TalkBack check is a manual pass that QA records for each release

## E10-S06
- E10-S06-AC2: a language whose eval subset has not passed (at least 40 scenarios, pass rate within 5 points of English) | an admin tries to enable it | it is refused with 409 `language_not_certified`
- E10-S06-AC3: a Clinic-plan tenant | an admin enables a regional language | it is refused with 403 `feature_not_in_plan`

## E10-S07
- E10-S07-AC7: the handoff inbox | it is used with a keyboard only and with the NVDA and TalkBack screen readers | every control is reachable in logical order with a visible focus ring, every field and status has an accessible name (status is never shown by colour alone), text contrast is at least 4.5:1, an axe-core scan reports zero serious or critical issues, and every label renders in English, and also in Hindi on patient-facing screens and, from R2, on staff screens (frontend LLD 12.14); the keyboard, contrast and axe checks run in CI, and the NVDA and TalkBack check is a manual pass that QA records for each release

## E10-S10
- E10-S10-AC3: a new prompt version passes CI | it is released | it goes to one pilot tenant, then to all tenants after 7 days in which the pilot's tracked metrics hold: emergency-filter misses and ungrounded answers stay at zero (NFR-AI-2), p95 reply time stays under 5 s (NFR-PERF-3), and the handoff rate rises no more than 5 percentage points above the 7 days before release (Proposed); it can be rolled back per tenant within 5 minutes

## E10-S12
- E10-S12-AC6: the assistant settings page | it is used with a keyboard only and with the NVDA and TalkBack screen readers | every control is reachable in logical order with a visible focus ring, every field and status has an accessible name (status is never shown by colour alone), text contrast is at least 4.5:1, an axe-core scan reports zero serious or critical issues, and every label renders in English, and also in Hindi on patient-facing screens and, from R2, on staff screens (frontend LLD 12.14); the keyboard, contrast and axe checks run in CI, and the NVDA and TalkBack check is a manual pass that QA records for each release

## E11-S02
- E11-S02-AC4: pilot calls | latency is measured mouth-to-ear | p95 is at most 2.5 s (NFR-PERF-4, the pass or fail check) and p50 is reported against the 1.5 s target without gating; when a reply is not ready after 700 ms a short filler phrase plays

## E11-S05
- E11-S05-AC5: the transfer summary panel in the agent screen | it is used with a keyboard only and with the NVDA and TalkBack screen readers | every control is reachable in logical order with a visible focus ring, every field and status has an accessible name (status is never shown by colour alone), text contrast is at least 4.5:1, an axe-core scan reports zero serious or critical issues, and every label renders in English, and also in Hindi on patient-facing screens and, from R2, on staff screens (frontend LLD 12.14); the keyboard, contrast and axe checks run in CI, and the NVDA and TalkBack check is a manual pass that QA records for each release

## E11-S06
- E11-S06-AC2: a language whose voice eval has not passed | an admin enables it | it is refused with 409 `language_not_certified`

## E11-S07
- E11-S07-AC1: a tenant has not uploaded evidence that its caller IDs and AI-voice use are declared on DLT through its operator | an admin tries to enable outbound calls | it is refused with 409 `outbound_cli_not_declared`, and no outbound call can be placed
- E11-S07-AC6: flags recorded against a caller ID: a patient's opt-out during a call (spoken or keypad) or an operator or DLT complaint notice that staff enter against that caller ID | 5 or more are recorded for a caller ID within 10 days (tenant setting, default 5 in 10 days) | outbound calls for that caller ID stop automatically and the tenant and SlotSense operations are alerted

## E11-S10
- E11-S10-AC4: a week of pilot calls | the weekly report job runs | a per-tenant report gives the count and share of calls fully automated, transferred and failed by AI error, computed from the call records and shown beside the research baseline (37-43%, 12% and 3-6%); the check is that the shares match the call records, not that they meet the baseline

## E11-S11
- E11-S11-AC1: a branch without a casualty-desk number | an admin tries to enable the voice agent | it is refused with 422 `casualty_number_required`
- E11-S11-AC5: the voice settings page | it is used with a keyboard only and with the NVDA and TalkBack screen readers | every control is reachable in logical order with a visible focus ring, every field and status has an accessible name (status is never shown by colour alone), text contrast is at least 4.5:1, an axe-core scan reports zero serious or critical issues, and every label renders in English, and also in Hindi on patient-facing screens and, from R2, on staff screens (frontend LLD 12.14); the keyboard, contrast and axe checks run in CI, and the NVDA and TalkBack check is a manual pass that QA records for each release

## E12-S01
- E12-S01-AC6: the unified inbox | it is used with a keyboard only and with the NVDA and TalkBack screen readers | every control is reachable in logical order with a visible focus ring, every field and status has an accessible name (status is never shown by colour alone), text contrast is at least 4.5:1, an axe-core scan reports zero serious or critical issues, and every label renders in English, and also in Hindi on patient-facing screens and, from R2, on staff screens (frontend LLD 12.14); the keyboard, contrast and axe checks run in CI, and the NVDA and TalkBack check is a manual pass that QA records for each release

## E12-S02
- E12-S02-AC5: a webhook without a valid provider signature or from an IP outside the provider's list | it arrives | it is rejected with 401 and logged; for a provider that does not sign webhooks, a per-number secret in the webhook URL plus the provider's IP list is the check, and the telephony decision (DECISIONS-FOR-USER item 14) records which applies

## E12-S05
- E12-S05-AC4: the provider supports listen, whisper and barge | a supervisor selects Listen on a live call | they hear the call without the caller hearing them, and the action is audited; when the provider does not support it the buttons are hidden; the provider adapter's capability flags decide, and QA tests Listen on the chosen provider's sandbox and the hidden path with a provider stub that reports no support
- E12-S05-AC5: the wallboard | it is used with a keyboard only and with the NVDA and TalkBack screen readers | every control is reachable in logical order with a visible focus ring, every field and status has an accessible name (status is never shown by colour alone), text contrast is at least 4.5:1, an axe-core scan reports zero serious or critical issues, and every label renders in English, and also in Hindi on patient-facing screens and, from R2, on staff screens (frontend LLD 12.14); the keyboard, contrast and axe checks run in CI, and the NVDA and TalkBack check is a manual pass that QA records for each release

## E12-S06
- E12-S06-AC2: an enquiry | its status changes | allowed states are `new`, `contacted`, `qualified`, `converted` and `lost` (data LLD); `converted` requires a linked booking and `lost` requires a reason from the tenant's list
- E12-S06-AC3: the person books an OPD visit within the attribution window | the booking is created | the enquiry moves to `converted` and links the appointment

## E12-S07
- E12-S07-AC1: enquiries linked to bookings, and payments recorded in SlotSense (E19 gateway payments, and cash or card taken on the HIS and recorded with its HIS receipt number, E19-S05-AC3) | the report runs for last month | it shows enquiries, contacted, qualified, converted (booked) and collected revenue in rupees (stored in paise) by source, service type (OPD, surgery, health-check package) and branch
- E12-S07-AC2: a converted enquiry whose booking has no payment recorded in SlotSense yet | the report runs | its revenue is shown as `pending` and is not added to collected revenue
- E12-S07 i_want changed
- E12-S07 notes changed

## E12-S08
- E12-S08-AC1: a registered partner doctor opens their own referral link (a signed link the hospital issues to that partner and can revoke) and submits a referral with patient name, date of birth, phone, reason and a letter | the form is submitted | a referral enquiry is created with source `partner referral` and the referrer identified from the link (council registration taken from the partner record, never typed on the form), the letter stored securely, and the patient receives a WhatsApp message to confirm consent; a revoked or altered link is refused with 404 `not_found` and nothing is stored

## E12-S12
- E12-S12-AC5: the contact-centre settings page | it is used with a keyboard only and with the NVDA and TalkBack screen readers | every control is reachable in logical order with a visible focus ring, every field and status has an accessible name (status is never shown by colour alone), text contrast is at least 4.5:1, an axe-core scan reports zero serious or critical issues, and every label renders in English, and also in Hindi on patient-facing screens and, from R2, on staff screens (frontend LLD 12.14); the keyboard, contrast and axe checks run in CI, and the NVDA and TalkBack check is a manual pass that QA records for each release

## E13-S01
- E13-S01-AC4: two identifiers have not been confirmed | Check in is tapped | the request is refused with 409 `identifiers_required` and no token or arrival time is written
- E13-S01-AC7: the check-in screen on a 1024 px tablet | it is used | it is operable by keyboard alone with a visible focus ring, every control has an accessible name read by NVDA and TalkBack, text and icons meet 4.5:1 contrast, and an axe-core scan reports zero serious or critical issues (keyboard, contrast and axe checks run in CI; the NVDA and TalkBack check is a manual pass that QA records for each release); staff labels exist in English, and in Hindi from R2 (frontend LLD 12.14); patient-facing labels and messages exist in English, Hindi and each regional language the tenant's plan enables

## E13-S02
- E13-S02-AC7: the doctor's queue screen on a tablet | it is used | Call next, Skip, Start and Pause targets are at least 44 x 44 px; it is operable by keyboard alone with a visible focus ring, every control has an accessible name read by NVDA and TalkBack, text and icons meet 4.5:1 contrast, and an axe-core scan reports zero serious or critical issues (keyboard, contrast and axe checks run in CI; the NVDA and TalkBack check is a manual pass that QA records for each release); staff labels exist in English, and in Hindi from R2 (frontend LLD 12.14); patient-facing labels and messages exist in English, Hindi and each regional language the tenant's plan enables

## E13-S03
- E13-S03-AC6: the override, transfer and pause controls | they are used | it is operable by keyboard alone with a visible focus ring, every control has an accessible name read by NVDA and TalkBack, text and icons meet 4.5:1 contrast, and an axe-core scan reports zero serious or critical issues (keyboard, contrast and axe checks run in CI; the NVDA and TalkBack check is a manual pass that QA records for each release); staff labels exist in English, and in Hindi from R2 (frontend LLD 12.14); patient-facing labels and messages exist in English, Hindi and each regional language the tenant's plan enables

## E13-S04
- E13-S04-AC1: a branch admin has created a display for rooms 10-14 and the TV browser has opened the display URL, which shows a 6-digit pairing code | the admin enters that code in the console within 10 minutes | the device receives a display token scoped to that branch and those rooms, read-only, with no staff session; the code works once and expires after 10 minutes

## E13-S06
- E13-S06-AC4: the HIS slot hold (E04) gets no answer within 8 s on each of 2 attempts | the patient confirms | the rebooking is stored as `pending_his` (never confirmed), the patient is told the hospital will confirm and given the hospital phone number, and a front-desk work item is created (E04-S04-AC3); the original appointment is cancelled only when the HIS confirms the new slot
- E13-S06-AC7: the Set delay and Mark leave controls | they are used | it is operable by keyboard alone with a visible focus ring, every control has an accessible name read by NVDA and TalkBack, text and icons meet 4.5:1 contrast, and an axe-core scan reports zero serious or critical issues (keyboard, contrast and axe checks run in CI; the NVDA and TalkBack check is a manual pass that QA records for each release); staff labels exist in English, and in Hindi from R2 (frontend LLD 12.14); patient-facing labels and messages exist in English, Hindi and each regional language the tenant's plan enables; patient alerts use each patient's preferred language

## E13-S07
- E13-S07-AC3: a per-tenant ML model is trained nightly on that tenant's own queue events only (all its branches) | its mean absolute error on the last 14 days holdout is lower than the rule baseline by at least 2 minutes | it is proposed for activation with its MAE figures and replaces the baseline for that tenant only after a person with the model-activation permission approves it (audit `eta_model.activate` names them); otherwise the baseline stays; no LLM is used and the training job asserts every row's `tenant_id` is the tenant's

## E13-S08
- E13-S08-AC1: an appointment patient scheduled at 10:00 who arrived 09:50 and whose consultant started at 10:25 | KPI 22 is computed | the wait is 25 minutes (an appointment patient's clock starts at the later of the scheduled time and arrival in OPD); a patient scheduled at 10:00 and started at 09:55 counts 0 minutes; a patient scheduled at 10:00 who arrived 10:20 and started 10:30 counts 10 minutes; a walk-in who arrived 11:05 and started 11:47 counts 42 minutes; only the consultant's start stops the clock, not a resident's or junior doctor's
- E13-S08-AC6: the KPI 22 screen | it is used | every chart has an equivalent data table; it is operable by keyboard alone with a visible focus ring, every control has an accessible name read by NVDA and TalkBack, text and icons meet 4.5:1 contrast, and an axe-core scan reports zero serious or critical issues (keyboard, contrast and axe checks run in CI; the NVDA and TalkBack check is a manual pass that QA records for each release); staff labels exist in English, and in Hindi from R2 (frontend LLD 12.14); patient-facing labels and messages exist in English, Hindi and each regional language the tenant's plan enables
- E13-S08 notes changed

## E13-S09
- E13-S09-AC4: the settings form | it is used | it is operable by keyboard alone with a visible focus ring, every control has an accessible name read by NVDA and TalkBack, text and icons meet 4.5:1 contrast, and an axe-core scan reports zero serious or critical issues (keyboard, contrast and axe checks run in CI; the NVDA and TalkBack check is a manual pass that QA records for each release); staff labels exist in English, and in Hindi from R2 (frontend LLD 12.14); patient-facing labels and messages exist in English, Hindi and each regional language the tenant's plan enables

## E13-S10
- E13-S10-AC1: a queue update accepted by Meta | Meta's status webhook reports it (E03-S09) | the one usage event for that message carries tenant, facility, Meta message ID, UTC time and the purpose attribute `queue_update` taken from the send record; no separate queue meter event or charge is written
- E13-S10-AC3: a send that finally failed | metering runs | no usage event exists, and the E05 usage page, read from the usage ledger directly (not the hourly roll-up), shows the day's queue-update count by purpose within 15 minutes

## E14-S01
- E14-S01-AC1: the tenant schedule is 48 h and 2 h before (up to 4 offsets, each a whole number of hours from 1 to 168) | a booking made 5 days ahead reaches each offset in the tenant's time zone | one WhatsApp utility template is sent at each offset in the patient's preferred language; for a family member the message goes to the account holder (E06) and names the patient
- E14-S01 notes changed

## E14-S02
- E14-S02-AC7: the HIS slot hold (E04) gets no answer within 8 s on each of 2 attempts during Reschedule | the patient confirms the new slot | the new slot is stored as `pending_his` and a front-desk work item is created (E04-S04-AC3); the original appointment stays booked until the HIS confirms the new one, the patient is told the hospital will confirm the change, and no half-moved booking exists

## E14-S03
- E14-S03-AC5: waitlist joins, removals and expiries | they occur | audit `waitlist.join`, `waitlist.leave` and `waitlist.expire` record actor and entry ID; the staff waitlist form is operable by keyboard alone with a visible focus ring, every control has an accessible name read by NVDA and TalkBack, text and icons meet 4.5:1 contrast, and an axe-core scan reports zero serious or critical issues (keyboard, contrast and axe checks run in CI; the NVDA and TalkBack check is a manual pass that QA records for each release); the patient flow runs in the patient's language

## E14-S04
- E14-S04-AC1: a slot is cancelled at least 3 hours before its start (tenant minimum notice) and 7 patients match | the waitlist job runs | offers go to the first 3 by join time (tenant batch size) with an expiry of 15 minutes (tenant setting), each showing doctor, date, time and the patient's name (never the date of birth) with Accept and No thanks; only waitlist entries of the slot's own tenant and branch are considered
- E14-S04-AC2: two patients tap Accept within the same second | both requests are processed | exactly one patient wins the slot (the waitlist hold is locked, and the booked-slot unique index decides at booking), the other sees This slot was just taken and stays on the waitlist; a test with 10 parallel accepts, each followed by Confirm, yields 1 booking
- E14-S04-AC4: the slot is in a department with pay-to-confirm (E19) | a patient accepts and confirms the two identifiers | the slot is held for the payment window and confirmed only by the verified payment webhook; if unpaid it returns to the waitlist flow
- E14-S04-AC5: a patient has tapped Accept and the chat shows the Confirm summary with their full name and date of birth (two identifiers), doctor, date and time | they tap Confirm | the booking is saved, the waitlist entry closes, audit `waitlist.accept` and `appointment.book` record source `waitlist`, and one reminder schedule starts
- E14-S04-AC7 (NEW): a patient has tapped Accept | they tap Not me, or do not confirm within the confirm window counted from Accept (tenant setting `waitlist.confirm_hold_minutes`, default 10 minutes, range 5-30) | nothing is booked and the slot goes to the next eligible patients; a Not me answer also opens a front-desk work item to check that waitlist entry's details
- E14-S04 notes changed

## E14-S05
- E14-S05-AC5: a scoring run for tenant A | it reads appointment history | it reads only tenant A rows (isolation suite), stores the score with the rule version and reasons, threshold changes write audit `noshow.settings_update` (saved on the E14-S09 settings page), and if scoring fails bookings proceed with the column showing Not scored
- E14-S05-AC6: the risk column and reasons on the schedule | they are read with a screen reader | the band is conveyed in text, not colour alone; it is operable by keyboard alone with a visible focus ring, every control has an accessible name read by NVDA and TalkBack, text and icons meet 4.5:1 contrast, and an axe-core scan reports zero serious or critical issues (keyboard, contrast and axe checks run in CI; the NVDA and TalkBack check is a manual pass that QA records for each release); staff labels exist in English, and in Hindi from R2 (frontend LLD 12.14); patient-facing labels and messages exist in English, Hindi and each regional language the tenant's plan enables

## E14-S06
- E14-S06-AC4: the call-list page | it is used | it is operable by keyboard alone with a visible focus ring, every control has an accessible name read by NVDA and TalkBack, text and icons meet 4.5:1 contrast, and an axe-core scan reports zero serious or critical issues (keyboard, contrast and axe checks run in CI; the NVDA and TalkBack check is a manual pass that QA records for each release); staff labels exist in English, and in Hindi from R2 (frontend LLD 12.14); patient-facing labels and messages exist in English, Hindi and each regional language the tenant's plan enables

## E14-S07
- E14-S07-AC5: the suggestion card | it is used | it is operable by keyboard alone with a visible focus ring, every control has an accessible name read by NVDA and TalkBack, text and icons meet 4.5:1 contrast, and an axe-core scan reports zero serious or critical issues (keyboard, contrast and axe checks run in CI; the NVDA and TalkBack check is a manual pass that QA records for each release); staff labels exist in English, and in Hindi from R2 (frontend LLD 12.14); patient-facing labels and messages exist in English, Hindi and each regional language the tenant's plan enables

## E14-S08
- E14-S08-AC1: a tenant with at least 5,000 completed or no-show appointments | the monthly training job runs in AWS Mumbai | it reads only the tenant's rows (all its branches; a chain is one tenant, ADR-204), and a test that seeds another tenant's rows proves they are excluded
- E14-S08-AC2: the trained model | its AUC on a time-based holdout is at least the rules baseline + 0.05 | it is proposed with a model card (features, period, AUC, calibration) and becomes active only when a person with the model-activation permission approves it, recorded as the approver; otherwise the rules stay active and the result is logged
- E14-S08 title changed
- E14-S08 notes changed

## E14-S09
- E14-S09-AC1: the no-show settings page | the admin saves 3 reminder offsets, a waitlist expiry of 10 minutes and a batch of 5 | settings apply from the next scheduler run (within 5 minutes); out-of-range values (more than 4 offsets, an offset that is not a whole number of hours from 1 to 168, expiry under 5 or over 60 minutes) return 422 with the field named
- E14-S09-AC3: any change | it is saved | audit `noshow.settings_update` stores before and after values; the page is operable by keyboard alone with a visible focus ring, every control has an accessible name read by NVDA and TalkBack, text and icons meet 4.5:1 contrast, and an axe-core scan reports zero serious or critical issues (keyboard, contrast and axe checks run in CI; the NVDA and TalkBack check is a manual pass that QA records for each release); staff labels exist in English, and in Hindi from R2 (frontend LLD 12.14); patient-facing labels and messages exist in English, Hindi and each regional language the tenant's plan enables; a write for a tenant B branch returns 404

## E14-S10
- E14-S10-AC1: a reminder or waitlist offer accepted by Meta or the SMS provider | the provider reports it (E03-S09) | the one usage event for that message (for SMS, its segments, E03-S09-AC4) carries tenant, facility, provider message ID, UTC time and purpose `reminder` or `waitlist_offer` as a reporting attribute; no separate reminder meter or charge exists
- E14-S10-AC3: the tenant's usage page in E05 | it is opened | today's reminder and waitlist-offer counts by purpose, read from the usage ledger directly (not the hourly roll-up), appear within 15 minutes and match the delivered count in the message log

## E15-S01
- E15-S01-AC6: the pad | it is used | it is operable by keyboard alone with a visible focus ring, every control has an accessible name read by NVDA and TalkBack, text and icons meet 4.5:1 contrast, and an axe-core scan reports zero serious or critical issues (keyboard, contrast and axe checks run in CI; the NVDA and TalkBack check is a manual pass that QA records for each release); drug search works with the keyboard alone
- E15-S01-AC7: a doctor of tenant A | they open a tenant B visit or template ID | the API returns 404; saving a template or favourite writes audit `rx_template.save`; staff labels exist in English, and in Hindi from R2 (frontend LLD 12.14); patient-facing labels and messages exist in English, Hindi and each regional language the tenant's plan enables

## E15-S02
- E15-S02-AC2: her last authentication was more than 5 minutes ago | she taps Sign | a step-up MFA prompt from Cognito appears; on success the prescription is issued and can no longer be edited, with a signed SHA-256 hash
- E15-S02-AC3: tenant signature tier 2 (signature image, registration number and verification QR) | the PDF renders | it shows her signature image, registration number and a QR whose verification page shows only validity (issued or cancelled), issue date, doctor name and registration number, never the patient's name, initials or medicines
- E15-S02-AC4: she must correct an issued prescription | she cancels it with a reason and signs a replacement | the original is marked cancelled with the reason and kept in the record, scanning its QR shows Cancelled with the cancellation date and no patient details, and the replacement gets a new reference and verification code and is delivered to the patient as replacing the earlier one
- E15-S02-AC5: any sign or cancel | the audit log is read | entries `prescription.sign` and `prescription.cancel` record doctor, prescription reference, hash and request ID, never drug names or clinical text
- E15-S02-AC7: the sign screen | it is used | each line's tick box is keyboard-operable and announced with the drug name; it is operable by keyboard alone with a visible focus ring, every control has an accessible name read by NVDA and TalkBack, text and icons meet 4.5:1 contrast, and an axe-core scan reports zero serious or critical issues (keyboard, contrast and axe checks run in CI; the NVDA and TalkBack check is a manual pass that QA records for each release); staff labels exist in English, and in Hindi from R2 (frontend LLD 12.14); patient-facing labels and messages exist in English, Hindi and each regional language the tenant's plan enables
- E15-S02 notes changed

## E15-S03
- E15-S03-AC1: an issued prescription | the outbox relay runs | a FHIR MedicationRequest set plus a DocumentReference with the PDF (or the vendor adapter's equivalent) is sent with idempotency key = prescription ID (a correction is a new prescription with its own ID, E15-S02-AC4)
- E15-S03-AC5: each write-back attempt | it completes or fails | the connector log records tenant, prescription reference, HIS response code and attempt number, and audit `rx.his_sync` records the final status; no drug names are logged

## E15-S04
- E15-S04-AC7: the prescription viewer page | it is used | the schedule is a real table with headers, not an image; it is operable by keyboard alone with a visible focus ring, every control has an accessible name read by NVDA and TalkBack, text and icons meet 4.5:1 contrast, and an axe-core scan reports zero serious or critical issues (keyboard, contrast and axe checks run in CI; the NVDA and TalkBack check is a manual pass that QA records for each release)

## E15-S05
- E15-S05-AC2: the patient confirms | the explicit consent screen naming the pharmacy is accepted | a consent record (purpose, pharmacy, prescription reference, time, channel) is written to the E02 ledger before anything is sent
- E15-S05-AC3: consent is given | the share is sent | a link to the verification-QR PDF, valid 7 days, goes to the patient to forward to the pharmacy, and goes to the pharmacy directly only by email or to a partner pharmacy that has opted in to messages from the hospital's WhatsApp number; nothing is ever sent to a pharmacy by default or without consent
- E15-S05-AC6: the pharmacy picker | it is used | it is operable by keyboard alone with a visible focus ring, every control has an accessible name read by NVDA and TalkBack, text and icons meet 4.5:1 contrast, and an axe-core scan reports zero serious or critical issues (keyboard, contrast and axe checks run in CI; the NVDA and TalkBack check is a manual pass that QA records for each release); staff labels exist in English, and in Hindi from R2 (frontend LLD 12.14); patient-facing labels and messages exist in English, Hindi and each regional language the tenant's plan enables; pharmacies configured by another tenant never appear
- E15-S05 notes changed

## E15-S06
- E15-S06-AC2: the patient opens the link | they enter the OTP sent to their own verified number | the signed PDF from the LIS opens; for radiology a view-only PACS link valid 24 hours is shown where the tenant's PACS can issue one, otherwise the radiology report PDF only, with a note that images are available at the hospital; never DICOM files
- E15-S06-AC7: the OTP and report viewer pages | they are used | it is operable by keyboard alone with a visible focus ring, every control has an accessible name read by NVDA and TalkBack, text and icons meet 4.5:1 contrast, and an axe-core scan reports zero serious or critical issues (keyboard, contrast and axe checks run in CI; the NVDA and TalkBack check is a manual pass that QA records for each release); staff labels exist in English, and in Hindi from R2 (frontend LLD 12.14); patient-facing labels and messages exist in English, Hindi and each regional language the tenant's plan enables
- E15-S06 notes changed

## E15-S07
- E15-S07-AC2: a final report flagged critical by the LIS | it arrives | the ordering clinician, or when none is assigned the on-call doctor the branch admin names for that branch in report settings, gets an in-app alert and an SMS to the verified work mobile on their staff profile within 5 minutes, before anything reaches the patient; a doctor without a verified work mobile gets the in-app alert and an email, and if the branch has no on-call doctor named the branch admin is alerted too and the report stays held
- E15-S07-AC5: the Held results queue | a doctor of branch X opens it | only held reports for that doctor's patients in their tenant appear, a tenant B report ID returns 404; it is operable by keyboard alone with a visible focus ring, every control has an accessible name read by NVDA and TalkBack, text and icons meet 4.5:1 contrast, and an axe-core scan reports zero serious or critical issues (keyboard, contrast and axe checks run in CI; the NVDA and TalkBack check is a manual pass that QA records for each release); staff labels exist in English, and in Hindi from R2 (frontend LLD 12.14); patient-facing labels and messages exist in English, Hindi and each regional language the tenant's plan enables
- E15-S07 notes changed

## E15-S08
- E15-S08-AC6: the delegate management steps on WhatsApp and in the patient web app | they are used | it is operable by keyboard alone with a visible focus ring, every control has an accessible name read by NVDA and TalkBack, text and icons meet 4.5:1 contrast, and an axe-core scan reports zero serious or critical issues (keyboard, contrast and axe checks run in CI; the NVDA and TalkBack check is a manual pass that QA records for each release); staff labels exist in English, and in Hindi from R2 (frontend LLD 12.14); patient-facing labels and messages exist in English, Hindi and each regional language the tenant's plan enables

## E15-S09
- E15-S09-AC1: Dr Rao dictates metformin 500 mg twice daily after food for 30 days | the draft returns | a line appears styled and labelled AI draft with generic, strength, frequency, duration and instructions filled; it cannot be signed until she ticks, edits or deletes it individually; dictation is offered only where SlotSense operations has switched AI dictation on, which stays off by default until the Vertex AI terms for clinical documentation are confirmed (see notes)
- E15-S09-AC2: the dictation eval set of at least 200 English, Hindi and regional dictations written for the purpose from synthetic cases by doctors and staff (no patient data), owned by the Quality and NABH coordinator | a prompt or model change is proposed | the change is blocked unless the set shows zero drugs the doctor never said and field accuracy at or above the tenant's release threshold; until the set holds 200 approved items, AI dictation stays off for every tenant
- E15-S09-AC7: the draft lines | they are read with a screen reader | each AI line is announced as AI draft; it is operable by keyboard alone with a visible focus ring, every control has an accessible name read by NVDA and TalkBack, text and icons meet 4.5:1 contrast, and an axe-core scan reports zero serious or critical issues (keyboard, contrast and axe checks run in CI; the NVDA and TalkBack check is a manual pass that QA records for each release)
- E15-S09 notes changed

## E15-S11
- E15-S11-AC3: any change | it is saved | audit `documents.settings_update` stores before and after; the page is operable by keyboard alone with a visible focus ring, every control has an accessible name read by NVDA and TalkBack, text and icons meet 4.5:1 contrast, and an axe-core scan reports zero serious or critical issues (keyboard, contrast and axe checks run in CI; the NVDA and TalkBack check is a manual pass that QA records for each release); staff labels exist in English, and in Hindi from R2 (frontend LLD 12.14); patient-facing labels and messages exist in English, Hindi and each regional language the tenant's plan enables; a write for a tenant B branch returns 404

## E15-S12
- E15-S12-AC1: a prescription or report delivered (message accepted by Meta or SMS provider) | delivery completes | the one usage event of that message (E03-S09) carries purpose `document_delivery` and the document type as reporting attributes; retries with the same message ID add nothing, and no separate per-document charge exists
- E15-S12-AC2: the nightly storage job | it runs | it records `documents.storage_mb` per tenant from S3 object sizes under the tenant prefix, and the figure matches an S3 inventory sample within 1% (checked in staging, where S3 Inventory runs; QA attaches the inventory report)

## E16-S03
- E16-S03-AC1: the join link on Android Chrome or iOS Safari (current and previous major versions) | the patient opens it and enters the OTP sent to their verified number | a device check asks for camera and microphone permission with instructions in the patient's language, then a waiting room shows Dr Rao's name, qualification and registration number; QA records a real-device run on each listed browser for each release, because this cannot run in CI
- E16-S03-AC5: the join page | it is used | it is operable by keyboard alone with a visible focus ring, every control has an accessible name read by NVDA and TalkBack, text and icons meet 4.5:1 contrast, and an axe-core scan reports zero serious or critical issues (keyboard, contrast and axe checks run in CI; the NVDA and TalkBack check is a manual pass that QA records for each release); staff labels exist in English, and in Hindi from R2 (frontend LLD 12.14); patient-facing labels and messages exist in English, Hindi and each regional language the tenant's plan enables

## E16-S04
- E16-S04-AC6: the checklist | it is used | it is operable by keyboard alone with a visible focus ring, every control has an accessible name read by NVDA and TalkBack, text and icons meet 4.5:1 contrast, and an axe-core scan reports zero serious or critical issues (keyboard, contrast and axe checks run in CI; the NVDA and TalkBack check is a manual pass that QA records for each release); staff labels exist in English, and in Hindi from R2 (frontend LLD 12.14); patient-facing labels and messages exist in English, Hindi and each regional language the tenant's plan enables; a tenant B consult ID returns 404

## E16-S05
- E16-S05-AC6: the End and prescribe screen | it is used | it is operable by keyboard alone with a visible focus ring, every control has an accessible name read by NVDA and TalkBack, text and icons meet 4.5:1 contrast, and an axe-core scan reports zero serious or critical issues (keyboard, contrast and axe checks run in CI; the NVDA and TalkBack check is a manual pass that QA records for each release); staff labels exist in English, and in Hindi from R2 (frontend LLD 12.14); patient-facing labels and messages exist in English, Hindi and each regional language the tenant's plan enables

## E16-S06
- E16-S06-AC1: the LiveKit deployment | a test call is made | media and TURN traffic terminate on servers in AWS ap-south-1 only, verified by ICE candidate addresses, and no LiveKit Cloud project or analytics endpoint is used; checked on staging and once on production after each LiveKit change, with the ICE candidate log attached to the QA record

## E16-S07
- E16-S07-AC5: the rejoin, reschedule and refund screens | they are used | it is operable by keyboard alone with a visible focus ring, every control has an accessible name read by NVDA and TalkBack, text and icons meet 4.5:1 contrast, and an axe-core scan reports zero serious or critical issues (keyboard, contrast and axe checks run in CI; the NVDA and TalkBack check is a manual pass that QA records for each release); staff labels exist in English, and in Hindi from R2 (frontend LLD 12.14); patient-facing labels and messages exist in English, Hindi and each regional language the tenant's plan enables; a tenant B appointment ID returns 404; each refund or no-show writes audit

## E16-S08
- E16-S08-AC3: any change | it is saved | audit `teleconsult.settings_update` stores before and after; the page is operable by keyboard alone with a visible focus ring, every control has an accessible name read by NVDA and TalkBack, text and icons meet 4.5:1 contrast, and an axe-core scan reports zero serious or critical issues (keyboard, contrast and axe checks run in CI; the NVDA and TalkBack check is a manual pass that QA records for each release); staff labels exist in English, and in Hindi from R2 (frontend LLD 12.14); patient-facing labels and messages exist in English, Hindi and each regional language the tenant's plan enables; a write for a tenant B doctor returns 404

## E17-S01
- E17-S01-AC5: the template editor | it is used | it is operable by keyboard alone with a visible focus ring, every control has an accessible name read by NVDA and TalkBack, text and icons meet 4.5:1 contrast, and an axe-core scan reports zero serious or critical issues (keyboard, contrast and axe checks run in CI; the NVDA and TalkBack check is a manual pass that QA records for each release)

## E17-S02
- E17-S02-AC6: the manual enrolment form | it is used | it is operable by keyboard alone with a visible focus ring, every control has an accessible name read by NVDA and TalkBack, text and icons meet 4.5:1 contrast, and an axe-core scan reports zero serious or critical issues (keyboard, contrast and axe checks run in CI; the NVDA and TalkBack check is a manual pass that QA records for each release); staff labels exist in English, and in Hindi from R2 (frontend LLD 12.14); patient-facing labels and messages exist in English, Hindi and each regional language the tenant's plan enables

## E17-S04
- E17-S04-AC5: the HIS slot hold (E04) gets no answer within 8 s on each of 2 attempts | the patient confirms a follow-up slot | the follow-up is stored as `pending_his` (never confirmed), the patient is told the hospital will confirm and given the hospital phone number, and a front-desk work item is created (E04-S04-AC3); every booking from a nudge writes audit `appointment.book` with source `journey`

## E17-S07
- E17-S07-AC2: a red task passes its response target | the timer fires | it escalates to the nurse supervisor, then to the branch's on-call doctor (the per-branch setting shared with E15-S07), each by in-app alert and an SMS to the verified work mobile on their staff profile; a person without a verified work mobile gets the in-app alert and an email
- E17-S07-AC4: a nurse scoped to branch X | the queue loads | only branch X tasks appear; tenant B task IDs return 404; the page is operable by keyboard alone with a visible focus ring, every control has an accessible name read by NVDA and TalkBack, text and icons meet 4.5:1 contrast, and an axe-core scan reports zero serious or critical issues (keyboard, contrast and axe checks run in CI; the NVDA and TalkBack check is a manual pass that QA records for each release); staff labels exist in English, and in Hindi from R2 (frontend LLD 12.14); patient-facing labels and messages exist in English, Hindi and each regional language the tenant's plan enables

## E17-S08
- E17-S08-AC4: any change | it is saved | audit `journey.rule_update` stores before and after; staff labels exist in English, and in Hindi from R2 (frontend LLD 12.14); patient-facing labels and messages exist in English, Hindi and each regional language the tenant's plan enables; the editor is operable by keyboard alone with a visible focus ring, every control has an accessible name read by NVDA and TalkBack, text and icons meet 4.5:1 contrast, and an axe-core scan reports zero serious or critical issues (keyboard, contrast and axe checks run in CI; the NVDA and TalkBack check is a manual pass that QA records for each release); a write for a tenant B pathway returns 404

## E17-S09
- E17-S09-AC1: a journey message accepted by Meta or the SMS provider | the send completes | the one usage event for that message (E03-S09) carries tenant, facility, provider message ID and purpose `journey` as a reporting attribute; no separate journey meter or charge exists
- E17-S09-AC3: the E05 usage page | it is opened | today's journey counts by purpose, read from the usage ledger directly (not the hourly roll-up), appear within 15 minutes

## E18-S01
- E18-S01-AC2: the survey sender | it decides whom to invite | a test proves the decision depends only on completion, channel and age, never on any expected sentiment, rating history or complaint history; a patient under 18 is invited only when a guardian's consent for surveys is recorded (DPDP Act s.9, Rule 10)
- E18-S01-AC3: the patient answers 4 structured questions (waiting time, explanation, courtesy, cleanliness; 1-5) and an optional comment | they submit | one response keyed to the appointment is stored and is final (the response store is append-only); a second submission for the same visit is not stored and the patient is told their answer was already recorded
- E18-S01 notes changed

## E18-S02
- E18-S02-AC1: a patient writes I want to complain about billing on WhatsApp | the assistant detects the intent or the patient taps Complaint | a ticket is created with a reference such as CMP-000045 (a per-tenant counter) and the tenant's acknowledgement and resolution deadlines are stated
- E18-S02-AC6: the desk complaint form | it is used | ticket creation writes audit `complaint.create`; the form is operable by keyboard alone with a visible focus ring, every control has an accessible name read by NVDA and TalkBack, text and icons meet 4.5:1 contrast, and an axe-core scan reports zero serious or critical issues (keyboard, contrast and axe checks run in CI; the NVDA and TalkBack check is a manual pass that QA records for each release); staff labels exist in English, and in Hindi from R2 (frontend LLD 12.14); patient-facing labels and messages exist in English, Hindi and each regional language the tenant's plan enables

## E18-S03
- E18-S03-AC6: staff confirm or change tags and set severity | they save | audit `complaint.triage` records suggested and confirmed values and the actor; a tenant B ticket returns 404; the triage panel is operable by keyboard alone with a visible focus ring, every control has an accessible name read by NVDA and TalkBack, text and icons meet 4.5:1 contrast, and an axe-core scan reports zero serious or critical issues (keyboard, contrast and axe checks run in CI; the NVDA and TalkBack check is a manual pass that QA records for each release); staff labels exist in English, and in Hindi from R2 (frontend LLD 12.14); patient-facing labels and messages exist in English, Hindi and each regional language the tenant's plan enables

## E18-S04
- E18-S04-AC5: the complaints board | it is used | it is operable by keyboard alone with a visible focus ring, every control has an accessible name read by NVDA and TalkBack, text and icons meet 4.5:1 contrast, and an axe-core scan reports zero serious or critical issues (keyboard, contrast and axe checks run in CI; the NVDA and TalkBack check is a manual pass that QA records for each release); staff labels exist in English, and in Hindi from R2 (frontend LLD 12.14); patient-facing labels and messages exist in English, Hindi and each regional language the tenant's plan enables

## E18-S05
- E18-S05-AC4: the CAPA screen | it is used | it is operable by keyboard alone with a visible focus ring, every control has an accessible name read by NVDA and TalkBack, text and icons meet 4.5:1 contrast, and an axe-core scan reports zero serious or critical issues (keyboard, contrast and axe checks run in CI; the NVDA and TalkBack check is a manual pass that QA records for each release); staff labels exist in English, and in Hindi from R2 (frontend LLD 12.14); patient-facing labels and messages exist in English, Hindi and each regional language the tenant's plan enables; a tenant B CAPA returns 404

## E18-S06
- E18-S06-AC4: the report screen and its exports | they are used | each export writes audit `report.export`; a tenant B branch ID returns 404; it is operable by keyboard alone with a visible focus ring, every control has an accessible name read by NVDA and TalkBack, text and icons meet 4.5:1 contrast, and an axe-core scan reports zero serious or critical issues (keyboard, contrast and axe checks run in CI; the NVDA and TalkBack check is a manual pass that QA records for each release); staff labels exist in English, and in Hindi from R2 (frontend LLD 12.14); patient-facing labels and messages exist in English, Hindi and each regional language the tenant's plan enables

## E18-S07
- E18-S07-AC5: the scorecard | it is opened | a tenant B doctor ID returns 404, every view of free-text comments writes audit `feedback.comment_view`, and charts have a table alternative; it is operable by keyboard alone with a visible focus ring, every control has an accessible name read by NVDA and TalkBack, text and icons meet 4.5:1 contrast, and an axe-core scan reports zero serious or critical issues (keyboard, contrast and axe checks run in CI; the NVDA and TalkBack check is a manual pass that QA records for each release); staff labels exist in English, and in Hindi from R2 (frontend LLD 12.14); patient-facing labels and messages exist in English, Hindi and each regional language the tenant's plan enables

## E18-S08
- E18-S08-AC5: a rating is excluded under the moderation policy (abuse, personal data) | the exclusion is saved | a reason is mandatory, audit `rating.remove` records the actor, reason and response, the stored response itself is never edited or deleted (append-only), and summaries and scorecards leave it out from their next refresh
- E18-S08-AC6: the public summary on the patient web app | it renders | it shows only that tenant's own doctors; it is operable by keyboard alone with a visible focus ring, every control has an accessible name read by NVDA and TalkBack, text and icons meet 4.5:1 contrast, and an axe-core scan reports zero serious or critical issues (keyboard, contrast and axe checks run in CI; the NVDA and TalkBack check is a manual pass that QA records for each release); staff labels exist in English, and in Hindi from R2 (frontend LLD 12.14); patient-facing labels and messages exist in English, Hindi and each regional language the tenant's plan enables

## E18-S09
- E18-S09-AC3: any change | it is saved | audit `feedback.settings_update` stores before and after; the page is operable by keyboard alone with a visible focus ring, every control has an accessible name read by NVDA and TalkBack, text and icons meet 4.5:1 contrast, and an axe-core scan reports zero serious or critical issues (keyboard, contrast and axe checks run in CI; the NVDA and TalkBack check is a manual pass that QA records for each release); staff labels exist in English, and in Hindi from R2 (frontend LLD 12.14); patient-facing labels and messages exist in English, Hindi and each regional language the tenant's plan enables; a write for a tenant B branch returns 404

## E18-S10
- E18-S10-AC1: a survey message accepted by Meta | the send completes | the one usage event for that message (E03-S09) carries tenant, facility, Meta message ID and purpose `survey` as a reporting attribute; no separate survey meter or charge exists
- E18-S10-AC3: the E05 usage page | it is opened | today's survey counts by purpose, read from the usage ledger directly (not the hourly roll-up), appear within 15 minutes

## E19-S01
- E19-S01-AC7: the settings page | it is used | it is operable by keyboard alone with a visible focus ring, every control has an accessible name read by NVDA and TalkBack, text and icons meet 4.5:1 contrast, and an axe-core scan reports zero serious or critical issues (keyboard, contrast and axe checks run in CI; the NVDA and TalkBack check is a manual pass that QA records for each release); staff labels exist in English, and in Hindi from R2 (frontend LLD 12.14); patient-facing labels and messages exist in English, Hindi and each regional language the tenant's plan enables; the isolation test proves tenant A's OAuth tokens are never readable or usable in a tenant B context

## E19-S03
- E19-S03-AC2: the signature is missing or wrong | the webhook is received | the response is 401, nothing is written to business tables, and a security event `security.webhook_signature_invalid` is logged with tenant and source IP

## E19-S04
- E19-S04-AC1: the tenant's gateway supports WhatsApp native payment cards (Razorpay or PayU) and the tenant's account is enabled for them | a payment is requested | the patient receives a native payment card showing amount, doctor, date and time; QA runs this in the gateway's test mode, and an account not enabled for cards takes the payment-link path of AC2

## E19-S05
- E19-S05-AC1: an appointment with INR 800 due | the cashier taps Show QR | a single-use UPI QR for 80000 paise is created through the tenant's gateway with reference = intent ID and expires after the tenant time (default 15 minutes); if the gateway cannot create a single-use, fixed-amount QR, the cashier sees Send payment link instead and no QR is shown
- E19-S05-AC4: the gateway QR API times out after 10 s | Show QR is tapped | an error with Retry appears and no intent is left open; the screen is operable by keyboard alone with a visible focus ring, every control has an accessible name read by NVDA and TalkBack, text and icons meet 4.5:1 contrast, and an axe-core scan reports zero serious or critical issues (keyboard, contrast and axe checks run in CI; the NVDA and TalkBack check is a manual pass that QA records for each release)
- E19-S05-AC5: a cashier of tenant A branch X | they open a QR for a tenant B intent or another branch's intent | the API returns 404 in both cases (existence is never revealed); QR creation and closing write audit `payment.qr_create` and `payment.qr_close`; staff labels exist in English, and in Hindi from R2 (frontend LLD 12.14); patient-facing labels and messages exist in English, Hindi and each regional language the tenant's plan enables

## E19-S07
- E19-S07-AC6: the refund screen | a cashier of tenant A uses it | a tenant B payment ID returns 404; it is operable by keyboard alone with a visible focus ring, every control has an accessible name read by NVDA and TalkBack, text and icons meet 4.5:1 contrast, and an axe-core scan reports zero serious or critical issues (keyboard, contrast and axe checks run in CI; the NVDA and TalkBack check is a manual pass that QA records for each release); staff labels exist in English, and in Hindi from R2 (frontend LLD 12.14); patient-facing labels and messages exist in English, Hindi and each regional language the tenant's plan enables

## E19-S08
- E19-S08-AC1: 06:00 tenant time | the reconciliation job runs for the previous day | it reads the gateway's payments and settlement report through the tenant's credentials and matches each item to a SlotSense intent, appointment and HIS receipt; for a gateway without a settlement-report API, the finance manager uploads the gateway's settlement file and the same matching runs
- E19-S08-AC5: the reconciliation view | it is exported | a CSV with all items and categories is produced; the view is operable by keyboard alone with a visible focus ring, every control has an accessible name read by NVDA and TalkBack, text and icons meet 4.5:1 contrast, and an axe-core scan reports zero serious or critical issues (keyboard, contrast and axe checks run in CI; the NVDA and TalkBack check is a manual pass that QA records for each release); staff labels exist in English, and in Hindi from R2 (frontend LLD 12.14); patient-facing labels and messages exist in English, Hindi and each regional language the tenant's plan enables; tenant A's run uses only tenant A's gateway credentials and data

## E19-S09
- E19-S09-AC3: any change | it is saved | audit `payments.rules_update` stores before and after; staff labels exist in English, and in Hindi from R2 (frontend LLD 12.14); patient-facing labels and messages exist in English, Hindi and each regional language the tenant's plan enables; the page is operable by keyboard alone with a visible focus ring, every control has an accessible name read by NVDA and TalkBack, text and icons meet 4.5:1 contrast, and an axe-core scan reports zero serious or critical issues (keyboard, contrast and axe checks run in CI; the NVDA and TalkBack check is a manual pass that QA records for each release); a write for tenant B returns 404

## E20-S02
- E20-S02-AC5: the estimate builder | it is used | it is operable by keyboard alone with a visible focus ring, every control has an accessible name read by NVDA and TalkBack, text and icons meet 4.5:1 contrast, and an axe-core scan reports zero serious or critical issues (keyboard, contrast and axe checks run in CI; the NVDA and TalkBack check is a manual pass that QA records for each release)

## E20-S03
- E20-S03-AC2: a file over 10 MB or of another type, or one that fails the malware scan | it is uploaded | it is rejected with a message in the caregiver's language; the file itself is not kept (an infected file is deleted from quarantine), and only a document record marked `infected`, never served, stays as evidence
- E20-S03-AC5: a caregiver of tenant A | they upload to a case | the case must belong to their verified account in tenant A, else 404; each upload writes audit `insurance.doc_upload`; the upload page is operable by keyboard alone with a visible focus ring, every control has an accessible name read by NVDA and TalkBack, text and icons meet 4.5:1 contrast, and an axe-core scan reports zero serious or critical issues (keyboard, contrast and axe checks run in CI; the NVDA and TalkBack check is a manual pass that QA records for each release); staff labels exist in English, and in Hindi from R2 (frontend LLD 12.14); patient-facing labels and messages exist in English, Hindi and each regional language the tenant's plan enables

## E20-S04
- E20-S04-AC6: each confirm or correction | it is saved | audit `insurance.field_confirm` records actor, field and whether it was accepted or corrected; a tenant B case returns 404; the review screen is operable by keyboard alone with a visible focus ring, every control has an accessible name read by NVDA and TalkBack, text and icons meet 4.5:1 contrast, and an axe-core scan reports zero serious or critical issues (keyboard, contrast and axe checks run in CI; the NVDA and TalkBack check is a manual pass that QA records for each release); staff labels exist in English, and in Hindi from R2 (frontend LLD 12.14); patient-facing labels and messages exist in English, Hindi and each regional language the tenant's plan enables

## E20-S06
- E20-S06-AC5: the case timeline screen | it is used | timers are shown in text, not colour alone; it is operable by keyboard alone with a visible focus ring, every control has an accessible name read by NVDA and TalkBack, text and icons meet 4.5:1 contrast, and an axe-core scan reports zero serious or critical issues (keyboard, contrast and axe checks run in CI; the NVDA and TalkBack check is a manual pass that QA records for each release); staff labels exist in English, and in Hindi from R2 (frontend LLD 12.14); patient-facing labels and messages exist in English, Hindi and each regional language the tenant's plan enables; a tenant B case returns 404

## E20-S07
- E20-S07-AC4: an emergency registration | it is saved | audit `encounter.emergency_flag` records who set the flag; the registration screen is operable by keyboard alone with a visible focus ring, every control has an accessible name read by NVDA and TalkBack, text and icons meet 4.5:1 contrast, and an axe-core scan reports zero serious or critical issues (keyboard, contrast and axe checks run in CI; the NVDA and TalkBack check is a manual pass that QA records for each release); staff labels exist in English, and in Hindi from R2 (frontend LLD 12.14); patient-facing labels and messages exist in English, Hindi and each regional language the tenant's plan enables

## E20-S08
- E20-S08-AC3: an amount above the gateway's UPI per-transaction limit for the hospital | the patient pays by UPI | the gateway's refusal, whatever code it uses, is returned as 422 `payment_rejected` and shown with other methods, and the desk sees the error (QA uses the gateway's test mode or a stub that returns the refusal)

## E20-S09
- E20-S09-AC3: any change | it is saved | audit `insurance.settings_update` stores before and after; the page is operable by keyboard alone with a visible focus ring, every control has an accessible name read by NVDA and TalkBack, text and icons meet 4.5:1 contrast, and an axe-core scan reports zero serious or critical issues (keyboard, contrast and axe checks run in CI; the NVDA and TalkBack check is a manual pass that QA records for each release); staff labels exist in English, and in Hindi from R2 (frontend LLD 12.14); patient-facing labels and messages exist in English, Hindi and each regional language the tenant's plan enables; a write for a tenant B payer returns 404

## E20-S10
- E20-S10-AC3: the E05 cost view | it is opened by SlotSense operations | AI document-read cost per tenant, read from the usage ledger directly (not the hourly roll-up), appears within 15 minutes

## E21-S01
- E21-S01-AC5: the register | it is used | it is operable by keyboard alone with a visible focus ring, every control has an accessible name read by NVDA and TalkBack, text and icons meet 4.5:1 contrast, and an axe-core scan reports zero serious or critical issues (keyboard, contrast and axe checks run in CI; the NVDA and TalkBack check is a manual pass that QA records for each release); staff labels exist in English, and in Hindi from R2 (frontend LLD 12.14); patient-facing labels and messages exist in English, Hindi and each regional language the tenant's plan enables; every upload writes audit `document.create`

## E21-S02
- E21-S02-AC5: the approval screen | it is used | it is operable by keyboard alone with a visible focus ring, every control has an accessible name read by NVDA and TalkBack, text and icons meet 4.5:1 contrast, and an axe-core scan reports zero serious or critical issues (keyboard, contrast and axe checks run in CI; the NVDA and TalkBack check is a manual pass that QA records for each release); staff labels exist in English, and in Hindi from R2 (frontend LLD 12.14); patient-facing labels and messages exist in English, Hindi and each regional language the tenant's plan enables; a tenant B document returns 404

## E21-S05
- E21-S05-AC4: the acknowledgement screen on a phone | it is used | it is operable by keyboard alone with a visible focus ring, every control has an accessible name read by NVDA and TalkBack, text and icons meet 4.5:1 contrast, and an axe-core scan reports zero serious or critical issues (keyboard, contrast and axe checks run in CI; the NVDA and TalkBack check is a manual pass that QA records for each release); staff labels exist in English, and in Hindi from R2 (frontend LLD 12.14); patient-facing labels and messages exist in English, Hindi and each regional language the tenant's plan enables

## E21-S07
- E21-S07-AC7: the assistant panel | it is used | citations render as links to the cited version; it is operable by keyboard alone with a visible focus ring, every control has an accessible name read by NVDA and TalkBack, text and icons meet 4.5:1 contrast, and an axe-core scan reports zero serious or critical issues (keyboard, contrast and axe checks run in CI; the NVDA and TalkBack check is a manual pass that QA records for each release); staff labels exist in English, and in Hindi from R2 (frontend LLD 12.14); patient-facing labels and messages exist in English, Hindi and each regional language the tenant's plan enables; the isolation eval proves a tenant A user never retrieves a tenant B chunk

## E21-S08
- E21-S08-AC4: the owner's inbox | it is used | audit `knowledge.question_route` and `knowledge.owner_answer` are written, only the tenant's own owners receive its questions; it is operable by keyboard alone with a visible focus ring, every control has an accessible name read by NVDA and TalkBack, text and icons meet 4.5:1 contrast, and an axe-core scan reports zero serious or critical issues (keyboard, contrast and axe checks run in CI; the NVDA and TalkBack check is a manual pass that QA records for each release); staff labels exist in English, and in Hindi from R2 (frontend LLD 12.14); patient-facing labels and messages exist in English, Hindi and each regional language the tenant's plan enables

## E21-S10
- E21-S10-AC3: any change | it is saved | audit `knowledge.settings_update` stores before and after; the page is operable by keyboard alone with a visible focus ring, every control has an accessible name read by NVDA and TalkBack, text and icons meet 4.5:1 contrast, and an axe-core scan reports zero serious or critical issues (keyboard, contrast and axe checks run in CI; the NVDA and TalkBack check is a manual pass that QA records for each release); staff labels exist in English, and in Hindi from R2 (frontend LLD 12.14); patient-facing labels and messages exist in English, Hindi and each regional language the tenant's plan enables; a write for a tenant B scope returns 404

## E21-S11
- E21-S11-AC3: the E05 cost view | it is opened | answer counts, token cost and storage per tenant, read from the usage ledger directly (not the hourly roll-up), appear within 15 minutes of the last event

## E22-S01
- E22-S01-AC1: the analytics roll-up tables (ordinary tables refreshed per tenant, not materialized views) | permissions are inspected | every roll-up table has row-level security forced with the tenant policy on the transaction's `app.tenant_id`, the application role can only SELECT through that policy, and only the scheduler's refresh role writes
- E22-S01-AC2: a session with tenant A context | the isolation suite queries every analytics view and function | zero tenant B rows are returned, and a query without tenant context raises an error (SQLSTATE 42501) and returns no rows, never all rows
- E22-S01-AC3: the scheduler leader | the refresh runs every 15 minutes | each tenant's rows are rebuilt in one transaction per tenant (the refreshed date range deleted and inserted again), readers see the previous rows until it commits and are not blocked, and each page shows Data as of with the refresh time
- E22-S01-AC6: a refresh or a permission change on analytics objects | it happens | each refresh records start, end, rows and status, grants change only through migrations, and a CI test fails on any analytics table without forced row-level security or any grant beyond SELECT to the application role
- E22-S01 title changed
- E22-S01 i_want changed

## E22-S02
- E22-S02-AC3: any chart | it is rendered | an equivalent data table is available; it is operable by keyboard alone with a visible focus ring, every control has an accessible name read by NVDA and TalkBack, text and icons meet 4.5:1 contrast, and an axe-core scan reports zero serious or critical issues (keyboard, contrast and axe checks run in CI; the NVDA and TalkBack check is a manual pass that QA records for each release); staff labels exist in English, and in Hindi from R2 (frontend LLD 12.14); patient-facing labels and messages exist in English, Hindi and each regional language the tenant's plan enables

## E22-S03
- E22-S03-AC4: the report | it is used | a tenant B doctor ID returns no data, each export writes audit `analytics.export`; it is operable by keyboard alone with a visible focus ring, every control has an accessible name read by NVDA and TalkBack, text and icons meet 4.5:1 contrast, and an axe-core scan reports zero serious or critical issues (keyboard, contrast and axe checks run in CI; the NVDA and TalkBack check is a manual pass that QA records for each release); staff labels exist in English, and in Hindi from R2 (frontend LLD 12.14); patient-facing labels and messages exist in English, Hindi and each regional language the tenant's plan enables

## E22-S04
- E22-S04-AC2: a branch whose lab and radiology reports arrive without diagnostic-start times (its LIS or RIS does not send them through E15-S06) | KPI 23 is requested | it shows Not available: no diagnostic start events, and is never estimated
- E22-S04-AC3: a branch whose LIS or RIS sends, for each outpatient lab or imaging test, the diagnostic appointment time or the patient's arrival at the lab or imaging desk, and the diagnostic-start time | KPI 23 is computed | it applies the KPI 22 rules (scheduled time for appointments, arrival for walk-ins, zero if early), outpatients only, lab and imaging only, monthly with no sampling, and tests without both times are counted and listed as exclusions
- E22-S04-AC5: the KPI view | it is used | each export writes audit `kpi.export`, a branch admin sees only their branch and a tenant B branch returns no data; it is operable by keyboard alone with a visible focus ring, every control has an accessible name read by NVDA and TalkBack, text and icons meet 4.5:1 contrast, and an axe-core scan reports zero serious or critical issues (keyboard, contrast and axe checks run in CI; the NVDA and TalkBack check is a manual pass that QA records for each release); staff labels exist in English, and in Hindi from R2 (frontend LLD 12.14); patient-facing labels and messages exist in English, Hindi and each regional language the tenant's plan enables
- E22-S04 notes changed

## E22-S05
- E22-S05-AC4: the revenue report | it is used | each export writes audit `analytics.export`, a tenant B branch returns no data; charts have table alternatives; it is operable by keyboard alone with a visible focus ring, every control has an accessible name read by NVDA and TalkBack, text and icons meet 4.5:1 contrast, and an axe-core scan reports zero serious or critical issues (keyboard, contrast and axe checks run in CI; the NVDA and TalkBack check is a manual pass that QA records for each release); staff labels exist in English, and in Hindi from R2 (frontend LLD 12.14); patient-facing labels and messages exist in English, Hindi and each regional language the tenant's plan enables

## E22-S06
- E22-S06-AC5: Langfuse is unavailable when the refresh runs | AI quality is shown | the last available scores are shown with their date; tenant A never sees another tenant's costs; each export writes audit `analytics.export`; it is operable by keyboard alone with a visible focus ring, every control has an accessible name read by NVDA and TalkBack, text and icons meet 4.5:1 contrast, and an axe-core scan reports zero serious or critical issues (keyboard, contrast and axe checks run in CI; the NVDA and TalkBack check is a manual pass that QA records for each release); staff labels exist in English, and in Hindi from R2 (frontend LLD 12.14); patient-facing labels and messages exist in English, Hindi and each regional language the tenant's plan enables

## E22-S07
- E22-S07-AC4: the compliance view | it is used | each export writes audit `analytics.export`, a tenant B branch returns no data; it is operable by keyboard alone with a visible focus ring, every control has an accessible name read by NVDA and TalkBack, text and icons meet 4.5:1 contrast, and an axe-core scan reports zero serious or critical issues (keyboard, contrast and axe checks run in CI; the NVDA and TalkBack check is a manual pass that QA records for each release); staff labels exist in English, and in Hindi from R2 (frontend LLD 12.14); patient-facing labels and messages exist in English, Hindi and each regional language the tenant's plan enables

## E22-S08
- E22-S08-AC4: the league table | it is used | a tenant B branch never appears, each export writes audit `analytics.export`; it is operable by keyboard alone with a visible focus ring, every control has an accessible name read by NVDA and TalkBack, text and icons meet 4.5:1 contrast, and an axe-core scan reports zero serious or critical issues (keyboard, contrast and axe checks run in CI; the NVDA and TalkBack check is a manual pass that QA records for each release); staff labels exist in English, and in Hindi from R2 (frontend LLD 12.14); patient-facing labels and messages exist in English, Hindi and each regional language the tenant's plan enables

## E22-S09
- E22-S09-AC4: the export scheduler screen | it is used | recipients can only be active staff of the same tenant; it is operable by keyboard alone with a visible focus ring, every control has an accessible name read by NVDA and TalkBack, text and icons meet 4.5:1 contrast, and an axe-core scan reports zero serious or critical issues (keyboard, contrast and axe checks run in CI; the NVDA and TalkBack check is a manual pass that QA records for each release); staff labels exist in English, and in Hindi from R2 (frontend LLD 12.14); patient-facing labels and messages exist in English, Hindi and each regional language the tenant's plan enables

## E22-S10
- E22-S10-AC3: any change | it is saved | audit `analytics.settings_update` stores before and after; the page is operable by keyboard alone with a visible focus ring, every control has an accessible name read by NVDA and TalkBack, text and icons meet 4.5:1 contrast, and an axe-core scan reports zero serious or critical issues (keyboard, contrast and axe checks run in CI; the NVDA and TalkBack check is a manual pass that QA records for each release); staff labels exist in English, and in Hindi from R2 (frontend LLD 12.14); patient-facing labels and messages exist in English, Hindi and each regional language the tenant's plan enables; a write for a tenant B branch grouping returns 404

## E22-S11
- E22-S11-AC1: a tenant with the embedded BI add-on | an analyst opens it | the backend requests a guest token server-side with tenant scope from the BI tool chosen in DECISIONS-FOR-USER item 22 (for Superset an RLS clause, for Metabase locked parameters); the browser never calls the BI token API, and the story is not ready until that decision is recorded
- E22-S11-AC4: a guest token is issued | the embed loads | audit `bi.token_issue` records user, tenant scope and expiry (at most 5 minutes); the SlotSense AI page around the embed is operable by keyboard alone with a visible focus ring, every control has an accessible name read by NVDA and TalkBack, text and icons meet 4.5:1 contrast, and an axe-core scan reports zero serious or critical issues (keyboard, contrast and axe checks run in CI; the NVDA and TalkBack check is a manual pass that QA records for each release); staff labels exist in English, and in Hindi from R2 (frontend LLD 12.14); patient-facing labels and messages exist in English, Hindi and each regional language the tenant's plan enables
