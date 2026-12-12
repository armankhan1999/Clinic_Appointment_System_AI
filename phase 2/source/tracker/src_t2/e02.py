"""E02 Privacy, security and compliance centre: stories S01-S06."""
from common import (BE, COMP, DBA, FEE, OPSE, UI, SECE, EP, EV, P, T, Story, ref)

CMP = "apps/backend/src/clinic/compliance"
CHN = "apps/backend/src/clinic/channels"

# ---------------------------------------------------------------- E02-S01
s = Story("E02-S01", sec="DPO-only privacy settings that govern personal-data retention",
          doc="consent-notice, retention and privacy-contact endpoints and tenant settings")
db = s.t("DB", DBA, 6, "Create notice versions, privacy contacts and retention policies with the 365-day log floor",
    f"Tenant revisions 0012 ({T('notice_versions')}) and 0022 ({T('privacy_contacts', 'retention_policies')}) per data LLD 3.15, RLS T1 with FORCE; "
    f"{T('platform.retention_classes')} seeded in platform revision p004 with each class's minimum, so a CHECK-backed trigger refuses audit and "
    f"security log periods below 365 days even if the service is bypassed. Reversible while no consent row exists. Done when: both revisions "
    f"round-trip and a direct insert below the floor fails.", acs=[1, 2], deps=["P2-S04-T05"], tag="db")
be = s.t("BE", BE, 8, "Publish notice versions per language and set retention periods and privacy contacts, DPO only",
    f"`{CMP}/app/notices.py`, `{CMP}/app/retention_policies.py`, `{CMP}/api/staff.py`: "
    f"{EP('GET /api/v1/consent-notices', 'POST /api/v1/consent-notices', 'POST /api/v1/consent-notices/{notice_id}/publish', 'GET /api/v1/retention-policies', 'PUT /api/v1/retention-policies', 'GET /api/v1/privacy-contacts', 'PUT /api/v1/privacy-contacts')}. "
    f"Publishing English and Hindi wording creates a new notice version; new consents point at it and existing {T('consent_records')} keep theirs "
    f"(AC1). Audit or security log retention below 365 days returns 422 {P('retention_below_minimum')} citing the floor (AC2, NFR-PRIV-2). A user "
    f"without the DPO permission gets 403 {P('forbidden')} (AC4). Every change writes audit with before and after hashes and emails the DPO and chain "
    f"admin from the platform domain (AC5). Done when: AC1, AC2, AC4 and AC5 pass in `apps/backend/tests/integration/compliance/test_privacy_settings.py`.",
    acs=[1, 2, 4, 5], deps=[db, "P3-S05-T02"], tag="be")
chk = s.t("BE", BE, 2, "Expose the 'Privacy contacts missing' go-live checklist item",
    f"`Compliance.checklist_items()` in `{CMP}/contracts.py` returns item `privacy_contacts` as blocked with 'Privacy contacts missing' when no DPO "
    f"email or breach contact exists; the onboarding checklist (E05-S01) and branch go-live gate (E05-S03) consume it, so activation is blocked "
    f"(AC3). Done when: a contract test shows the item blocked, then done after contacts are saved.", acs=[3], deps=[be], tag="chk")
fe = s.t("FE", FEE, 3, "Add privacy settings client with If-Match and field errors",
    "Client and schemas for notices, retention policies and privacy contacts; If-Match on PUT; mapping of `RETENTION_BELOW_MINIMUM` to the field "
    "with the floor; step-up on retention changes (`STEP_UP_REQUIRED`). Done when: Vitest covers the mappings.",
    acs=[2, 4], deps=[be], tag="fe")
ui = s.t("FE", UI, 6, "Build the privacy settings screen for the DPO in English",
    "`apps/web/app/(staff)/settings/privacy/page.tsx`: retention per category with the legal floor shown, notice wording editor per language with "
    "version history, DPO, grievance and breach contacts. Every control labelled, errors announced, contrast at least 4.5:1. Done when: AC6 passes "
    "keyboard and axe checks in English (staff screens add Hindi in R2).", acs=[1, 2, 6], deps=[fe], tag="ui")
s.t("SEC", SECE, 3, "Review privacy settings for role enforcement and audit completeness",
    "Check DPO-only writes across roles and branch scopes, that notice versions are immutable once published, and that audit rows carry hashes, "
    "not contact details. Verifies CTL-15, CTL-44 and CTL-57. Done when: findings fixed with tests.", acs=[1, 4, 5], deps=[be])
