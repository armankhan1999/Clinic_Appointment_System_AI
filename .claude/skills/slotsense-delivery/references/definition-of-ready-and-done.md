# Definition of ready and definition of done

The backlog is authoritative: `phase 2/SlotSense-AI-Phase-2-Product-Backlog.html#s1-1` (ready) and `#s1-2`
(done). This file restates each backlog item with the evidence it needs (checked against the backlog
render of 12 December 2026). If they ever differ, the backlog wins; tell the user about the difference.

## Definition of ready (check before step 4)

| Backlog item | Evidence |
|---|---|
| The story names its persona, plan gate, release, priority and points, and links its epic's feature in the BRD | Story header in the backlog |
| Criteria cover the happy path, validation and negative paths, tenant isolation, audit, and external failures where an outside system is called | Read each criterion; missing ones go back to `slotsense-product-owner` |
| Dependencies are done or scheduled earlier in the same sprint | Tracker status pills of the "Depends on" tasks |
| API and data changes are reflected in the LLD | Anchors `tbl-`, `api-`, `evt-`, `q-`, LLD section 11 codes |
| UI stories have a design from `slotsense-ui-designer` that follows the SlotSense design system, including empty, loading and error states | The designer's spec or merged screen |
| Security-relevant stories (identity, money, personal data, AI) have threats and controls listed in the security architecture | `TH-nn` / `CTL-nn` ids for the story |
| Anything marked Not verified that the story depends on is resolved or has a spike story ahead of it | The Not verified notes of the story and the LLD section |

Working additions (not in the backlog, but needed to start safely): the decisions the task needs are
Decided or explicitly accepted while Proposed; external prerequisites exist (sandbox credentials,
provider approval, AWS account); the tracker's Agent column names you.

A task that is not ready is not started: set it to Blocked with the reason, or ask.

## Definition of done (check before setting Done)

| Backlog item | Evidence you quote in the report |
|---|---|
| Every acceptance criterion has an automated test (unit, integration against a real Postgres with RLS on, or Playwright end to end) and it passes in CI | Test names mapped to criterion ids; local output; CI run when one exists |
| The cross-tenant isolation suite passes: no query, API, job, cache key, file path or log line can reach another tenant's data | Isolation test names and output (`slotsense-multitenancy`) |
| Lint, format and type checks are clean for every app touched | `uv run ruff check`, `uv run ruff format --check`, `uv run mypy`, `uv run pytest -q`; `npm run lint`, `npx tsc --noEmit`, `npm run test`, `npm run build` output |
| Security checks: dependency audit, secret scan and static analysis with no new high or critical finding; inputs validated at every trust boundary; authorization on every endpoint; no secrets or personal data in logs | `pip_audit` and `npm audit` output (CI runs both today); scanners added by P7 once they exist; Not verified for any scanner that does not exist yet |
| Business-data writes and security events are audit-logged; errors are RFC 9457 problem details with stable codes; every external call has a timeout, retries with backoff and a user-facing fallback | Audit rows seen in the live check; problem bodies in the network panel; tests of the failure path |
| Migrations are reversible, tested up and down, and safe for existing data (expand, backfill, contract) | `uv run alembic -x schema=clinic_test upgrade head`, `tests/integration/test_migrations.py`, lock-safety review |
| UI meets WCAG 2.2 AA, works by keyboard, has no console errors, and was checked in a live browser at 1440x900 and 390x844, including the network panel | Playwright run or live-browser notes with both viewports |
| AI changes pass the evaluation suites (the 38 Phase 1 scenarios plus the feature's own suite) with no drop in faithfulness or safety scores | Baseline and after results per category (`slotsense-ai-engineering`) |
| Metering events are recorded for every billable action the story adds, and the plan gate is enforced | Usage rows and a not-entitled test |
| Docs are updated (API reference, runbook, `.env.example`) and the tracker row is marked done with the commit reference | File list; tracker row HTML |

Working additions: the full suite matches or beats the baseline you ran before the change; a security
review task by `slotsense-security-engineer` is done (or the status stays In review) where the story
touches identity, money, personal data, files, webhooks or AI; the work is committed on `dev`.

"Passes in CI": the backend and web jobs run on every push (`.github/workflows/ci.yml:3-6`). Until a run
exists for your commit, quote your local output and say the CI run is pending. If any item cannot be
shown, the task is not Done. Use In review and say what is missing.
