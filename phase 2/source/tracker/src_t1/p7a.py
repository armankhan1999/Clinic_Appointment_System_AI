"""P7 Security assurance and certification readiness: stories S01-S06."""

from common import COMPLIANCE, OPS_AGENT, SEC_AGENT, qa, story, t

story(
    "P7-S01",
    t("SEC", "Choose and configure the SAST, SCA, secret, container and IaC scanners",
      "Shortlist and configuration (tools Proposed; each new tool needs approval): SAST for Python and TypeScript, dependency scanning of "
      "`apps/backend/uv.lock` and each `package-lock.json` (building on Phase 1's `pip_audit` and `npm audit`), secret scanning of the diff "
      "and history, container image scanning and IaC scanning, each producing SARIF; severity mapping so only new critical or high "
      "findings fail. Done when: the choice and rule sets are recorded in `docs/security/scanners.md` (P7-S01-AC1, AC2).",
      4, acs=[1, 2]),
    t("OPS", "Run every scanner on pull requests, keep SARIF as artifacts and fail on new critical or high findings",
      "`.github/workflows/security-scan.yml` (actions pinned by SHA) on every pull request: all five scan types with the tools in "
      "`docs/security/scanners.md`, SARIF files kept as workflow artifacts and read by a stdlib-only gate script (no upload to code "
      "scanning: GitHub Code Security is not bought, D-67), and a failing check that shows the finding ID, file and fixed version when "
      "known. Done when: P7-S01-AC1 and AC2 hold.",
      8, acs=[1, 2], deps=["T01", "P1-S06-T02"]),
    t("OPS", "Fail the build on a committed secret and alert its owner",
      "Secret-scan findings fail the build and notify the committing owner and the security channel; the job links to the rotation "
      "runbook. Done when: a committed test gateway key fails the build and alerts (P7-S01-AC3).",
      3, acs=[3], deps=["T02"]),
    t("SEC", "Require a reason, an expiry and a security reviewer for every suppression",
      "`security/suppressions.toml` (TOML read with the standard library, as the register in D-56) as the only place to suppress "
      "findings: reason, expiry at most 90 days and approver; CODEOWNERS makes "
      "a security reviewer's approval mandatory; CI fails on an expired or incomplete entry. Done when: P7-S01-AC4 holds.",
      3, acs=[4], deps=["T02"]),
    t("DOC", "Write the leaked-secret runbook",
      "`docs/security/runbooks/secret-leak.md`: rotate the secret even after the commit is removed, revoke sessions or tokens that used "
      "it, check access logs, record the incident. Done when: linked from the scan failure message (P7-S01-AC3).",
      2, acs=[3], deps=["T03"], agent=SEC_AGENT),
    qa("Automate the CI scanning acceptance tests",
       "A test branch with seeded fixtures (a vulnerable dependency pin, an insecure code pattern, a dummy secret in the right format, a "
       "vulnerable base image and an open security group): every scanner runs and uploads SARIF (AC1); each seeded critical or high "
       "finding fails the PR with ID, file and fixed version (AC2); the dummy secret fails and alerts (AC3); a suppression without reason "
       "or with an expiry beyond 90 days fails CI (AC4). Done when: all pass.",
       6, deps=["T04", "T05"]),
)