s.t("DOC", BE, 2, "Document notices, retention and privacy-contact settings",
    "Endpoints, `RETENTION_BELOW_MINIMUM`, the 365-day floor and the default periods (Proposed; clinical retention is set by the hospital and its "
    "counsel, Not verified per state) in `docs/api/staff-api.md`. Done when: documented.", acs=[1, 2], deps=[be])
s.qa(6, "Automate: AC1 publish v2 and a new consent uses it while an old one keeps v1; AC2 364-day log retention gives 422 with the floor; AC3 "
    "checklist shows 'Privacy contacts missing' and go-live is refused; AC4 branch admin 403; AC5 audit before/after and two emails; AC6 Playwright "
    "`apps/web/tests/e2e/privacy-settings.spec.ts` with axe in English, plus the manual NVDA and TalkBack pass QA records for the release. Done when: all six criteria pass in CI.",
    deps=[be, chk, ui, ref("E05-S03", "be")])

# ---------------------------------------------------------------- E02-S02
s = Story("E02-S02", sec="consent evidence for personal and children's data",
          doc="consent endpoints for staff and patients")
db = s.t("DB", DBA, 4, "Create the append-only consent ledger with a trigger that refuses UPDATE and DELETE",
    f"Revision 0012: {T('consent_records')} (tenant, patient or account holder, purpose, notice version, language, channel, actor `patient`, "
    f"`staff_verbal` or `guardian`, staff id, UTC time), RLS T1 with FORCE, and a trigger that raises on UPDATE or DELETE for every role including "
    f"`clinic_migrator`; corrections are new rows (AC4). Done when: UPDATE and DELETE fail for each runtime role and the owner in a migration test.",
    acs=[4], deps=[ref("E02-S01", "db")], tag="db")
bf = s.t("DB", DBA, 3, "Backfill Phase 1 consents as `phase1-v1` ledger events",
    f"In revision 0012: insert notice version `phase1-v1` and one {T('consent_records')} row per Phase 1 patient with `consent_at`, keeping the original "
    f"time and `consent_source`; counts asserted equal; downgrade allowed only while only `phase1-v1` rows exist. Done when: AC3 holds on a seeded copy.",
    acs=[3], deps=[db], tag="bf")
be = s.t("BE", BE, 8, "Show the privacy notice before personal data is asked and record consent per purpose",
    f"`{CMP}/app/consents.py` (`Consents.record`, `Consents.has_consent`) and `{CHN}/app/inbound.py`: a new WhatsApp contact gets the tenant's notice "
    f"in their language before any personal question; tapping 'I agree' writes a ledger row with tenant, patient, purpose, notice version, language, "
    f"channel, actor `patient` and UTC time (AC1). Purposes `booking_and_reminders` (needed for the service) and `survey` (the backlog's 'surveys and health tips'; optional, "
    f"off by default) are granted separately, and the notification service (P4-S07) checks `has_consent` so optional messages are never sent "
    f"without it (AC2). Done when: AC1 and AC2 pass in `apps/backend/tests/integration/compliance/test_consent_capture.py`.",
    acs=[1, 2], deps=[db, ref("E03-S02", "worker"), "P4-S07-T01"], tag="be")
be2 = s.t("BE", BE, 4, "Record desk consent, protect children's optional consent and scope consent reads to the tenant",
    f"{EP('POST /api/v1/persons/{person_id}/consents', 'GET /api/v1/consents')}: desk consent has actor `staff_verbal`, the staff id and the notice "
    f"version read out, and the notice is sent to the patient by message (AC5). For a dependant under 18 (age from the person's date of birth; family links from E06-S01-T01; E06-S07 records the guardian's consent and depends on this story) optional marketing or profiling "
    f"purposes are refused without verifiable parental consent while health-service messages continue (AC6). Another tenant's patient returns 404 "
    f"(AC7). Done when: AC5-AC7 pass in `apps/backend/tests/integration/compliance/test_consent_desk.py`.",
    acs=[5, 6, 7], deps=[be, "E06-S01-T01"], tag="be2")
s.t("SEC", SECE, 4, "Review the consent ledger for immutability, children's rules and isolation",
    "Attempt ledger tampering through every role and through the API, forge actor or notice version in requests, and probe cross-tenant consent "
    "reads. Verifies CTL-44, CTL-16 and CTL-57. Done when: findings fixed with tests.", acs=[4, 6, 7], deps=[be2])
