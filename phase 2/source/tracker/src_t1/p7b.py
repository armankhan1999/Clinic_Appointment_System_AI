"""P7 Security assurance and certification readiness: stories S07-S11."""

from common import BE_AGENT, COMPLIANCE, FE_AGENT, OPS_AGENT, SEC_AGENT, qa, story, t

story(
    "P7-S07",
    t("SEC", "Map SlotSense AI controls to ISO/IEC 27001 Annex A with owners and evidence sources",
      "`security/iso27001-register.toml`: every applicable Annex A control with owner, implementation description (linked to CTL ids) "
      "and evidence source; non-applicable controls with justification. Certification itself is decision 4 in the features document. "
      "Done when: P7-S07-AC1 holds.",
      8, acs=[1], agent=COMPLIANCE),
    t("OPS", "Collect evidence automatically into an indexed evidence store",
      "Jobs that copy restore-drill logs (P1-S09), scan reports (P7-S01, P7-S03), offboarding records (P3-S07) and quarterly "
      "access-review attestations with the approved user lists (E02-S12) into an evidence bucket in the log-archive account, indexed by "
      "control and date so a sample can be produced within 1 working day. Done when: P7-S07-AC2 and AC3 hold.",
      8, acs=[2, 3], deps=["P5-S07-T01", "P7-S01-T02", "E02-S12-T02"]),
    t("DOC", "Publish the control register internally",
      "Render the register to `docs/security/iso27001-controls.md` with owners and evidence links, reviewed by the security lead. Done "
      "when: published (P7-S07-AC1).",
      2, acs=[1], deps=["T01"], agent=COMPLIANCE),
    qa("Automate the ISO 27001 evidence checks",
       "Checks: every applicable control in the register has owner, implementation and evidence source (AC1); after a quarter closes the "
       "store holds each reviewer's attestation with its user list (AC2); a scripted sample request for three controls returns the "
       "evidence from the index in one run (AC3). Done when: all pass.",
       4, deps=["T02", "T03"]),
)

story(
    "P7-S08",
    t("SEC", "Run one vulnerability register with severity, owner and due dates",
      "Register as GitHub issues in a security project (or `security/vulnerabilities.yaml`; choice recorded) fed by CI scans, DAST, VAPT, "
      "WASA, bug reports and advisories; each finding gets severity, owner and due date (critical 7 days, high 30, medium 90, low 180; "
      "Proposed). Done when: P7-S08-AC1 holds.",
      4, acs=[1]),
    t("OPS", "Notify owners of overdue findings daily and report weekly",
      "Scheduled workflow that finds findings past due, notifies the owner and the engineering lead, and posts a weekly report. Done when: "
      "P7-S08-AC2 holds.",
      4, acs=[2], deps=["T01"]),
    t("SEC", "Require reason, approver and an expiry of at most 90 days for risk acceptances",
      "Risk-acceptance template and a check that rejects acceptances without reason, approver or with an expiry beyond 90 days. Done when: "
      "P7-S08-AC3 holds.",
      2, acs=[3], deps=["T01"]),
    qa("Automate the vulnerability register checks",
       "Tests with fixture findings: a new finding gets severity, owner and the right due date per severity (AC1); a finding past due "
       "notifies the owner and lead and appears in the weekly report (AC2); an acceptance missing a field or with a 120-day expiry is "
       "rejected (AC3). Done when: all pass.",
       3, deps=["T02", "T03"]),
)

story(
    "P7-S09",
    t("DOC", "Write the incident response plan with the CERT-In 6-hour report",
      "`docs/security/incident-response-plan.md`: roles, contacts, evidence handling, CERT-In 6-hour reporting with a draft template, "
      "notification of affected hospitals, and how it connects to the incident process (P5-S06) and the breach console (E02-S08). Done "
      "when: approved by the security lead and the compliance analyst (P7-S09-AC1).",
      6, acs=[1], deps=["P5-S06-T01"], agent=COMPLIANCE),
    t("OPS", "Copy logs and snapshots with hashes to a restricted forensics bucket before changes",
      "Script and IAM role that, on a forensics trigger, copy the relevant log ranges and EBS or database snapshots to a restricted Object "
      "Lock bucket with SHA-256 hashes recorded, before any remediation change. Done when: P7-S09-AC2 holds in a drill.",
      6, acs=[2], deps=["P5-S07-T01"]),
    t("SEC", "Run a tabletop exercise every 6 months and track every gap",
      "Scenario pack and facilitation guide; the exercise produces a draft CERT-In report and notifies the affected test hospital within 6 "
      "hours of the simulated notice time (using E02-S08 drafts), then a review whose gaps become tracked actions with owners. Done when: "
      "P7-S09-AC1 and AC3 hold for the first exercise.",
      4, acs=[1, 3], deps=["T01", "E02-S08-T05"]),
    qa("Automate the incident-response readiness checks",
       "Checks on the exercise record: draft report and hospital notice timestamps within 6 hours of the simulated notice (AC1); the "
       "forensics drill produced hashed copies before the first change event in CloudTrail (AC2); every review gap has a tracked action "
       "with an owner (AC3). Done when: all pass.",
       3, deps=["T02", "T03"]),
)

