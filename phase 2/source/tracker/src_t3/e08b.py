"""E08 ABHA, Scan & Share and ABDM certification, stories S06-S11."""

from common import A11Y, AUDIT, BEE, CMP, FEE, INTE, OPSE, PG, SECE, UI, XT, T, story

S06 = story(
    "E08-S06",
    T(
        "INT",
        "Open the ABDM breaker at 50% failures over 60 s and map every ABDM error to a stable code",
        "Configure the per-environment ABDM breaker in `shared.http` (`CallPolicy` for session, OTP, enrolment and "
        "on-share calls; opens at 50% failures over 60 s with at least 10 calls) and add "
        "`apps/backend/src/clinic/patients/infra/abdm/errors.py` mapping ABDM outcomes to `ABDM_UNAVAILABLE`, "
        "`OTP_INVALID`, `OTP_EXPIRED`, `OTP_LOCKED` and `ABHA_MOBILE_LIMIT` with English and Hindi messages; unknown "
        "codes become 503 `ABDM_UNAVAILABLE` and the raw code goes to logs only (LLD 10.7 table). "
        "Done when: E08-S06-AC1 and AC3 pass `apps/backend/tests/unit/test_abdm_errors.py` and a breaker test.",
        4,
        [1, 3],
        ["E08-S02-T01", "P4-S05-T02"],
    ),
    T(
        "BE",
        "Hide ABHA options while the breaker is open and register without ABHA",
        "Expose the breaker state through `patients.contracts.Abha.available()` and "
        "`GET /api/v1/abdm/status` (staff, read class R); while open, the `family_identity` subgraph does not offer "
        "`abha_verify` and shows the `temporarily unavailable` note, the patient app hides ABHA actions, and "
        "registration completes with name and date of birth and `abha_status` `pending` for later linking. "
        "Done when: E08-S06-AC1 and AC2 pass `apps/backend/tests/integration/test_abdm_outage.py`.",
        6,
        [1, 2],
        ["T01", "E08-S02-T02"],
    ),
    T(
        "OPS",
        "Pin ABDM endpoints per environment and refuse mixed sandbox and production settings",
        "Set staging to the sandbox (`https://dev.abdm.gov.in`, `X-CM-ID: sbx`) and production to "
        "`https://apis.abdm.gov.in` through environment configuration in Terraform; production ABDM secrets live only "
        "in the production account's Secrets Manager; the process refuses to start when URLs, `X-CM-ID` and the "
        "deployment environment disagree; add a CloudWatch alarm on the breaker opening. "
        "Done when: E08-S06-AC4 holds: a staging deploy reaches only the sandbox and a production config with sandbox "
        "values fails its start-up check.",
        4,
        [1, 4],
        ["P1-S07-T01"],
        OPSE,
    ),
    T(
        "FE",
        "Show the ABDM-unavailable banner at the counter",
        "Add `apps/web/features/registration/abdm-banner.tsx` driven by `GET /api/v1/abdm/status` with 30-second "
        "refresh: a banner with text and icon saying ABHA is temporarily unavailable and manual registration stays "
        f"available; {A11Y}. "
        "Done when: E08-S06-AC1 shows the banner on `/registration`.",
        3,
        [1],
        ["T02"],
        UI,
    ),
    T(
        "SEC",
        "Review ABDM failure handling and environment separation",
        "Review that failures never block registration, raw ABDM codes never reach clients, and sandbox and production "
        "credentials cannot cross. Verifies CTL-25, CTL-27 and CTL-34. "
        "Done when: E08-S06-AC3 and AC4 are confirmed with no open high finding.",
        2,
        [3, 4],
        ["T01", "T03"],
    ),
    T(
        "DOC",
        "Document ABDM environments and the outage runbook",
        "Add the per-environment values of `ABDM_ENV`, `ABDM_GATEWAY_BASE_URL` and `ABDM_CM_ID` to "
        "`apps/backend/.env.example` and an ABDM outage procedure (banner, "
        "pending ABHA links, recovery) to `docs/operations/runbook.md`. "
        "Done when: the documents cover E08-S06-AC1, AC2 and AC4.",
        2,
        [1, 2, 4],
        ["T03"],
        INTE,
    ),
    T(
        "QA",
        "Automate ABDM outage criteria",
        f"Integration tests ({PG}) with the ABDM double failing half the calls for 60 s: breaker opens, chat hides ABHA "
        "with the note and the banner shows (AC1); registration completes with `abha_status` `pending` (AC2); each "
        "mapped code and an unknown code produce the stable problem code and bilingual message, raw code only in logs "
        "(AC3); start-up check tests for mismatched environment settings (AC4). "
        "Done when: E08-S06-AC1 to AC4 pass.",
        6,
        [1, 2, 3, 4],
        ["T02", "T03", "T04"],
    ),
)