s.t("DOC", BE, 2, "Document consent purposes and endpoints",
    "Purposes, actors, the append-only rule and the consent endpoints in `docs/api/staff-api.md`. Done when: documented.",
    acs=[2, 5], deps=[be2])
s.qa(6, "Automate: AC1 first WhatsApp message gets the notice before personal questions and the ledger row fields; AC2 booking-only consent blocks "
    "optional messages; AC3 migration counts and `phase1-v1`; AC4 UPDATE and DELETE refused for every role; AC5 desk consent row and notice message; "
    "AC6 under-18 dependant optional consent refused; AC7 cross-tenant 404 in the P2-S10 suite. Done when: all seven criteria pass in CI.",
    deps=[bf, be2])

# ---------------------------------------------------------------- E02-S03
s = Story("E02-S03", sec="consent withdrawal for personal data processing",
          doc="withdrawal endpoints and the per-language stop-word tenant setting")
cc = s.t("DOC", COMP, 1, "Confirm with counsel whether one confirmation message after withdrawal is allowed",
    "Before the build task, record counsel's answer on sending exactly one confirmation after a withdrawal (AC4 is Proposed; Not verified) in "
    "`docs/compliance/consent-withdrawal.md`, with the DPDP section it relies on. Done when: the answer is recorded; if counsel says no, the product "
    "owner amends AC4 before E02-S03-T02 starts.", acs=[4], tag="counsel")
be = s.t("BE", BE, 6, "Withdraw consent by STOP or one tap, stop messages within 60 seconds and keep bookings",
    f"`{CMP}/app/consents.py` `withdraw()` and `{CHN}/app/inbound.py`: 'STOP' or the tenant's stop word per language shows what will stop and one "
    f"Confirm button (AC1). Confirming writes a withdrawal row and {EV('consent.withdrawn')}; the notification service's consent check (P4-S07) "
    f"reads a cache of at most 60 s, so no reminder, survey or marketing message is sent later than that (AC2). Future appointments are not "
    f"cancelled: they get a 'Consent withdrawn' flag for the front desk and the patient is told to call the hospital (AC3). Exactly one confirmation "
    f"is sent on the same channel and nothing after it (AC4). Staff attempts to grant consent again are refused; only the patient, or the account "
    f"holder for a dependant, can grant it again (AC5). Endpoints {EP('POST /api/patient/v1/consents/{consent_id}/withdraw', 'POST /api/v1/consents/{consent_id}/withdraw')}. "
    f"Done when: AC1-AC5 pass in `apps/backend/tests/integration/compliance/test_consent_withdrawal.py`.",
    acs=[1, 2, 3, 4, 5], deps=[cc, ref("E02-S02", "be2"), "P4-S07-T01"], tag="be")
fe = s.t("FE", FEE, 2, "Wire consent read and withdrawal in the patient app",
    "`apps/patient` client for `GET /consents` and withdraw with `Idempotency-Key`, OTP session required. Done when: Vitest covers the withdraw "
    "call and the announced result.", acs=[6], deps=[be], tag="fe")
ui = s.t("FE", UI, 4, "Build the patient privacy menu and the staff 'Consent withdrawn' flag",
    "`apps/patient/app/[lang]/consent/page.tsx`: purposes, a labelled 'Withdraw consent' control and a confirmation announced through `aria-live`; staff "
    "appointment rows in `apps/web` show 'Consent withdrawn' as text. Done when: AC6 passes axe and a screen-reader announcement check, and AC3's "
    "flag renders.", acs=[3, 6], deps=[fe], tag="ui")
s.t("SEC", SECE, 2, "Review withdrawal for completeness and re-grant abuse",
    "Check every message path consults the consent check, that re-grant cannot be forged by staff or by another account holder, and that the flag "
    "shows no clinical detail. Verifies CTL-44 and CTL-15. Done when: findings fixed with tests.", acs=[2, 5], deps=[be])
s.t("DOC", BE, 1, "Document withdrawal endpoints and stop words",
    "Withdraw endpoints, what stops and what continues, and the per-language stop-word setting in `docs/api/staff-api.md`. Done when: documented.",
    acs=[1, 3], deps=[be])
s.qa(6, "Automate: AC1 STOP and a Hindi stop word show the Confirm button; AC2 reminder due 61 s after withdrawal is skipped with "
    "`consent_withdrawn`; AC3 two appointments kept and flagged; AC4 exactly one confirmation; AC5 staff re-grant refused; AC6 Playwright "
    "`apps/patient/tests/e2e/consent.spec.ts` with axe on the phone project, plus the manual NVDA and TalkBack pass QA records for the release. Done when: all six criteria pass in CI.", deps=[be, ui])