story(
    "P7-S02",
    t("OPS", "Generate an SBOM for every image and store it with the digest and release",
      "In `deploy.yml`: generate a CycloneDX or SPDX SBOM for each image (tool Proposed, needs approval), store it in S3 with the image "
      "digest and release tag and attach it to the GitHub release. Done when: P7-S02-AC1 holds.",
      4, acs=[1], deps=["P7-S01-T02"]),
    t("OPS", "Sign image digests and verify the signature in the deploy step",
      "Sign each pushed digest (cosign with a KMS key or keyless with GitHub OIDC; choice Proposed) and verify it in the deploy job "
      "before any task definition is registered; refuse an unsigned or differently signed digest. Whether ECS can enforce this natively "
      "is Not verified; enforcement sits in the deploy job. Done when: P7-S02-AC2 holds.",
      6, acs=[2], deps=["T01"]),
    t("OPS", "Scan stored SBOMs nightly and open findings for running images",
      "Nightly job matching new CVEs against the SBOMs of images running in each environment and opening a finding in the vulnerability "
      "register (P7-S08) naming the affected services. Done when: P7-S02-AC3 holds.",
      4, acs=[3], deps=["T01", "P7-S08-T01"]),
    t("OPS", "Make ECR tags immutable and allow pushes only from the pipeline role",
      "ECR repositories with tag immutability and a repository policy allowing push only to the deploy pipeline role. Done when: a push "
      "from another role or a re-pushed tag is refused (P7-S02-AC4).",
      2, acs=[4], deps=["P1-S06-T01"]),
    t("SEC", "Review SBOM, signing and registry controls",
      "Verifies CTL-62 (SBOM, signed images and deploy by digest) and CTL-63 (dependency and action pinning). Done when: findings closed "
      "(P7-S02-AC2, AC4).",
      2, acs=[2, 4], deps=["T02", "T04"]),
    qa("Automate the supply-chain acceptance tests",
       "Pipeline tests: each build stores an SBOM with digest and release (AC1); deploying an unsigned digest and one signed by another key "
       "both fail (AC2); a fixture CVE matching a running image's SBOM opens a register finding naming the services (AC3); a push from a "
       "non-pipeline role and a re-pushed tag are refused (AC4). Done when: all pass.",
       4, deps=["T03", "T05"]),
)

story(
    "P7-S03",
    t("SEC", "Run an authenticated DAST scan of staging with two scan tenants",
      "Authenticated dynamic scanning (tool Proposed, for example OWASP ZAP; needs approval) driven by the staff, patient and ops OpenAPI "
      "3.1 documents and the web apps, using test accounts in two dedicated scan tenants so every endpoint is exercised with a valid "
      "session and with the other tenant's session; a guard refuses any production base URL. Done when: P7-S03-AC1 and AC3 hold.",
      8, acs=[1, 3], deps=["P1-S06-T02", "P2-S01-T02"]),
    t("SEC", "Schedule weekly and pre-release scans and block releases on high findings",
      "`.github/workflows/dast.yml` weekly and before each release; a high finding blocks the release checklist until fixed or formally "
      "accepted in the vulnerability register. Done when: P7-S03-AC2 holds.",
      4, acs=[2], deps=["T01"]),
    qa("Automate the DAST acceptance tests",
       "Checks on the DAST job: the coverage report lists every OpenAPI endpoint with both tenants' sessions (AC1); a seeded high finding "
       "in a fixture blocks the release checklist until accepted (AC2); the job refuses a production URL and scan data appears only in the "
       "scan tenants (AC3). Done when: all pass.",
       4, deps=["T02"]),
)

story(
    "P7-S04",
    t("SEC", "Keep a STRIDE threat model per bounded context and update it at design review",
      "`docs/security/threat-model/<context>.md` per bounded context seeded from the security architecture (TH and CTL ids, OWASP Top "
      "10:2025, API Top 10 2023, LLM Top 10 2025, ASVS 5.0 mappings); the epic design-review checklist requires updating the affected "
      "contexts and linking them from the epic. Done when: P7-S04-AC1 holds for the first epic review.",
      4, acs=[1]),
    t("SEC", "Lint the threat register for owner, control and evidence",
      "`security/threats.yaml` as the machine-readable register with a CI lint failing when a threat lacks an owner, a mapped control or a "
      "test or evidence reference. Done when: P7-S04-AC2 holds.",
      4, acs=[2], deps=["T01"]),
    t("SEC", "Block a release when a threat has no control unless the security lead accepts it with an expiry",
      "A release-checklist step reads the register and fails when a threat has no control and no unexpired risk acceptance signed by the "
      "security lead. Done when: P7-S04-AC3 holds.",
      3, acs=[3], deps=["T02"]),
    t("DOC", "Write the threat-model upkeep guide",
      "`docs/security/threat-model/README.md`: how and when to update, the mapping lists, and how acceptances expire. Done when: reviewed "
      "(P7-S04-AC1, AC2).",
      2, acs=[1, 2], deps=["T02"], agent=SEC_AGENT),
    qa("Automate the threat-model acceptance tests",
       "Tests for the lint and the release step: a design-review fixture without the threat-model link fails the checklist (AC1); a threat "
       "without owner, control or evidence fails the lint (AC2); a threat without control blocks the release, and an unexpired signed "
       "acceptance unblocks it (AC3). Done when: all pass.",
       2, deps=["T03", "T04"]),
)

