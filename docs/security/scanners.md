# Security scanners

This file records which scanners run on every pull request, how each one is set up, which findings fail a build,
and how results reach the [vulnerability register](vulnerability-register.md). It covers task
[P7-S01-T01](../../phase%202/SlotSense-AI-Phase-2-Task-Tracker.html#P7-S01-T01) for story
[P7-S01](../../phase%202/SlotSense-AI-Phase-2-Product-Backlog.html#P7-S01), criteria AC1 and AC2. T03 and T04 build
AC3 and AC4. The design inputs are
[Security Architecture 11.5](../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#s11-5) to
[11.8](../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#s11-8), controls
[CTL-61](../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-61) and
[CTL-63](../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-63), and the open question
[Q-SEC-09](../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#Q-SEC-09).

**Status: the tools were approved by the owner on 15 December 2026** (decision log
[D-66 and D-67](../tracking/decision-log.md)). The approved tools are Trivy, TruffleHog, zizmor and
`eslint-plugin-security`, under the [install rules](#install-and-run-rules). The owner chose not to buy GitHub Code
Security or Secret Protection and not to turn on Dependabot alerts for now
([Decisions for the owner](#decisions-for-the-owner)).

- This document installs nothing and changes no workflow.
- The CI-only tools (Trivy, TruffleHog and zizmor) are installed with the deferred CI work, when P7-S01-T02 builds
  `.github/workflows/security-scan.yml`.
- `eslint-plugin-security` is being added to `apps/web` and `apps/site` on its own branch.
- The policy choices marked **Recommendation** are the security engineer's recommendations, not owner decisions:
  the suppression file format, the reading of NFR-SEC-4, the treatment of the existing `# noqa: S608` comments and
  the `source_ref` format.

Facts were checked on 15 December 2026, and each one names its source (see [Sources](#sources)). Anything not
checked is marked **Not verified**, with a way to check it.

## Recommendations at a glance

| Scan | What covers it today | Plan (tools approved 15 Dec 2026) | New tool | What fails a pull request |
|---|---|---|---|---|
| SAST, Python | ruff `S` rules and the SQL formatting guard | The same ruff `S` rules, with a SARIF copy of the results | None | Any `S` finding (the same as today) |
| SAST, TypeScript | ESLint presets, with no security rule switched on | Security rules from plugins that are already installed, plus `eslint-plugin-security` | `eslint-plugin-security` (npm dev dependency) | Any finding from these rules |
| Dependencies (SCA) | `pip_audit` on the installed environment; `npm audit --omit=dev --audit-level=high` | Keep both, and add a Trivy scan of `apps/backend/uv.lock` and the root `package-lock.json`, dev dependencies included | Trivy | A new critical or high finding |
| Secrets | Nothing in CI (SEC-SCAN-01 was a one-off scan) | TruffleHog: the pull request's commits on every PR, the full history every week, and a local pre-commit hook | TruffleHog | Any finding |
| Container images | No images exist yet | Trivy image scan, set up when P1 adds Dockerfiles | Trivy (same tool as SCA) | A new critical or high finding |
| IaC | The only infrastructure file is `.github/workflows/ci.yml` | zizmor for workflows now; Trivy misconfiguration scan for Terraform and Dockerfiles once they exist | zizmor; Trivy (same tool) | A new high finding (zizmor has no critical level); a new critical or high finding (Trivy) |
| CodeQL (Python, TypeScript, workflows) | Not available on this repository | Not now (D-67). Revisit if the repository moves to a GitHub organisation | GitHub Code Security (paid, not bought) | Not applicable |

The plan adds three binaries (Trivy, TruffleHog and zizmor) and one npm dev dependency, all approved on 15 December
2026 (D-66). [Option B: without Trivy](#option-b-without-trivy) is kept as the fallback if Trivy is withdrawn later.

## Facts that shape every choice

1. **GitHub's own scanning is not available on this repository as it stands.**
   - The repository is private and belongs to a personal account. `gh api repos/armankhan1999/Clinic_Appointment_System_AI`
     returned `owner.type = "User"` and `private = true`.
   - On 15 December 2026 the API answered as follows:
     - code scanning: 403, "Code scanning is not enabled for this repository";
     - secret scanning: 404, "Secret scanning is disabled on this repository";
     - Dependabot alerts: 403, "Dependabot alerts are disabled for this repository".
   - GitHub says: "You must be on a GitHub Team or GitHub Enterprise plan in order to purchase GitHub Code Security
     or GitHub Secret Protection" ([gh-ghas]). Personal accounts have the Free and Pro plans. Team is an organisation
     plan, and it is the plan whose description offers both products ([gh-plans]).
   - Prices: USD 19 for Secret Protection and USD 30 for Code Security, each per active committer per month
     ([gh-price]).
   - Uploading SARIF needs Code Security: "code scanning is available when GitHub Code Security features are enabled
     for the repository" ([gh-sarif-upload]).
   - Push protection for users only "Stops you from pushing secrets to public repositories"; push protection on a
     repository "Requires GitHub Secret Protection" ([gh-pp]).
   - **Not verified:** the account's plan (the CLI token lacks the scope to read it), and whether a personal account
     can buy either product. The docs above do not say.
   - **Consequence:** an upload to code scanning cannot work on this repository today.
     - The owner decided on 15 December 2026 not to buy Code Security or Secret Protection for now (D-67).
     - Every SARIF file is kept as a workflow artifact and findings are summarised in the job summary. An
       in-repository gate decides pass or fail ([The gate](#the-gate)).
     - P7-S01-T02 was changed to match. Revisit if the repository moves to an organisation.
2. **CodeQL is not free for private code.** The CodeQL terms do not allow automated, CI or CD analysis of a codebase
   that is not open source, "(e.g., code in a private repo in GitHub)". The exception is use "under a paid customer
   license for GitHub Advanced Security" ([codeql-terms]).
3. **A scanner is itself a supply-chain risk** ([TH-84](../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-84)).
   On 19 March 2026, a threat actor with stolen credentials did three things: published a malicious Trivy v0.69.4
   release, force-pushed 76 of 77 version tags in `aquasecurity/trivy-action`, and replaced all 7 tags in
   `aquasecurity/setup-trivy`. On 22 March 2026 the actor also pushed malicious Docker Hub images v0.69.5 and
   v0.69.6 (GHSA-69fq-xp46-6x23, CVE-2026-33634, [trivy-ghsa]). Every scanner here therefore follows the
   [install rules](#install-and-run-rules), not only Trivy.
4. **Semgrep is out for now** (decision D-57 in the [decision log](../tracking/decision-log.md)). SQL built by string
   formatting is blocked by `apps/backend/tests/unit/test_sql_formatting_guard.py` and ruff S608. No candidate below
   repeats that work.

## Rules for every scanner

### Install and run rules

The owner approved the tools on these conditions (D-66): a pinned binary, checksum and sigstore verification, never
`trivy-action` or `setup-trivy`, and no secrets in the scan job. The rules below spell them out:

- **Install.** Download the release binary at a pinned version and check its SHA-256 against the release checksum
  file. Where the project signs its releases, verify the signature as well:
  - TruffleHog publishes a `.sig` and a `.pem` file for its checksum file;
  - Trivy publishes a `checksums.txt.sigstore.json` bundle;
  - zizmor publishes no checksum file. Its v1.33.1 Linux binary has two GitHub artifact attestations, a SLSA
    provenance v1 and an in-toto release attestation (`gh api repos/zizmorcore/zizmor/attestations/<asset digest>`,
    checked 15 December 2026). T02 therefore verifies it with `gh attestation verify <file> --repo zizmorcore/zizmor`
    (gh 2.88.1 `--help`) and pins the SHA-256 that the release API reports for the asset.
- **No tag-pinned vendor actions.** Do not use vendor actions by tag. If an action is used, pin it by full commit
  SHA, as `.github/workflows/ci.yml:48-49` already does. Do not use `trivy-action` or `setup-trivy`. Treat scanner
  versions like dependencies (CTL-63) and bump them in reviewed pull requests.
- **Jobs.** Scan jobs run with `permissions: contents: read` and no repository secrets. They check out with
  `persist-credentials: false`, and pull requests from forks get no secrets
  ([CTL-64](../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-64)). A compromised scanner then
  finds nothing to steal.
- **Output.** Each scanner writes one SARIF 2.1.0 file per run, kept as a workflow artifact. Code scanning accepts
  only SARIF 2.1.0 ([gh-sarif]).
- **When it runs:**
  - every pull request: the changed code, the PR's commits and the lockfiles;
  - every push to `dev`: a full scan that feeds the register;
  - weekly: secret history;
  - nightly: the SBOM rescan of running images (P7-S02, once images exist).

### The gate

A single gate turns SARIF into a pass or fail result. It is a stdlib-only Python script (Proposed name
`scripts/scan_gate.py`; T02 builds it), which means no new dependency. It:

1. reads every SARIF file from the run;
2. gives each result a severity using [the mapping below](#severity-mapping);
3. drops results that match a valid suppression ([register and suppressions](#register-and-suppressions));
4. works out which results are new ([what "new" means](#what-new-means-and-the-baseline));
5. prints the finding ID, file, line, severity and, for dependencies and images, the fixed version when known
   (P7-S01-AC2);
6. exits with code 1 if any new critical or high finding remains, and fails on an expired or incomplete
   suppression (T04).

One gate means one severity policy and one suppression file, whatever the tool. Each tool's own fail flag would apply
its own rules and could not tell a new finding from an old one.

### Severity mapping

Findings use the register's four levels: `critical`, `high`, `medium` and `low`. The register's rules still apply
afterwards: raise a level when the finding is reachable without signing in and touches personal data; lower it only
with evidence that the code path is unreachable.

| Tool | Where the severity comes from | Mapping (Proposed) | Fails the PR |
|---|---|---|---|
| ruff `S` | Not in the SARIF. A probe with ruff 0.17.3 gave every result `level: "error"` and no `security-severity` | Gate: any finding fails, as `uv run ruff check` already does. Register severity by rule:<br>- **high** for code execution, unsafe deserialisation, shell injection, SQL built as text, TLS checks switched off and template escaping switched off (S102, S301, S302, S307, S506, S602, S604, S605, S608, S501, S323, S701, S704)<br>- **medium** for weak cryptography and randomness (S303, S304, S305, S311, S324, S502 to S505)<br>- **low** for the rest | Any finding |
| ESLint security rules | Rule ID | Gate: any finding fails. Register severity:<br>- **high** for `no-eval`, `no-implied-eval`, `no-new-func`, `react/no-danger`, `react/jsx-no-script-url`, `security/detect-eval-with-expression`, `security/detect-child-process`, `security/detect-non-literal-require` and `security/detect-bidi-characters`<br>- **medium** for `security/detect-unsafe-regex`, `security/detect-non-literal-regexp`, `security/detect-possible-timing-attacks`, `security/detect-pseudoRandomBytes`, `security/detect-non-literal-fs-filename` and `react/jsx-no-target-blank`<br>- **low** for the rest | Any finding |
| Trivy (vulnerabilities, misconfigurations) | Trivy's own `CRITICAL`, `HIGH`, `MEDIUM`, `LOW`, `UNKNOWN` ([trivy-filter]) | One to one. `UNKNOWN` counts as high at the gate until someone triages it, so the gate fails closed | New critical or high |
| TruffleHog | None: every finding is a credential | **Critical**, as the register defines "a live secret in the repository or an image". A finding proved to be a fake test value is suppressed, not lowered | Any finding (P7-S01-AC3) |
| zizmor | zizmor's own `informational`, `low`, `medium`, `high` ([zz-usage]) | `high` maps to high, `medium` to medium, and `low` and `informational` to low | New high |
| CodeQL (only if bought) | SARIF `security-severity`: over 9.0 is critical, 7.0 to 8.9 high, 4.0 to 6.9 medium, 0.1 to 3.9 low ([gh-sarif]) | The same ranges | New critical or high |

### What "new" means and the baseline

- **Code and configuration scanners** (ruff `S`, the ESLint rules, zizmor and Trivy misconfiguration) start from
  zero. Before T02 switches a scanner on, each of its current findings is either fixed, or recorded in the register
  and suppressed under T04. From then on, every finding is new.
  - ruff `S` is already at zero: `ruff check --no-cache .` in `apps/backend` printed "All checks passed!" on this
    branch.
  - There are 11 `# noqa: S608` comments outside the tests, all in migrations and `scripts/db_move.py`. Each is a
    SQL identifier case that the guard pins in `CHECKED_IDENTIFIERS`.
- **Dependency and image scanners** scan the pull request's base and head in the same job, with the same tool version
  and the same vulnerability database. A finding is new when its vulnerability ID, package and lockfile path appear
  in the head but not in the base.
  - An advisory published today against an unchanged dependency shows up in both scans, so it does not block
    unrelated pull requests.
  - The scan of `dev` records that advisory in the register, where it gets its deadline: 7 days for critical and 30
    for high ([deadlines](vulnerability-register.md#deadlines)).
- **Fingerprint.** The gate uses SARIF `partialFingerprints` when a tool provides them. Otherwise it builds one from
  the tool, the rule ID, the file path and a hash of the normalised matched line, without the line number. A line
  that only moves is therefore not new. Code scanning tracks alerts in a similar way through `primaryLocationLineHash`
  ([gh-sarif]).
- **Secrets.** The pull request scan covers only the PR's commits (base to head). The weekly job scans the whole
  history. The first history run is triaged one finding at a time:
  - a real secret is rotated and registered as critical;
  - a fake test value is suppressed.

  SEC-SCAN-01 (4 November 2026, [test execution tracker](../tracking/test-execution-tracker.md)) matched the 7 known
  secret values. It did not look for secret patterns, so the first pattern scan may find things it could not.
- **Reading NFR-SEC-4.** [NFR-SEC-4](../../phase%202/SlotSense-AI-Phase-2-Product-Backlog.html#NFR-SEC-4) asks for
  "0 unresolved critical or high findings at merge" and also allows 7 or 30 days to fix them. P7-S01-AC2 fails a pull
  request only on a new finding. **Recommendation** (the security engineer's reading, not an owner decision): a
  critical or high finding is unresolved when either
  - it is not in the register, or
  - its register entry is past its due date or its acceptance has expired.

  The P7-S01 gate enforces the first part and the P7-S08 check enforces the second. The owner can still overrule
  this reading (see [Decisions for the owner](#decisions-for-the-owner)).

### Register and suppressions

- **Recording.** Every finding that a pull request does not fix goes into `security/vulnerabilities.toml`
  ([register format](vulnerability-register.md#format)). Its `source` is `ci-sast`, `ci-dependency`, `ci-secret`,
  `ci-container` or `ci-iac`.
- **`source_ref`.** **Recommendation**, not an owner decision: `source_ref = "<tool>:<rule ID>:<fingerprint>"` (for
  example `trivy:CVE-2026-00000:<hash>` for a dependency). The register used to ask for "the SARIF alert number",
  which exists only in GitHub code scanning, and code scanning is not bought (D-67). The
  [register page](vulnerability-register.md#sources-that-feed-it) and `security/vulnerabilities.template.toml` now use this format.
- **One place to suppress.** T04's file is the only place to suppress a finding. It holds, for each entry: the tool,
  the rule, the fingerprint or path, a reason, an expiry no more than 90 days away, the approving security reviewer
  and the register ID (P7-S01-AC4). A suppressed finding is recorded with `status = "false-positive"`, as the register
  already says.
- **File format.** **Recommendation**, not an owner decision: `security/suppressions.toml`. The backend has no YAML
  parser (`apps/backend/uv.lock`), and D-56 chose TOML read with `tomllib` for the register for the same reason. The
  tracker row for T04 used to name `security/suppressions.yaml`; it now names the TOML file.
- **Tool-specific ignores are not used for new suppressions.** That covers `.trivyignore.yaml`, `trufflehog:ignore`,
  `# zizmor: ignore[...]`, `eslint-disable` and `# noqa`. The gate applies the T04 file instead.
- **Existing `# noqa: S608` comments.** **Recommendation**, not an owner decision: T04 treats the 11 existing
  comments as reviewed code exceptions,
  not as expiring suppressions, because the guard pins each expression and its count with a written check. Any other
  inline `noqa: S...`, or any `eslint-disable` of a security rule, needs a T04 entry.
- **Committed secrets.** A secret finding also follows the rotation runbook that T05 writes
  (`docs/security/runbooks/secret-leak.md`, not written yet). The secret is rotated even after the commit is removed
  (P7-S01-AC3).

## 1. SAST for Python and TypeScript

### What covers it today

- **Python.** ruff 0.17.3 (`apps/backend/uv.lock:1420`) runs with `S` (flake8-bandit) in `select`
  (`apps/backend/pyproject.toml:50`); tests ignore only S101, S105 and S106 (`:59`).
  - `ruff rule --all --output-format json` lists 73 `S` rules: 58 stable, 13 preview and 2 removed. Preview is off,
    so the 58 stable rules are active.
  - CI fails on any finding (`uv run ruff check`, `.github/workflows/ci.yml:59`).
  - The SQL formatting guard also covers DDL, GRANT and SET built as text, which S608 does not (D-57), and any
    text built by formatting inside `text()`, `execute()`, `exec_driver_sql()` or asyncpg's `fetch*()`, even a
    fragment with no SQL keyword (P7-S10-T04).
- **TypeScript.** `npm run lint` uses the `eslint-config-next` presets (16.5.1) for Next.js core web vitals and
  TypeScript. It has no security plugin.
  - `npx eslint --print-config app/layout.tsx` in `apps/web` showed these rules off: `react/no-danger`,
    `react/jsx-no-script-url`, `react/jsx-no-target-blank`, `no-eval`, `no-implied-eval` and `no-new-func`. Only
    `react/no-danger-with-children` is on.
  - `git grep` for `dangerouslySetInnerHTML`, `eval(` and `new Function(` in `apps/web` and `apps/site` found
    nothing.
- **Gaps.** CI runs ruff only inside `apps/backend`, so the three Python files in the root `scripts/` folder
  (`check_env.py`, `check_env_example.py`, `db_role_passwords.py`) get no `S` rules. Neither linter does dataflow
  (taint) analysis.

### Candidates

| Tool | Licence | Cost for this private repository | SARIF | Languages | Maintenance |
|---|---|---|---|---|---|
| ruff `S` rules (already locked) | MIT ([ruff-repo]) | None | Yes: `--output-format sarif` (`ruff check --help`, 0.17.3) | Python | Locked at 0.17.3; upgrades go through `uv.lock` |
| ESLint security rules: core rules, `eslint-plugin-react` 7.37.5 rules already installed, plus `eslint-plugin-security` | `eslint-plugin-security`: Apache-2.0 ([esl-sec]) | None | No built-in SARIF formatter in ESLint; the built-ins are `html`, `json-with-metadata`, `json` and `stylish` ([esl-fmt]). The gate converts ESLint's `json` output | TypeScript and JavaScript; the plugin's rules target Node.js and regular expressions ([esl-sec]) | `eslint-plugin-security` 4.2.1, published 30 October 2026 ([esl-sec-npm]) |
| GitHub CodeQL | CodeQL terms: no CI use on private code without a paid GitHub Advanced Security licence ([codeql-terms]) | USD 30 per active committer per month for Code Security, sold only on Team or Enterprise ([gh-price], [gh-ghas]) | Native | Python up to 3.14; TypeScript 2.6 to 7.0; GitHub Actions workflows ([codeql-langs]) | CodeQL bundle 2.27.7, 14 December 2026 ([codeql-rel]) |

Considered and not recommended:

- **Bandit 1.9.4** (Apache-2.0, has a `sarif` extra, 25 February 2026; [bandit-pypi]). ruff's `S` rules are a
  reimplementation of Bandit's checks (`linter: flake8-bandit` in `ruff rule --all`), so Bandit would repeat them.
  Not verified: whether every Bandit 1.9.4 check has a ruff equivalent.
- **`@microsoft/eslint-formatter-sarif` 3.1.0** (MIT, published 12 April 2024). It depends on `eslint ^8.9.0` and
  `jschardet: "latest"` (`npm view`). That would install a second ESLint and an unpinned package ([ms-sarif-fmt]).
- **Semgrep** is out for now (D-57).

### Recommendation

- **Python:** keep the ruff `S` rules and add a step that writes the same check as SARIF. No new tool.
- **TypeScript:**
  - switch on the security rules that are already installed (no new dependency);
  - add `eslint-plugin-security` as a dev dependency of `apps/web` and `apps/site` (approved on 15 December 2026,
    D-66; being added on its own branch).
- **CodeQL** is the only candidate here that does dataflow analysis. Not now (D-67): revisit if the repository moves
  to an organisation on Team or Enterprise and Code Security is bought. It would then also scan workflows.

### Rule set (outline)

- **Python:** `ruff check --select S --output-format sarif`, run with the backend settings so that the test ignores
  stay the same.
  - Also run it over the root `scripts/` folder, closing the gap above.
  - Leave out `phase 2/source/**`. Those document generators never run in the product.
- **TypeScript:** in both `eslint.config.mjs` files, add `pluginSecurity.configs.recommended` ([esl-sec]) and set
  these rules to `error`: `no-eval`, `no-implied-eval`, `no-new-func`, `no-script-url`, `react/no-danger`,
  `react/jsx-no-script-url` and `react/jsx-no-target-blank`.
  - Start with `security/detect-object-injection` off. It flags every `variable[key]` access ([esl-sec]), and
    TypeScript code uses that everywhere.
  - Not verified: how many findings these rules raise in our code today. T02 runs them once and either fixes or
    suppresses each finding before the gate goes live.

## 2. Dependency scanning (SCA)

### What covers it today

- **`pip_audit`.** CI runs `uv run python -m pip_audit --skip-editable` after `uv sync --locked`
  (`.github/workflows/ci.yml:68`). It checks the installed environment, which includes the `dev` group: "By default,
  uv includes the `dev` dependency group" ([uv-deps]).
  - pip-audit 2.10.1 does not read `uv.lock`. Its `--locked` option reads only `pylock.*.toml`
    (`pip_audit/_cli.py:414-424`).
  - Its output formats are `columns`, `json`, `cyclonedx-json`, `cyclonedx-xml` and `markdown`; there is no SARIF
    (`pip_audit --help`).
  - Packages locked for Windows only (`colorama`, `tzdata`, both marked `sys_platform == 'win32'` in `uv.lock`) are
    not installed on the Linux runner, so they are never checked. The owner develops on Windows.
- **`npm audit`.** CI runs `npm audit --omit=dev --audit-level=high` for `apps/web` and `apps/site`
  (`ci.yml:96`, `:129`).
  - It skips dev dependencies: 469 of 625 packages in `apps/web/package-lock.json` and 469 of 545 in `apps/site`.
    These are build tools that run in CI.
  - It fails on every high finding, old or new.
  - Its output is `--json` only, with no SARIF (`npm audit --help`, npm 11.6.2).
  - Both lockfiles are `lockfileVersion` 3.
- **GitHub.** Dependabot alerts are off on the repository (see [Facts](#facts-that-shape-every-choice)). GitHub's
  dependency graph supports pip, Poetry and npm, but does not list uv or `uv.lock` ([gh-depgraph]).

### Candidates

| Tool | Licence | Cost | SARIF | `uv.lock` / `package-lock.json` | Severity gate | Maintenance |
|---|---|---|---|---|---|---|
| Trivy (`trivy fs`) | Apache-2.0 ([trivy-repo]) | None | Yes: `--format sarif`, SARIF 2.1.0 ([trivy-report]) | `uv.lock`: yes, dev dependencies excluded unless `--include-dev-deps` ([trivy-py]). `package-lock.json`: parsed, dev dependencies excluded by default ([trivy-node]); which `lockfileVersion` values are supported is not stated (Not verified) | `--severity` filter; built-in severities ([trivy-filter]) | v0.77.0, 1 December 2026. Compromised in March 2026 ([trivy-ghsa]) |
| OSV-Scanner | Apache-2.0 ([osv-repo]) | None | Yes: `--format sarif`, SARIF 2.1.0 ([osv-out]) | Both listed ([osv-lock]); `lockfileVersion` not stated (Not verified) | No severity-based exit code. The feature request is still open ([osv-712]); the gate would apply it | v2.7.1, 9 November 2026; publishes an in-toto attestation file (`multiple.intoto.jsonl`) |
| Grype | Apache-2.0 ([grype-repo]) | None | Yes: `-o sarif` ([grype-cli]) | Both listed ([grype-pkgs]). Not verified: whether the `uv.lock` cataloger runs by default on a directory scan, because the page's legend did not render | `--fail-on <severity>`; `--only-fixed` ([grype-cli]) | v0.122.1, 18 November 2026 |

### Recommendation

- **Keep `pip_audit` and `npm audit` exactly as they are.** The owner set them up in Phase 1, and `npm audit` is
  stricter than this policy because it fails on old findings too.
- **Add Trivy** over both lockfiles (`apps/backend/uv.lock` and the root `package-lock.json`), with dev dependencies included. The reasons:
  - it reads `uv.lock` directly, including the Windows-only packages that CI never installs;
  - it writes SARIF with its own severities;
  - the same binary later covers container images and Terraform, so one approval covers three scan types.
- The March 2026 compromise is handled by the [install rules](#install-and-run-rules): a pinned version, a verified
  checksum and sigstore bundle, no vendor action, and no secrets in the job.
- OSV-Scanner was the Security Architecture's first choice for SCA (11.5). It is the alternative in
  [Option B](#option-b-without-trivy).

### Configuration (outline)

- **Pull requests.** For the base and for the head, run `trivy fs` with `--include-dev-deps --format sarif` over
  `apps/backend/uv.lock` and the root `package-lock.json`. The gate compares the two
  results.
- **`dev` and weekly runs.** Scan the head only and send every finding to the register.
- **Fixed versions.** P7-S01-AC2 asks the gate to show the fixed version. Not verified: whether Trivy's SARIF output
  carries it. If it does not, T02 keeps Trivy's JSON report for that field.
- **Severity.** Trivy's own levels, with `UNKNOWN` counted as high until triaged ([Severity mapping](#severity-mapping)).
- **Dev-only packages.** These follow the same rule. Their reachability can lower the register severity only with
  evidence, as the register requires.

## 3. Secret scanning of the diff and the history

### What covers it today

- **Nothing scans for secrets in CI.** The threat model's residual risk says so
  ([TH-87](../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-87);
  [threat model](threat-model.md)).
- SEC-SCAN-01 was a one-off check of 7 known values before the first push.
- `scripts/check_env_example.py`, run by `apps/backend/tests/unit/test_check_env_example.py`, rejects credential
  shapes, including Razorpay key prefixes. It covers `.env.example` files only.
- GitHub secret scanning and push protection are not available
  ([Facts](#facts-that-shape-every-choice), item 1).

### Candidates

| Tool | Licence | Cost | SARIF | Diff, history and pre-commit | Providers we use | Maintenance |
|---|---|---|---|---|---|---|
| TruffleHog | AGPL-3.0 ([th-repo]) | None for the open-source CLI | Yes: `--sarif` ([th-repo], README at v3.100.1) | `--since-commit` with `--branch` for a range; `git` mode for history; a pre-commit hook; checks live credentials unless `--no-verification` ([th-repo]) | `pkg/detectors` at v3.100.1 includes `razorpay`, `telegrambottoken`, `googlegemini`, `gcp`, `metaapi` and `postgres` | v3.100.1, 23 November 2026; checksum file comes with a `.sig` and a `.pem` |
| gitleaks | MIT ([gl-repo]) | None for the CLI. `gitleaks-action` needs a licence key for organisation accounts, not personal ones ([gl-action]) | Yes: `--report-format sarif` ([gl-repo]) | `git` mode with `--log-opts` for a range; `--baseline-path`; a pre-commit hook ([gl-repo]) | 222 rules in the default config at v8.30.1. None is named for Razorpay; `telegram-bot-api-token` and `gcp-api-key` exist | v8.30.1, 21 March 2026. The README says it is "feature complete… Future releases will be security patches only", as the author moves to Betterleaks ([gl-repo]) |
| GitHub Secret Protection | GitHub product | USD 19 per active committer per month, sold only on Team or Enterprise ([gh-price], [gh-ghas]) | Native alerts | Repository push protection plus scanning ([gh-pp]) | GitHub's partner patterns (not checked for Razorpay) | Not applicable |

Considered and not recommended: **Betterleaks** (MIT, from the gitleaks authors; v1.10.1 on 12 November 2026). Its
v2 release candidates remove "the CSV, JUnit, SARIF, and template reporters" and `--baseline-path` ([bl-v2]), which
would break the SARIF criterion.

### Recommendation

**TruffleHog** for both the CI scans and the local hook. The reasons:

- it is actively released;
- it writes SARIF;
- its detectors cover the providers SlotSense uses: Razorpay, Telegram, Gemini, Meta and Postgres URLs;
- it runs on the owner's Windows PC (a `windows_amd64` binary is published).

Its licence is AGPL-3.0. We would run the unmodified binary in CI and ship none of it. Not verified: whether a
company or customer policy forbids AGPL tools in the build. If one does, use gitleaks instead, with a custom rule for
Razorpay key IDs.

### Configuration (outline)

- **Pull requests.** Scan only the PR's commits, from the base commit to the head, with `--no-verification` and SARIF
  output. Any result fails (P7-S01-AC3).
  - Verification is off so that CI never sends a candidate secret to a provider's API. The runbook rotates the secret
    whether it is live or not.
  - Not verified: whether `--fail` (exit 183, "if valid credentials are found") also fires on unverified results. The
    gate fails on any SARIF result, so the build does not depend on that flag.
- **Weekly.** Scan the whole history and send every result to the register.
- **Pre-commit hook.** A plain git hook in `.githooks/`, switched on with `git config core.hooksPath .githooks`. This
  needs no `pre-commit` framework, so no new dependency. It needs the TruffleHog binary on each developer's PC.
  - A hook can be skipped (`git commit --no-verify`), which is why CI is the gate.
  - Exact hook arguments come from TruffleHog's pre-commit documentation for the pinned version.
- **Test fakes.** `test_check_env_example.py` already builds its fake tokens at run time "so no scanner sees a
  token-shaped literal" (commit 71c3696). New tests follow the same pattern. If a fake literal is unavoidable, it is
  suppressed under T04.
- **Testing AC3.** Not verified: which Razorpay value formats TruffleHog's `razorpay` detector matches (a key ID
  alone, or only a key ID with its secret). T06 seeds the fixture "in the right format" for the chosen tool.

## 4. Container image scanning

### What covers it today

Nothing. The repository has no Dockerfile and no image (`git ls-files`); P1-S06 creates the image pipeline. This
choice is made now and switched on when images exist.

### Candidates

| Tool | Licence | Cost | SARIF | OS packages | Severity gate | Maintenance |
|---|---|---|---|---|---|---|
| Trivy (`trivy image`) | Apache-2.0 | None | Yes ([trivy-report]) | Alpine, Wolfi, Chainguard, RHEL family, Amazon Linux, Azure Linux, SUSE, Debian, Ubuntu, Bottlerocket, Distroless and others ([trivy-os]) | `--severity` ([trivy-filter]) | As in section 2 |
| Grype | Apache-2.0 | None | Yes ([grype-cli]) | Alpine, Debian, Ubuntu, RHEL, Oracle Linux, Amazon Linux "and more"; also scans SBOMs ([grype-repo]) | `--fail-on`, `--only-fixed` ([grype-cli]) | v0.122.1, 18 November 2026 |
| OSV-Scanner (`scan image`) | Apache-2.0 | None | Yes | Alpine, Debian and Ubuntu (including chiseled) only ([osv-lock]) | Through the gate ([osv-712]) | v2.7.1, 9 November 2026 |

### Recommendation

**Trivy**, because it is the same binary already approved for SCA. Grype is the alternative.

### Configuration (outline)

- **When it runs.** In the image build job, before the push to ECR. Scan the built image, write SARIF, and fail on a
  new critical or high finding against the previous image of the same service.
- **Unfixed vulnerabilities.** As written, the policy fails on unfixed critical or high findings too. Whether to
  accept unfixed base-image CVEs through register acceptances is decided with the image work, once the base images
  are known.
- **Nightly rescans.** Rescans of running images' SBOMs are P7-S02-T03. Trivy can write SBOMs ([trivy-report]), so
  P7-S02 may not need Syft. That is decided there.

## 5. IaC scanning

### What covers it today

- There is no Terraform yet (P1 creates `infrastructure/terraform/`).
- `infrastructure/db/*.sql` holds database bootstrap scripts. The P2 schema lint covers RLS and grants; they are not
  infrastructure as code.
- The only infrastructure file is `.github/workflows/ci.yml`. It already:
  - pins actions by SHA (`:48-49`);
  - sets `permissions: contents: read` (`:8-9`).

  Its checkouts do not set `persist-credentials: false`. Not verified as a finding until zizmor runs.

### Candidates

| Tool | Licence | Cost | SARIF | What it reads | Severities | Maintenance |
|---|---|---|---|---|---|---|
| zizmor | MIT ([zz-repo]) | None | Yes: `--format=sarif` ([zz-usage]) | GitHub Actions workflows and actions | `informational` to `high`, plus a confidence level ([zz-usage]) | v1.33.1, 22 November 2026 |
| Trivy (`trivy config`) | Apache-2.0 | None | Yes | Terraform (`*.tf`, `*.tfvars`), Terraform plan JSON, Dockerfile, Kubernetes, Helm, CloudFormation, ARM. It does not list GitHub Actions ([trivy-iac]) | Built in ([trivy-filter]) | As in section 2 |
| Checkov | Apache-2.0 ([ckv-repo]) | None for the CLI | Yes: `--output sarif` ([ckv-cli]) | Includes `terraform`, `terraform_plan`, `dockerfile`, `github_actions` and `secrets` ([ckv-cli]) | A severity threshold needs the Prisma Cloud platform API key ([ckv-repo], README). Not verified: whether results carry any severity without the key | 3.4.15, 13 December 2026; 52 direct dependencies on PyPI ([ckv-pypi]) |

CodeQL would also scan workflows ([codeql-langs]), but only with Code Security.

### Recommendation

- **zizmor now**, because the workflow file is the only infrastructure code there is.
- **Trivy misconfiguration** for Terraform, the Terraform plan and Dockerfiles once P1 creates them. It is the same
  binary, it has built-in severities, and it reads plan JSON.
- Checkov is the alternative in [Option B](#option-b-without-trivy). It needs the platform API key for severity
  thresholds, so without the key SlotSense would keep its own table of check IDs and severities.

### Rule set (outline)

- **zizmor:** every audit on `.github/workflows/*.yml`, with SARIF output. The gate fails on new high findings, at
  any confidence level.
- **Trivy configuration scan:** the built-in checks, run on the Terraform folders and on `terraform show -json` of
  each plan, before the plan is reviewed (Security Architecture
  [11.8](../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#s11-8)). The policy set must cover at least
  the minimum in 11.8:
  - account-level S3 Block Public Access, SSE-KMS and versioning;
  - no inbound `0.0.0.0/0` except the ALB and the LiveKit media and TURN ports;
  - CloudTrail, GuardDuty and Config on in every account and both Regions;
  - encryption at rest and KMS rotation;
  - locked-down Terraform state.

  Not verified: which of these the built-in checks already cover. Any that are missing need custom checks in P1.
- **Dockerfiles:** the built-in checks. A non-root user and base images pinned by digest are required by
  [11.6](../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#s11-6). Not verified: whether built-in
  checks cover both.

## Option B: without Trivy

Trivy was approved on 15 December 2026 (D-66). This is the fallback if that approval is withdrawn, for example
after another incident like the one in March 2026:

| Scan | Option B tool | Trade-off |
|---|---|---|
| SCA | OSV-Scanner | The Security Architecture's first choice. No severity-based exit code; the gate supplies one |
| Containers | Grype | `--fail-on` and broad OS coverage; pairs with Syft for P7-S02 |
| Terraform and Dockerfiles | Checkov | Severity thresholds need the platform API key, so SlotSense keeps its own table of check IDs and severities. Runs from its own isolated environment because of its 52 direct dependencies; it is never added to the backend lock |

Option B means five new tools instead of three. TruffleHog, zizmor and the ESLint changes are the same in both
options.

## Threats, controls and standards

| Scan | Threats | Controls | OWASP Top 10:2025 | ASVS 5.0.0 |
|---|---|---|---|---|
| SAST | Injection and XSS paths in the code | CTL-21, CTL-22, CTL-61 | A05 Injection | V15 Secure Coding and Architecture |
| SCA and container | TH-86 | CTL-61, CTL-62, CTL-63 | A03 Software Supply Chain Failures | V13 Configuration, V15 |
| Secrets | TH-87 | CTL-40, CTL-61 | A04 Cryptographic Failures (keys and credentials) | V13 |
| IaC and workflows | TH-88, TH-84 | CTL-61, CTL-64 | A02 Security Misconfiguration; A03 | V13 |

The threat and control IDs are in the
[Security Architecture](../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#s11-5). The ASVS chapter
names follow its section 9.

## Inconsistencies found and fixed

The first version of this file listed five disagreements between the Phase 2 documents. All five were fixed at their
sources on 15 December 2026, and the pages were rebuilt with `phase 2/source/build_all.py`. Three more were found
while fixing them and were fixed too.

| # | Disagreement | Fix |
|---|---|---|
| 1 | The backlog note on P7-S01 said "the LLD proposes a shortlist". The shortlist is in Security Architecture 11.5, and the LLD has none | The note now points to Security Architecture 11.5, this file and D-66 and D-67 (`phase 2/source/backlog/a_src/p5_p8.py`) |
| 2 | P7-S01-T02 said "SARIF upload to code scanning", which is not possible without Code Security (see [Facts](#facts-that-shape-every-choice)) | T02 now keeps SARIF as workflow artifacts read by the stdlib-only gate script, with no upload, as D-67 decided (`phase 2/source/tracker/src_t1/p7a.py`) |
| 3 | P7-S01-T04 named `security/suppressions.yaml`. The backend has no YAML parser, and D-56 chose TOML for the register | T04 now names `security/suppressions.toml`, read with the standard library (`p7a.py`). The format is a recommendation; see below |
| 4 | The register's `source_ref` for CI scans named "the SARIF alert number", which exists only in code scanning | The [register page](vulnerability-register.md#sources-that-feed-it) and `security/vulnerabilities.template.toml` now give `<tool>:<rule ID>:<fingerprint>` |
| 5 | Security Architecture 11.5 listed "GitHub push protection if our plan includes it Not verified" | 11.5 now says push protection is not used: for a repository it needs Secret Protection, which is sold only with Team or Enterprise and is not bought ([gh-pp], [gh-ghas], D-67). The 11.5 table, its rules paragraph, the 11.7 hook line, open question Q-SEC-09 and control CTL-61 now name the approved tools (`phase 2/source/security/src-b/s11a.html`, `s14b.html`, `src-a/controls_data.py`) |
| 6 | Security Architecture 11.5 proposed "Semgrep Community Edition or GitHub CodeQL" for SAST, which contradicts D-57 | The SAST row now names ruff `S`, the SQL formatting guard and the ESLint security rules, and says CodeQL needs Code Security (`s11a.html`) |
| 7 | P1-S05's IaC-scanner task also pointed to "the LLD shortlist" and named Checkov | It now names the approved Trivy misconfiguration scan (`phase 2/source/tracker/src_t1/p1a.py`) |
| 8 | The CTL-61 title "Security scanners in CI (tools Proposed)" was copied into the seven threat-model context pages | The title is now "Security scanners in CI" in the control catalogue and in `docs/security/threat-model/*.md` |

Left as it is, and reported: the P1-S08 task text in `phase 2/source/tracker/src_t1/p1b.py` still says "add a Semgrep
rule". That task is done, and its tracker note already records that the Semgrep part was skipped under D-57.

## Not verified

| Item | How to check |
|---|---|
| The GitHub plan of the account, and whether a personal account can buy Code Security or Secret Protection | The owner checks the account's billing settings on GitHub, or GitHub support confirms |
| `lockfileVersion` 3 support in Trivy, OSV-Scanner and Grype (none of their docs states it) | T06's seeded vulnerable pin in the root `package-lock.json` must appear in the scan |
| Whether Trivy's SARIF output carries the fixed version | T02 reads one SARIF file and one JSON file for the seeded pin |
| Whether Grype's `uv.lock` cataloger runs by default on directory scans | Only matters under Option B: `grype dir:apps/backend -o json` lists the packages from `uv.lock` |
| Which Razorpay value formats TruffleHog's `razorpay` detector matches, and whether `--fail` fires on unverified results | T03 and T06 run the pinned binary on the seeded fixture |
| Whether gitleaks' `generic-api-key` rule catches Razorpay keys | Only matters if gitleaks is chosen: run it on the same fixture |
| zizmor's findings on `ci.yml` | T02's first run; expected: checkouts without `persist-credentials: false` |
| How many findings the new ESLint rules raise in `apps/web` and `apps/site` | T02 runs `npm run lint` with the new configuration |
| Whether every Bandit 1.9.4 check has a ruff equivalent | Compare Bandit's test list with `ruff rule --all` (only needed if Bandit is reconsidered) |
| Which Security Architecture 11.8 policies Trivy's built-in Terraform checks cover | P1, against the first Terraform modules |
| Whether any policy forbids AGPL-licensed build tools | The owner, or counsel |
| The Actions minutes included for a private repository on the owner's plan | GitHub billing settings |
| Whether code scanning merge protection fails only on alerts that the pull request adds | Only matters if Code Security is bought; the page read did not say ([gh-merge]) |

## Decisions for the owner

### Decided by the owner on 15 December 2026

Recorded as D-66 and D-67 in the [decision log](../tracking/decision-log.md).

1. **Trivy** (SCA now; containers and Terraform later): **approved**, under the
   [install rules](#install-and-run-rules):
   - a pinned binary;
   - checksum and sigstore verification;
   - never `trivy-action` or `setup-trivy`;
   - no secrets in the scan job.
2. **TruffleHog** (CI and local pre-commit hook): **approved**. AGPL-3.0, run unmodified.
3. **zizmor** (workflow scanning): **approved**.
4. **`eslint-plugin-security`** (dev dependency of `apps/web` and `apps/site`): **approved**. It is being added to
   both apps on another branch. The security engineer still recommends `detect-object-injection` off at first.
5. **GitHub Code Security** (CodeQL and uploads to code scanning): **not now**. SARIF stays in CI workflow artifacts,
   read by the stdlib-only gate script. Revisit if the repository moves to an organisation.
6. **GitHub Secret Protection** (push protection): **not now**. TruffleHog in CI and the local hook cover the need.
7. **Dependabot alerts**: **not now**.
8. **When:** the CI-only tools (Trivy, TruffleHog and zizmor) are installed with the deferred CI work, not before.

Not adopted, as recommended:

- Bandit, which repeats ruff `S`;
- gitleaks, which is frozen and has no Razorpay rule;
- Betterleaks, whose v2 drops SARIF;
- `@microsoft/eslint-formatter-sarif`, which installs ESLint 8 and an unpinned dependency;
- Semgrep (D-57);
- OSV-Scanner, Grype and Checkov, except under [Option B](#option-b-without-trivy).

### Recommendations the owner has not decided

These are the security engineer's recommendations, not owner decisions. T02 and T04 build on them unless the owner
says otherwise:

- T04's suppression file is TOML (`security/suppressions.toml`) rather than YAML, in line with D-56.
- The [reading of NFR-SEC-4](#what-new-means-and-the-baseline): unresolved means not in the register, or past its
  due date or expired acceptance.
- The 11 existing `# noqa: S608` comments stay as pinned code exceptions, not expiring suppressions.
- The register's `source_ref` format for CI findings: `<tool>:<rule ID>:<fingerprint>`.

Switching on the ESLint rules that are already installed adds no dependency. It is listed here so the owner can see
it.

## Sources

Local evidence, all run on 15 December 2026 in this repository:

- `gh api` calls on the repository and on each tool's latest release (`repos/<owner>/<repo>/releases/latest`);
- `ruff rule --all` and `ruff check --help` with ruff 0.17.3;
- `pip_audit --help` and `pip_audit/_cli.py` with pip-audit 2.10.1;
- `npm audit --help` with npm 11.6.2;
- `npm view` for npm packages;
- `npx eslint --print-config` in `apps/web`.

[gh-ghas]: https://docs.github.com/en/get-started/learning-about-github/about-github-advanced-security
[gh-plans]: https://docs.github.com/en/get-started/learning-about-github/githubs-plans
[gh-price]: https://github.com/security/plans
[gh-sarif-upload]: https://docs.github.com/en/code-security/code-scanning/integrating-with-code-scanning/uploading-a-sarif-file-to-github
[gh-sarif]: https://docs.github.com/en/code-security/code-scanning/integrating-with-code-scanning/sarif-support-for-code-scanning
[gh-pp]: https://docs.github.com/en/code-security/concepts/secret-security/push-protection
[gh-depgraph]: https://docs.github.com/en/code-security/reference/supply-chain-security/dependency-graph-supported-package-ecosystems
[gh-merge]: https://docs.github.com/en/code-security/code-scanning/managing-your-code-scanning-configuration/set-code-scanning-merge-protection
[codeql-terms]: https://github.com/github/codeql-cli-binaries/blob/main/LICENSE.md
[codeql-langs]: https://codeql.github.com/docs/codeql-overview/supported-languages-and-frameworks/
[codeql-rel]: https://github.com/github/codeql-action/releases/tag/codeql-bundle-v2.27.7
[ruff-repo]: https://github.com/astral-sh/ruff
[bandit-pypi]: https://pypi.org/project/bandit/1.9.4/
[esl-sec]: https://github.com/eslint-community/eslint-plugin-security
[esl-sec-npm]: https://www.npmjs.com/package/eslint-plugin-security
[esl-fmt]: https://eslint.org/docs/latest/use/formatters/
[ms-sarif-fmt]: https://www.npmjs.com/package/@microsoft/eslint-formatter-sarif
[uv-deps]: https://docs.astral.sh/uv/concepts/projects/dependencies/
[trivy-repo]: https://github.com/aquasecurity/trivy/releases/tag/v0.77.0
[trivy-py]: https://trivy.dev/latest/docs/coverage/language/python/
[trivy-node]: https://trivy.dev/latest/docs/coverage/language/nodejs/
[trivy-report]: https://trivy.dev/latest/docs/configuration/reporting/
[trivy-filter]: https://trivy.dev/latest/docs/configuration/filtering/
[trivy-iac]: https://trivy.dev/latest/docs/coverage/iac/
[trivy-os]: https://trivy.dev/latest/docs/coverage/os/
[trivy-ghsa]: https://github.com/aquasecurity/trivy/security/advisories/GHSA-69fq-xp46-6x23
[osv-repo]: https://github.com/google/osv-scanner/releases/tag/v2.7.1
[osv-lock]: https://google.github.io/osv-scanner/supported-languages-and-lockfiles/
[osv-out]: https://google.github.io/osv-scanner/output/
[osv-712]: https://github.com/google/osv-scanner/issues/712
[grype-repo]: https://github.com/anchore/grype
[grype-pkgs]: https://oss.anchore.com/docs/capabilities/all-packages/
[grype-cli]: https://oss.anchore.com/docs/reference/grype/cli/
[th-repo]: https://github.com/trufflesecurity/trufflehog/tree/v3.100.1
[gl-repo]: https://github.com/gitleaks/gitleaks
[gl-action]: https://github.com/gitleaks/gitleaks-action
[bl-v2]: https://github.com/betterleaks/betterleaks/blob/main/docs/v2_migration.md
[ckv-repo]: https://github.com/bridgecrewio/checkov
[ckv-cli]: https://www.checkov.io/2.Basics/CLI%20Command%20Reference.html
[ckv-pypi]: https://pypi.org/project/checkov/
[zz-repo]: https://github.com/zizmorcore/zizmor
[zz-usage]: https://docs.zizmor.sh/usage/