# ---------------------------------------------------------------- E02-S04
s = Story("E02-S04", sec="data-principal requests that disclose or change personal data",
          doc="rights-request endpoints for staff and patients")
db = s.t("DB", DBA, 4, "Create rights requests and their event history",
    f"Revision 0022: {T('rights_requests', 'rights_request_events')} (type access, correction, erasure, grievance, nomination, consent withdrawal; "
    f"channel; received time; status including `awaiting_verification`; reference from {T('tenant_counters')}), RLS T1 with FORCE, index on "
    f"(tenant_id, status, received_at). Done when: the revision round-trips and the reference sequence is per tenant.",
    acs=[1, 7], deps=[ref("E02-S01", "db")], tag="db")
be = s.t("BE", BE, 8, "Log rights requests from chat, email and desk with a 90-day timer and reminders at 20, 60 and 80 days",
    f"`{CMP}/app/rights.py`: a chat request ('send me my data' keyword or menu button routed in `{CHN}/app/inbound.py`), "
    f"{EP('POST /api/v1/rights-requests', 'POST /api/patient/v1/rights-requests')} create a request with type, channel and received time, start the "
    f"90-day clock and send the reference number (AC1). Until OTP verification (P8-S03) passes the request stays `awaiting_verification` and nothing "
    f"is shared or changed (AC2). {T('scheduled_jobs')} timers remind the DPO at 20 days (internal target 30 days, Proposed) and alert the DPO and "
    f"chain admin at 60 and 80 days (AC3). {EP('GET /api/v1/rights-requests', 'GET /api/v1/rights-requests/{request_id}')} list only the tenant's "
    f"requests and another tenant's id returns 404 (AC7). Done when: AC1-AC3 and AC7 pass in `apps/backend/tests/integration/compliance/test_rights_intake.py` "
    f"with a controllable clock.", acs=[1, 2, 3, 7], deps=[db, "P8-S03-T02", "P4-S08-T02"], tag="be")
be2 = s.t("BE", BE, 6, "Fulfil access exports, staff-decided corrections and reasoned rejections",
    f"{EP('POST /api/v1/rights-requests/{request_id}/verify-identity', 'POST /api/v1/rights-requests/{request_id}/decide')}: an approved verified "
    f"access request queues an export job (`exports` queue) of profile, appointments, messages and consents held by this tenant, ready within 24 hours "
    f"in S3 under the tenant prefix and delivered by a one-time link that needs OTP (link + OTP, patient API 7.4) (AC4). Corrections to name or date "
    f"of birth are approved or rejected by staff with a reason; no AI path can call the identity-update service (AC5). A rejection sends the reason "
    f"and the grievance route (DPO contact, then the Data Protection Board) to the patient, and closure is audited (AC6). Done when: AC4-AC6 pass in "
    f"`apps/backend/tests/integration/compliance/test_rights_decisions.py`.", acs=[4, 5, 6], deps=[be], tag="be2")
fe = s.t("FE", FEE, 3, "Add rights-request client for the staff console and patient app",
    "Clients and schemas in `apps/web` and `apps/patient`; server-time-based timer display; re-authentication before decisions. Done when: Vitest "
    "covers timer formatting from server time and the decide mutation.", acs=[1, 3], deps=[be2], tag="fe")
ui = s.t("FE", UI, 8, "Build the DPO rights desk and the patient request-status page",
    "`apps/web/app/(staff)/compliance/rights/page.tsx`: list with 90-day timers, verification state, decision dialog with reasons; "
    "`apps/patient/app/[lang]/rights/page.tsx`: request form and status with reference and deadline. Done when: screens render each state and pass axe.",
    acs=[1, 2, 5, 6], deps=[fe], tag="ui")
s.t("SEC", SECE, 4, "Review rights requests for identity verification, export delivery and isolation",
    "Check that no data leaves before OTP, that export links are one-time, tenant-bound and expire, that exports contain only the tenant's data for "
    "that person, and that no AI tool can edit identity fields. Verifies CTL-13, CTL-15, CTL-48 and CTL-56. Done when: findings fixed with tests.",
    acs=[2, 4, 5, 7], deps=[be2])