S07 = story(
    "E08-S07",
    T(
        "INT",
        "Run the internal M1 dry run in the sandbox and capture the evidence pack",
        "Run every ABDM M1 functional test case, including CRT_ABHA_102, in the sandbox, and add "
        "`apps/backend/scripts/abdm_evidence.py` that exports request ids, timestamps and outcomes from "
        "`abdm_transactions` (no personal data) beside Playwright screenshots into the evidence pack in the compliance "
        "evidence store (P7-S07-T02). The current M1 case list and the empanelled agency list are Not verified: obtain "
        "them from NHA first. "
        "Done when: E08-S07-AC1 holds: every case passes with screenshot, request id and timestamp in the pack.",
        8,
        [1],
        ["E08-S02-T08", "E08-S03-T07", "E08-S04-T08", "P7-S07-T02"],
    ),
    T(
        "DOC",
        "Plan ABDM certification so the 2-4 month path fits before R2 go-live",
        "Write the certification plan in `docs/compliance/abdm-certification-plan.md`: steps (functional test by an "
        "empanelled agency, NHA review and demo, WASA, sandbox exit form, Health Tech Committee demo, production "
        "credentials), owners, dates working back from R2 go-live, agency booking lead time, and risks (vendor-reported "
        "8-16 weeks; one-facility-one-HRP Not verified). File the dated plan in the evidence pack. "
        "Done when: E08-S07-AC4 holds: functional testing is scheduled at the start of R2 and the dated plan is in "
        "the evidence pack.",
        4,
        [4],
        [],
        CMP,
    ),
    T(
        "DOC",
        "Set up the defect-and-retest procedure and the evidence register for the agency report",
        "Write `docs/compliance/abdm-functional-test-procedure.md`: an agency-reported failure becomes a tracker defect "
        "linked to the case, is fixed, retested internally with new evidence, and the agency retest is booked, each "
        "recorded in the evidence pack; the agency report is stored in the compliance evidence store with expiry date "
        "and owner in the evidence register. "
        "Done when: E08-S07-AC2 and AC3 are covered and the register has a row ready for the report.",
        2,
        [2, 3],
        ["T02"],
        CMP,
    ),
    T(
        "SEC",
        "Review the functional-test evidence pack before it goes to the agency",
        "Check the pack against the M1 case list: every case present, sandbox and synthetic data only, no OTP, Aadhaar "
        "number, token or real ABHA in screenshots or exports, request ids traceable to `abdm_transactions`, and the "
        "agency report filed with expiry and owner. Verifies CTL-34 and CTL-45. "
        "Done when: E08-S07-AC1 and AC3 are confirmed in a written review.",
        2,
        [1, 3],
        ["T01", "T03"],
        CMP,
    ),
    T(
        "QA",
        "Automate the M1 regression run and check the evidence-pack records",
        "Add `apps/backend/tests/live/test_abdm_m1.py` that replays the M1 cases in the sandbox and an evidence lint "
        "that fails when a case lacks a screenshot, request id or timestamp (AC1). Record checks, not automated tests: "
        "each agency defect has its defect record, internal retest result and booked agency retest in the evidence "
        "pack (AC2); the stored report has expiry and owner (AC3); the dated plan is filed and its functional-test date "
        "leaves the 2-4 month path before R2 go-live (AC4). "
        "Done when: E08-S07-AC1 passes and the AC2 to AC4 record checks are signed off.",
        6,
        [1, 2, 3, 4],
        ["T01", "T03"],
    ),
)