story(
    "P7-S05",
    t("SEC", "Define the VAPT scope and select a CERT-In-empanelled auditor",
      "Scope covering `apps/web`, `apps/patient`, `apps/ops`, the staff, patient and webhook APIs and the AWS accounts; selection "
      "criteria including CERT-In empanelment and whether a Safe-to-Host certificate is among the deliverables (Proposed; confirm the "
      "auditor offers it). Done when: the signed scope and deliverables are stored (P7-S05-AC1, AC3).",
      4, acs=[1, 3], agent=COMPLIANCE),
    t("SEC", "Prepare staging for the auditor, built identically to production",
      "Parity check of staging against production (same Terraform modules and image digests), auditor test accounts in scan tenants, "
      "and access windows. Done when: the auditor tests staging and the report lists findings with CVSS scores (P7-S05-AC1).",
      4, acs=[1], deps=["T01", "P7-S03-T01"]),
    t("SEC", "Fix and retest every critical and high finding before go-live",
      "Each finding enters the vulnerability register (P7-S08) with its due date; critical and high findings are fixed and retested, and "
      "the retest letter shows none open. Done when: P7-S05-AC2 holds.",
      4, acs=[2], deps=["T02", "P7-S08-T01"]),
    t("DOC", "Write the VAPT evidence-sharing rule",
      "`docs/security/vapt-evidence-sharing.md`: hospitals get a summary letter under NDA, never the full report with exploit details; "
      "who may share and how sharing is recorded. Done when: approved by the security lead (P7-S05-AC4).",
      2, acs=[4], agent=COMPLIANCE),
    t("SEC", "Schedule the annual VAPT cycle",
      "A dated register entry and reminder that schedules the next VAPT 12 months after the last one (NFR-SEC-5). Done when: P7-S05-AC5 "
      "holds.",
      1, acs=[5], deps=["T03"]),
    qa("Automate the VAPT readiness checks",
       "Release-checklist checks: the report exists with CVSS-scored findings for the agreed scope (AC1); go-live is blocked while the "
       "register shows an open critical or high VAPT finding or no retest letter (AC2); the deliverables list records the Safe-to-Host "
       "certificate or the auditor's refusal (AC3); the evidence-sharing log shows only summary letters under NDA (AC4); the annual "
       "reminder exists within 12 months (AC5). Done when: all pass.",
       4, deps=["T04", "T05"]),
)

story(
    "P7-S06",
    t("SEC", "Prepare the ABDM WASA evidence pack and sandbox environment",
      "Evidence pack for the CERT-In-empanelled WASA firm: ABDM-integrated components (ABHA verification, Scan & Share endpoint, gateway "
      "callbacks), architecture and data-flow diagrams, a sandbox-connected environment and test accounts, deliverable within 2 working "
      "days of the start. The WASA checklist contents are Not verified. Done when: P7-S06-AC1 holds.",
      6, acs=[1], deps=["E08-S01-T03", "E08-S02-T01", "E08-S04-T02"], agent=COMPLIANCE),
    t("SEC", "Verify that ABDM callbacks reject unsigned or wrongly signed requests",
      "Test the ABDM callback authentication built in E08 against unsigned and wrongly signed requests (verification method per the ABDM "
      "V3 documentation): each gets 401. Done when: P7-S06-AC3 holds.",
      3, acs=[3], deps=["E08-S01-T03", "E08-S04-T02"]),
    t("SEC", "Track WASA findings to a passing retest and store the certificate",
      "Findings enter the vulnerability register, fixes are retested, and the WASA certificate is stored with the ABDM go-live evidence. "
      "Done when: P7-S06-AC2 holds.",
      2, acs=[2], deps=["T01", "P7-S08-T01"]),
    t("DOC", "Document the WASA scope and what it covers per facility",
      "Record the audit scope and the open question whether one WASA covers every tenant's facilities (Not verified), with the NHA "
      "contact outcome. Done when: reviewed by the compliance analyst (P7-S06-AC1, AC2).",
      2, acs=[1, 2], deps=["T03"], agent=COMPLIANCE),
    qa("Automate the WASA support checks",
       "Checks: the evidence-pack index lists each component, diagram and test account with delivery date (AC1); the register shows WASA "
       "findings retested and the certificate stored (AC2); `apps/backend/tests/integration/test_abdm_callback_auth.py` sends unsigned "
       "and wrongly signed requests to every ABDM callback and expects 401 (AC3). Done when: all pass.",
       4, deps=["T02", "T04"]),
)