s.t("DOC", BE, 2, "Document rights-request endpoints, states and timers",
    "Staff and patient endpoints, statuses, the 90-day ceiling (DPDP Rules r.14(3)) and the 20/60/80-day reminders in `docs/api/staff-api.md`. "
    "Done when: documented.", acs=[1, 3], deps=[be2])
s.qa(8, "Automate: AC1 chat, email and desk intake with reference number; AC2 unverified request shares nothing; AC3 reminders at 20, 60 and 80 "
    "days on a fake clock; AC4 export ready within 24 h and link needs OTP; AC5 correction decided by staff only; AC6 rejection message and audit; "
    "AC7 cross-tenant listing and 404. Backend in `apps/backend/tests/integration/compliance/`, Playwright `apps/web/tests/e2e/rights-desk.spec.ts`. "
    "Done when: all seven criteria pass in CI.", deps=[be2, ui])

# ---------------------------------------------------------------- E02-S05
s = Story("E02-S05", sec="deletion of personal and health data by retention rules",
          doc="retention dry-run and legal-hold endpoints, and a runbook for failed runs")
db = s.t("DB", DBA, 6, "Create legal holds, retention runs and batched deletion functions per category",
    f"Revision 0022: {T('legal_holds', 'retention_runs')} (per-category counts, skipped holds, resume cursor) per data LLD 5.2; security-definer "
    f"deletion and anonymisation functions per retention class that work in batches of 5,000, skip held records and refuse anything younger than "
    f"365 days for audit and security logs (AC4); executed as `clinic_maintenance`. Done when: functions are covered by tests on a seeded tenant "
    f"and the revision round-trips.", acs=[2, 3, 4], deps=[ref("E02-S01", "db")], tag="db")
be = s.t("BE", BE, 8, "Run retention nightly per tenant after a dry run, skipping legal holds and resuming safely",
    f"`{CMP}/app/retention.py` and job `retention.apply` in `{CMP}/jobs.py`: {EP('POST /api/v1/retention-policies/dry-run')} returns counts per "
    f"category and the oldest record date with no deletion, and a rule runs only after the DPO enables it (AC1). The nightly run at 02:00 IST "
    f"(Proposed; backend LLD 8.5 says 01:00 local, the criterion wins) deletes or anonymises expired records in batches of 5,000 and stores a run "
    f"report per category (AC2); held records are skipped and listed with the hold id (AC3); the log floor holds whatever the setting (AC4); a failed "
    f"run resumes from its cursor without double deletion or skips (AC5); each run uses one tenant context (AC6). Legal holds through "
    f"{EP('POST /api/v1/legal-holds', 'DELETE /api/v1/legal-holds/{hold_id}')}. Done when: AC1-AC6 pass in "
    f"`apps/backend/tests/integration/compliance/test_retention.py`, AC6 also in the P2-S10 suite.",
    acs=[1, 2, 3, 4, 5, 6], deps=[db, "P4-S03-T02", "P2-S09-T01"], tag="be")
ops = s.t("OPS", OPSE, 3, "Alarm on failed or stuck retention runs",
    "CloudWatch metric from `platform.job_runs` error class for `retention.apply` (through the ADOT collector), an alarm that pages the on-call route "
    "(P5-S04) on failure or a run older than twice its budget, defined in `infrastructure/terraform/modules/observability/`. Done when: AC5's forced "
    "failure raises the alarm in staging.", acs=[5], deps=[be, "P5-S04-T03"], tag="ops")
s.t("SEC", SECE, 3, "Review retention deletion for scope, holds and the log floor",
    "Check that functions cannot be called by runtime roles, that a hold cannot be bypassed by a direct rule, and that tenant context is enforced "
    "inside definer functions. Verifies CTL-43, CTL-16 and CTL-58. Done when: findings fixed with tests.", acs=[3, 4, 6], deps=[be])
s.t("DOC", OPSE, 2, "Add retention runs and legal holds to the runbook and API docs",
    "`docs/operations/runbook.md`: reading a run report, resuming a failed run, placing a legal hold; `docs/api/staff-api.md`: dry-run and hold "
    "endpoints. Done when: both documented.", acs=[1, 5], deps=[ops])
s.qa(6, "Automate: AC1 dry run deletes nothing; AC2 batches of 5,000 and the report; AC3 held records skipped and listed; AC4 365-day floor; AC5 "
    "kill after three batches and rerun with exact counts plus the alarm; AC6 tenant A run leaves tenant B untouched. Done when: all six criteria "
    "pass in CI.", deps=[be, ops])