S08 = story(
    "E08-S08",
    T(
        "OPS",
        "Prove the P7-S06 WASA environment holds synthetic data only",
        "P7-S06-T01 (part t1) is the single owner of the WASA environment, evidence pack and test accounts. This task "
        "only seeds that environment from synthetic factories and runs a personal-data pattern scan (names, phones, "
        "ABHA and Aadhaar patterns) over its database and S3 prefixes, attaching the result to the evidence pack. "
        "Done when: E08-S08-AC1 synthetic-data condition holds: the scan finds no real personal data.",
        3,
        [1],
        ["P7-S06-T01"],
        OPSE,
    ),
    T(
        "SEC",
        "Confirm the WASA scope covers every ABDM-facing surface and the firm's retest closes critical and high findings",
        "Review, not a second build: check that the scope P7-S06-T04 records covers the patient web app, gateway, ABDM "
        "callbacks and staff screens that show ABHA, with environments and test accounts documented; and that the "
        "findings P7-S06-T03 tracks show every critical and high finding fixed, with the firm's retest report filed in "
        "the evidence pack before the certificate. Whether STQC reports are accepted is Not verified. Verifies CTL-70. "
        "Done when: E08-S08-AC1 and AC2 are confirmed in a written review.",
        3,
        [1, 2],
        ["T01", "P7-S06-T03", "P7-S06-T04", "E08-S07-T01"],
    ),
    T(
        "DOC",
        "Set the 12-month renewal reminder and the scope-change trigger for the Safe to Host certificate",
        "P7-S06-T03 stores the certificate with the ABDM go-live evidence. This task records its issue date in the "
        "evidence pack register and sets a renewal reminder for 12 months after that date and a trigger for any major "
        "change to the audited scope (linked to the release-checklist question of T04). "
        "Done when: E08-S08-AC3 holds in the evidence register.",
        2,
        [3],
        ["P7-S06-T03"],
        CMP,
    ),
    T(
        "OPS",
        "Ask about a WASA re-test on every major change to ABDM-facing code",
        "Add a pull-request template question and a required CI check that, for changes under the ABDM-facing paths "
        "(`apps/backend/src/clinic/patients/infra/abdm/`, ABDM routes in the gateway, `apps/patient/`, staff ABHA "
        "screens), requires a recorded answer (`wasa-retest: needed` or `not-needed` with a reason) before merge. "
        "Done when: E08-S08-AC4 blocks a test pull request without the answer.",
        3,
        [4],
        ["P7-S01-T02"],
        OPSE,
    ),
    T(
        "QA",
        "Check WASA records and test the release-gate question",
        "The WASA environment passes the personal-data scan (AC1); record checks, not automated tests: the firm's "
        "retest report in the evidence pack shows every critical and high finding fixed before the certificate (AC2), "
        "and the certificate date and 12-month renewal reminder are in the evidence pack (AC3); a CI test exercises "
        "the re-test question gate (AC4). "
        "Done when: E08-S08-AC1 and AC4 pass and the AC2 and AC3 record checks are signed off.",
        4,
        [1, 2, 3, 4],
        ["T02", "T03", "T04"],
    ),
)

S09 = story(
    "E08-S09",
    T(
        "DOC",
        "Prepare and file the sandbox exit form with its attachments",
        "Assemble the exit pack: the functional test report, the Safe to Host certificate (stored by P7-S06-T03), the "
        "GSTIN and a signed undertaking; file it and record the courier tracking id; keep the filed copy in the "
        "evidence pack. "
        "Done when: E08-S09-AC1 holds in the evidence pack.",
        4,
        [1],
        ["E08-S07-T03", "E08-S08-T03", "P7-S06-T03"],
        CMP,
    ),
    T(
        "DOC",
        "Script and rehearse the Health Tech Committee demo in the sandbox",
        "Write `docs/compliance/abdm-htc-demo-script.md` covering ABHA verify, ABHA create, Scan & Share and error "
        "handling (wrong OTP, ABDM down, six-ABHA limit) in the sandbox, and file the script and a dated rehearsal "
        "record with attendees in the evidence pack. "
        "Done when: E08-S09-AC2 holds: the script covers the four areas and a dated rehearsal is in the evidence pack.",
        4,
        [2],
        ["E08-S06-T02"],
        INTE,
    ),
    T(
        "OPS",
        "Load production ABDM credentials into the vault and make the first call a read-only health check",
        "Put the production client id and secret into the production Secrets Manager entry (never in the repository or "
        "tickets), delete the credential email from shared inboxes, and run a read-only gateway health check (session "
        "token and a read-only call) before enabling ABDM features for any production tenant. "
        "Done when: E08-S09-AC3 holds and the health-check result is in the release evidence.",
        3,
        [3],
        ["E08-S06-T03"],
        OPSE,
    ),
    T(
        "SEC",
        "Review handling of production ABDM credentials",
        "Review that the credentials exist only in the vault, access is limited to the api and worker roles, the email "
        "is gone from shared inboxes, and secret scanning shows no copies. Verifies CTL-34 and CTL-40. "
        "Done when: E08-S09-AC3 is confirmed with no open finding.",
        2,
        [3],
        ["T03"],
    ),
    T(
        "QA",
        "Check exit-pack, demo-script and first-call evidence",
        "Record checks, not automated tests: the evidence pack holds the filed exit form with both documents, the GSTIN, "
        "the signed undertaking and the courier tracking id (AC1), and the demo script with a dated rehearsal record "
        "(AC2). Automated: secret scanning of the repository finds no ABDM production secret and the deploy log shows "
        "the read-only health check as the first production ABDM call (AC3). "
        "Done when: E08-S09-AC3 passes and the AC1 and AC2 record checks are signed off.",
        3,
        [1, 2, 3],
        ["T01", "T02", "T03"],
    ),
)