story(
    "P7-S10",
    t("BE", "Reject unknown fields, wrong types and out-of-range values on every `/v1` endpoint",
      "`apps/backend/src/clinic/shared/api/schemas.py`: strict Pydantic base models (`extra='forbid'`, constrained lengths, ranges and "
      "patterns) used by every request model; 422 `VALIDATION_ERROR` with `errors[]` naming each field and nothing written; a route-table "
      "test fails if a request model does not inherit the strict base. Done when: P7-S10-AC1 passes.",
      8, acs=[1], deps=["P7-S01-T02"]),
    t("BE", "Validate webhook payloads against each provider's schema and park mismatches",
      "Provider payload schemas in the gateway: a validly signed webhook whose payload does not match is stored in `webhook_inbox` as "
      "`rejected_schema`, acknowledged so the provider stops retrying, raises an alert, and changes no business table. Done when: "
      "P7-S10-AC2 passes.",
      4, acs=[2], deps=["P4-S04-T02"]),
    t("FE", "Render untrusted text as plain text and allow raw HTML only in one reviewed sanitiser",
      "A single reviewed `SafeHtml` sanitiser component in `packages/ui` (or `apps/web/components` until the package exists) and an "
      "ESLint rule (`react/no-danger` with a one-file allow-list) in `packages/config` that fails the build on any other "
      "`dangerouslySetInnerHTML`. Done when: patient, document and AI-drafted text containing `<img src=x onerror=alert(1)>` renders as "
      "text (P7-S10-AC3).",
      4, acs=[3], agent=FE_AGENT),
    t("BE", "Extend the bound-parameter SQL rule to every backend package and migration",
      "Apply the rule from P1-S08 to every package under `apps/backend/src/clinic/` and `apps/backend/migrations/`, with the "
      "identifier allow-list documented (names from constants, or configured names checked against a fixed pattern before use; never values). Done when: SQL built by concatenation or formatting anywhere fails the build "
      "(P7-S10-AC4).",
      2, acs=[4], deps=["P1-S08-T05"]),
    t("BE", "Validate uploads by declared type, detected type and size, and quarantine until scanned",
      "`apps/backend/src/clinic/shared/uploads.py`: per-feature allow-lists of types and sizes, content checks, refusal "
      "before storage when any check fails (413 for the size, 415 for the type, 422 when empty or incomplete); accepted files land under the tenant's quarantine prefix until the malware scan passes (scan "
      "service per ADR-211; the managed option is Not verified). Done when: P7-S10-AC5 passes.",
      6, acs=[5], deps=["T01"]),
    t("SEC", "Review validation and encoding at every boundary",
      "Verifies CTL-21 (input validation on every boundary), CTL-22 (output encoding and CSP) and CTL-23 (parameterised SQL). Done when: "
      "findings closed (P7-S10-AC1, AC2, AC3, AC4, AC5).",
      3, acs=[1, 2, 3, 4, 5], deps=["T02", "T03", "T05"]),
    t("DOC", "Document strict request validation and upload limits in the API guides",
      "State in `docs/api/staff-api.md`, `docs/api/patient-api.md` and `docs/api/webhooks.md` that unknown fields are rejected, the 422 "
      "`errors[]` shape, per-feature upload types and sizes, and the quarantine step. Done when: reviewed (P7-S10-AC1, AC5).",
      1, acs=[1, 5], deps=["T05"], agent=BE_AGENT),
    qa("Automate the validation and encoding acceptance tests",
       "`apps/backend/tests/integration/test_input_validation.py` (generated from OpenAPI: unknown field, wrong type and out-of-range value "
       "per endpoint give 422 naming the field and write nothing, AC1); a signed Meta payload with a wrong shape is stored as "
       "`rejected_schema`, acknowledged and alerted with no business change (AC2); Playwright renders the markup sample as text in each "
       "app and the lint fails a fixture using raw HTML (AC3); the SQL rule fails a fixture (AC4); oversize uploads give 413, "
       "wrong-declared and wrong-detected ones 415, and an accepted file sits in quarantine until scanned (AC5). Done when: all pass.",
       8, deps=["T04", "T06"]),
)

story(
    "P7-S11",
    t("DOC", "Write the personnel security policy for people who can reach production",
      "`docs/security/personnel-security-policy.md`: signed confidentiality agreement, background check under a written policy reviewed "
      "by counsel (state-specific limits Not verified), security and privacy training in the last 12 months, yearly training topics (DPDP "
      "duties, CERT-In reporting, phishing, patient data handling), and records kept at least 1 year. Done when: approved (P7-S11-AC1, "
      "AC4).",
      4, acs=[1, 4], agent=COMPLIANCE),
    t("OPS", "Refuse production, AWS or operator access requests that lack the three proofs",
      "Access-request form (GitHub issue form) and a workflow check that refuses any request for the operator pool, IAM Identity Center "
      "production permission sets, secrets access or production repositories unless the confidentiality agreement, background check and "
      "current training are recorded. Done when: P7-S11-AC1 holds.",
      6, acs=[1], deps=["T01", "P3-S08-T01"]),
    t("OPS", "Remove a leaver's or mover's access everywhere within 24 hours",
      "Leaver and mover automation: on an HR change record, disable the operator-pool user, remove IAM Identity Center assignments, "
      "GitHub organisation membership and secrets access within 24 hours (Proposed), with the removal evidence filed for the next access "
      "review. Done when: P7-S11-AC2 holds.",
      6, acs=[2], deps=["T02"]),
    t("SEC", "Run the quarterly access review and the yearly training cycle",
      "Quarterly review listing everyone with production, operator or AWS access with an approver's keep or remove decision and removals "
      "completed within 5 working days (Proposed); yearly training assignments with completion records kept at least 1 year. Done when: "
      "P7-S11-AC3 and AC4 hold.",
      3, acs=[3, 4], deps=["T03"]),
    qa("Automate the personnel security checks",
       "Checks with fixture people: an access request without one of the three proofs is refused (AC1); a leaver's operator, AWS, GitHub "
       "and secrets access are gone within 24 hours and evidenced (AC2); the review lists every access holder with a decision and removals "
       "closed in 5 working days (AC3); training records exist for everyone with access and are retained 1 year (AC4). Done when: all "
       "pass.",
       3, deps=["T04"]),
)