# ---------------------------------------------------------------- E02-S06
s = Story("E02-S06", sec="erasure of personal and health data in the database and S3",
          doc="restore runbook must re-apply the erasure log")
db = s.t("DB", DBA, 6, "Create erasure jobs and steps and the pseudonymising cascade for tenant tables",
    f"Revision 0022: {T('erasure_jobs', 'erasure_steps')} per data LLD 3.15 (job keeps only the hashed person id); the database step as a "
    f"security-definer function that deletes or pseudonymises personal fields table by table in the data LLD 5.3 order, leaving statistics rows "
    f"without identifiers (AC1) and skipping held or legally retained rows (AC3). Done when: function tests on a seeded patient show no identifier "
    f"left outside held rows.", acs=[1, 3], deps=[ref("E02-S05", "db")], tag="db")
be = s.t("BE", BE, 8, "Orchestrate approved erasures across stores with audit that keeps only hashes",
    f"`{CMP}/app/erasure.py` and job `erasure.progress`: DPO approval ({EP('POST /api/v1/rights-requests/{request_id}/decide')}) emits "
    f"{EV('erasure.approved')}, creates one {T('erasure_steps')} row per store and runs them idempotently on the `erasure` queue; the database step "
    f"runs last (data LLD 5.3). Held records and legal duties are kept and listed for the certificate (AC3). The audit event keeps only the hashed "
    f"patient id and request id (AC6). Another tenant's patient id returns 404 (AC7). Done when: AC1, AC3, AC6 and AC7 pass in "
    f"`apps/backend/tests/integration/compliance/test_erasure_db.py`.", acs=[1, 3, 6, 7], deps=[db, ref("E02-S04", "be2")], tag="be")
s3 = s.t("BE", BE, 4, "Delete every S3 object version for the patient in Mumbai and the Hyderabad replica",
    f"S3 step in `{CMP}/infra/s3_erasure.py`: list and delete every object version under the patient's tenant prefix in the primary bucket and in "
    f"the `ap-south-2` replica bucket explicitly (do not rely on replication to carry version deletes; confirm against the S3 replication "
    f"documentation), then verify both listings return 0 objects and record the result on the step (AC2). Done when: AC2 passes against LocalStack "
    f"or a staging bucket pair.", acs=[2], deps=[be, "P1-S09-T03"], tag="s3")
cert = s.t("BE", BE, 4, "Issue the erasure certificate and make every restore re-apply the erasure log",
    f"`{CMP}/app/certificates.py`: once every step, including E02-S07's, is verified, render a certificate listing each store, time and result, with "
    f"its SHA-256 hash, within 30 days of approval (AC5, NFR-PRIV-5), stating that backups age out within 35 days. The hashed id stays in "
    f"{T('erasure_jobs')} as the erasure log, and the restore procedure of P1-S09 runs `erasure.replay` before a restored database is used (AC4). "
    f"Done when: AC4 and AC5 pass in `apps/backend/tests/integration/compliance/test_erasure_certificate.py`, AC4 by restoring a dump taken before "
    f"the erasure.", acs=[4, 5], deps=[s3, ref("E02-S07", "be"), "P1-S09-T05"], tag="cert")
s.t("SEC", SECE, 4, "Review the erasure cascade for completeness, isolation and evidence",
    "Check every table with personal data is in the cascade (compare with the data LLD PII classes), that functions refuse cross-tenant ids, that "
    "the certificate hash covers its content and that audit rows hold no erased value. Verifies CTL-43, CTL-38 and CTL-57. Done when: findings fixed "
    "with tests.", acs=[1, 2, 6, 7], deps=[cert])
s.t("DOC", OPSE, 2, "Add the erasure replay step to the restore runbook",
    "In `docs/operations/runbook.md` (restore section of P1-S09): run `erasure.replay` before a restored database serves traffic, and how to check "
    "it. Done when: documented and rehearsed once in staging.", acs=[4], deps=[cert])
s.qa(8, "Automate: AC1 personal fields gone or pseudonymised and statistics rows kept; AC2 zero object versions in both buckets; AC3 held records "
    "listed on the certificate; AC4 restore of an older dump followed by replay leaves the patient erased; AC5 certificate fields, hash and 30-day "
    "deadline; AC6 audit has only hashes; AC7 cross-tenant 404. Done when: all seven criteria pass in CI.", deps=[cert])