S10 = story(
    "E08-S10",
    T(
        "DB",
        "Seed the non-billable ABHA count meters",
        "Platform data revision adding the data LLD 3.2 meter-catalogue rows `meter.abha_verified`, `meter.abha_created`, "
        "`meter.scan_share_token` and `meter.abha_failed` (kind `meter`, unit `count`, sum) with `billable = false`; "
        "`platform.features.billable` and `ck_features_billable` are part of data LLD 3.2 (built with E05-S07-T01 if "
        "not yet present). Reversible. "
        "Done when: E08-S10-AC2 meters exist as non-billable, covered by `test_migrations.py`.",
        2,
        [2],
        ["E05-S07-T01"],
    ),
    T(
        "BE",
        "Write ABHA events to the ledger as non-billable counts and keep them off invoices",
        "Record a usage event through `platform.contracts.Metering.record_usage` on each ABHA verification, creation, "
        "Scan & Share token and failure (idempotency key from the `abdm_transactions` id, branch set, no personal "
        "attributes); the E05 rating and invoice drafting skip meters with `billable = false`. "
        "Done when: E08-S10-AC2 passes `apps/backend/tests/integration/test_abha_counts.py`.",
        4,
        [2],
        ["T01", "E08-S02-T02", "E08-S04-T03"],
    ),
    T(
        "BE",
        "Serve monthly ABHA counts per branch and type without names or numbers",
        "Add metric key `abha_events` to `GET /api/v1/analytics/metrics/{metric_key}` (LLD 7.3) with month and branch "
        "filters, counting from the ledger per branch and type (verified, created, Scan & Share, failed); the response "
        "holds counts only. " + XT + " "
        "Done when: E08-S10-AC1 and AC3 pass `test_abha_counts.py`.",
        4,
        [1, 3],
        ["T02", "P2-S10-T02"],
    ),
    T(
        "FE",
        "Wire the ABHA counts query",
        "Add the `abha_events` metric query to `apps/web/features/analytics/api.ts`. "
        "Done when: Vitest covers the E08-S10-AC1 data shape.",
        2,
        [1],
        ["T03"],
        FEE,
    ),
    T(
        "FE",
        "Show monthly ABHA counts per branch",
        "Add `apps/web/features/analytics/abha-counts.tsx` on `/analytics`: a table per branch and type with column "
        f"headers and a month picker, counts only; {A11Y}. "
        "Done when: E08-S10-AC1 is visible to a Quality and NABH coordinator.",
        4,
        [1],
        ["T04"],
        UI,
    ),
    T(
        "SEC",
        "Review ABHA count reporting for isolation and minimisation",
        "Review that counts come only from the caller's tenant, carry no names or ABHA numbers, and are never billed. "
        "Verifies CTL-16 and CTL-19. "
        "Done when: E08-S10-AC1 and AC3 are confirmed with no open high finding.",
        2,
        [1, 3],
        ["T03"],
    ),
    T(
        "DOC",
        "Document the `abha_events` metric",
        "Add the metric key and its filters to `docs/api/staff-api.md` and the analytics catalogue entry. "
        "Done when: the documents cover E08-S10-AC1.",
        1,
        [1],
        ["T03"],
        BEE,
    ),
    T(
        "QA",
        "Automate ABHA count criteria",
        f"Integration tests ({PG}): monthly counts per branch and type without personal data (AC1); events written as "
        "non-billable and absent from a drafted invoice (AC2); cross-tenant case in the isolation suite (AC3). "
        "Playwright for the analytics panel. "
        "Done when: E08-S10-AC1 to AC3 pass.",
        4,
        [1, 2, 3],
        ["T03", "T05"],
    ),
)

S11 = story(
    "E08-S11",
    T(
        "AI",
        "Route every chat channel through the P6-S03 Aadhaar scrub and add the log backstop",
        "P6-S03-T01 and P6-S03-T05 (part t1) own the Presidio `IN_AADHAAR` recogniser with the Verhoeff check and the "
        "chat scrub of LLD 9.8 point 1; this task does not rebuild them. It wires every chat entry point that reaches "
        "SlotSense (WhatsApp messages and Flow data, Telegram, web chat) through that scrub before `messages`, logs, "
        "Langfuse traces (P6-S04-T03) or any prompt, and adds the structlog processor backstop for the same pattern. "
        "Done when: E08-S11-AC1 passes redaction tests on each chat channel's intake.",
        3,
        [1],
        ["E07-S03-T03", "P6-S03-T05", "P6-S04-T03"],
    ),
    T(
        "BE",
        "Mask Aadhaar numbers in staff free-text fields and tell the user why",
        "Apply `shared.aadhaar` masking to every staff free-text field on save (handoff and ticket notes, complaint "
        "notes, appointment notes, merge reasons) and return a `warnings` entry `aadhaar_removed` that the console "
        "shows next to the field. "
        "Done when: E08-S11-AC2 passes `apps/backend/tests/integration/test_aadhaar_staff_fields.py`.",
        4,
        [2],
        ["E07-S03-T03"],
    ),
    T(
        "BE",
        "Run the weekly `aadhaar.scan` across Postgres, S3 and CloudWatch and raise P1 incidents",
        "Register `aadhaar.scan` (weekly, per tenant and platform logs; LLD 8.5) in "
        "`apps/backend/src/clinic/compliance/jobs.py`: scan Postgres text and jsonb columns in batches with a read-only "
        "role, tenant-prefixed S3 text objects, and CloudWatch Logs Insights results for 12-digit candidates confirmed "
        "by Verhoeff in code; each hit opens a `security_incidents` row with severity P1 for the DPO with the location "
        "(table and column, object key, log group and time) and never the number; one incident per location per week. "
        "Done when: E08-S11-AC3 passes `apps/backend/tests/integration/test_aadhaar_scan.py` with seeded hits.",
        6,
        [3],
        ["E07-S03-T03", "P7-S09-T01"],
    ),
    T(
        "AI",
        "Gate the Aadhaar recogniser with a 200-number evaluation set in CI",
        "Add `apps/backend/tests/fixtures/redaction/aadhaar_eval.jsonl` with 200 synthetic Aadhaar-like and "
        "non-Aadhaar 12-digit numbers in context, and a CI evaluation that fails unless recall is 100% and false "
        "positives are under 2%, run beside the P6-S03-T03 redaction gate. "
        "Done when: E08-S11-AC4 runs in CI and fails on a weakened recogniser.",
        4,
        [4],
        ["T01", "P6-S03-T03"],
    ),
    T(
        "FE",
        "Show the Aadhaar-removed notice next to staff fields",
        "Show the `aadhaar_removed` warning beside the saved field in the shared form component of `packages/ui` with "
        "a polite live-region announcement. "
        "Done when: E08-S11-AC2 notice is visible and announced.",
        2,
        [2],
        ["T02"],
        UI,
    ),
    T(
        "SEC",
        "Review Aadhaar blocking end to end",
        "Review every text path (chat, Flow, patient web, staff fields, logs, traces, prompts, queues, dead letters), the "
        "scan coverage and incident content, against Aadhaar Act s.8A(4) and s.29. Verifies CTL-45, CTL-46 and CTL-58. "
        "Done when: E08-S11-AC1 to AC3 are confirmed with no open high finding.",
        4,
        [1, 2, 3],
        ["T01", "T02", "T03"],
    ),
    T(
        "DOC",
        "Write the runbook for an Aadhaar scan hit",
        "Add the P1 procedure for an `aadhaar.scan` hit to `docs/operations/runbook.md`: who is paged, how to remove "
        "the value at the location, and how to record it with the DPO. "
        "Done when: the runbook covers E08-S11-AC3.",
        1,
        [3],
        ["T03"],
        SECE,
    ),
    T(
        "QA",
        "Automate Aadhaar blocking criteria",
        f"Integration tests ({PG}): an Aadhaar number typed in chat appears as `[AADHAAR]` in `messages`, logs, the "
        "Langfuse double and the prompt capture (AC1); a staff notes field is masked with the notice (AC2); seeded hits "
        "in a column, an S3 object and a log group open P1 incidents with location only (AC3); the evaluation gate "
        "(AC4). "
        "Done when: E08-S11-AC1 to AC4 pass.",
        6,
        [1, 2, 3, 4],
        ["T03", "T04", "T05"],
    ),
)

TASKS = S06 + S07 + S08 + S09 + S10 + S11
