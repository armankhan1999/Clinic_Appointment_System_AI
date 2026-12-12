---
name: slotsense-testing
description: How SlotSense AI is tested - test levels and where each lives, real Postgres with row-level security on, the cross-tenant isolation suite, the role and scope authorisation matrix, idempotency, concurrency and webhook replay tests, fakes only at external adapter boundaries, Playwright end-to-end with a clean console, accessibility checks, AI evaluation suites, load tests, synthetic test data, baselines and the flaky-test policy. Use when writing or reviewing tests for any story, planning QA for an epic, or deciding whether a change is proven.
when_to_use: '"write tests", "test plan", "QA", "acceptance test", "integration test", "cross-tenant test", "RLS test", "authorization matrix", "idempotency test", "webhook replay", "Playwright", "e2e", "accessibility", "axe", "load test", "flaky test", "regression", "baseline", "test data"'
---

# Testing SlotSense AI

A test is evidence that an acceptance criterion holds in the real system. SlotSense's two existential
risks, a cross-tenant leak and a wrong booking, payment or identity action, are tested at the level where
they can actually happen: the database with RLS on, the API with real sessions, and the browser with the
real stack. Commands and live-check steps are in `slotsense-delivery`
(`references/checks-and-verification.md`); this skill says what to test and how.

Phase 2 documents in `phase 2/`: `SlotSense-AI-Phase-2-Product-Backlog.html` (criteria to automate, linked
as `#E07-S03-AC2`; section 1.2 definition of done; NFRs such as `#NFR-SEC-6`), `SlotSense-AI-Phase-2-LLD.html`
(tables, endpoints, events and the sequences in section 13), `SlotSense-AI-Phase-2-Security-Architecture.html`
(controls `CTL-nn` and the tests each one names), `SlotSense-AI-Phase-2-Task-Tracker.html` (`[QA]` tasks and
their `acs` lists) and `index.html`. The backlog's criteria win on behaviour: a test asserts what the
criterion says, and a conflict with a design document goes to the user.

## Non-negotiables

1. **One test per acceptance criterion, named for it.** Map each `E07-S03-AC2` to a test name in the
   report. A criterion without a test is not done.
2. **Never mock the code under test.** Fakes are allowed only at external boundaries: the LLM adapter
   (`apps/backend/tests/unit/agent_doubles.py`: "the external dependency, never the loop under test"),
   WhatsApp, Telegram, Razorpay, ABDM, HIS connectors, speech services. Each fake has a contract test
   against the provider's documented payloads, and a `live`-marked smoke test where a sandbox exists.
3. **Real Postgres with RLS on.** Integration tests run against the `clinic_test` schema as the non-owner
   role `clinic_test_app`, with cleanup as `clinic_migrator`; they refuse `ENV=production`
   (`apps/backend/tests/integration/conftest.py:33`). No SQLite, no in-memory repositories for data rules.
4. **Two tenants in every data test.** Every tenant-scoped feature has a cross-tenant test: tenant B can
   neither read, change, count, infer nor exhaust anything of tenant A, through API, tools, queues, caches,
   files, vectors, traces and exports. The isolation suite runs on every pull request and fails CI naming
   the table or route (P2-S10, NFR-SEC-6). Suite design: [references/tenant-isolation-and-authz.md](references/tenant-isolation-and-authz.md).
5. **Synthetic data only.** No real patient, doctor, phone, ABHA or hospital data in tests, fixtures,
   screenshots, eval sets or logs. Factories make the data (`tests/integration/factories.py` uses the
   fictional range +1 202-555-01xx). Never an Aadhaar-shaped number except in redaction tests, and then
   one that fails the checksum.
6. **Baseline first.** Run the suite before the change and after it; report both counts. A test that
   passed before and fails now is a regression until proven otherwise.
7. **Never weaken a test to pass.** No skipped, deleted or loosened assertions, no `# type: ignore`, no
   added retries to hide flakiness. A wrong test is explained and changed only with the user's agreement.
8. **Clean browser.** End-to-end specs fail on console errors or warnings, page errors, 5xx responses and
   failed requests (`apps/web/tests/e2e/clean-browser.ts`).

## Test levels

| Level | Where | What it proves | Details |
|---|---|---|---|
| Unit | `apps/backend/tests/unit`, `apps/*/tests/unit` (Vitest) | Pure rules: slot maths, grounding, redaction recognisers, KPI 22 formula, state machines | [references/test-levels-and-data.md](references/test-levels-and-data.md) |
| Integration | `apps/backend/tests/integration` | Services, SQL, RLS, migrations, API with real cookies (`api_harness.py`), tools against the test schema | same |
| Isolation and authorisation | integration level, tagged per feature | Cross-tenant, role, branch, plan entitlement | [references/tenant-isolation-and-authz.md](references/tenant-isolation-and-authz.md) |
| Contract (OpenAPI) | integration level, driven by the OpenAPI 3.1 document (ADR-222) | Every endpoint covered by the isolation suite (P2-S10-AC2); every mutating endpoint writes its audit row (NFR-OBS-4); response shapes and problem codes match the document | [references/test-levels-and-data.md](references/test-levels-and-data.md) |
| Reliability | integration level | Idempotency, concurrency, webhook signature and replay, outbox and retries | [references/reliability-tests.md](references/reliability-tests.md) |
| End to end | `apps/web/tests/e2e`, `apps/site/tests/e2e`, later `apps/patient` | Real stack in a browser, clean console, accessibility | [references/playwright-and-a11y.md](references/playwright-and-a11y.md) |
| AI evaluation | `tests/integration/test_agent_eval.py` (`-m eval`) and Phase 2 suites | Task success, safety, grounding, latency through the real model | [references/ai-evals.md](references/ai-evals.md) |
| Load and resilience | Proposed (no tool chosen yet) | NFR budgets under load, per-tenant fairness | [references/load-flaky-baseline.md](references/load-flaky-baseline.md) |

Markers (`apps/backend/pyproject.toml`): `integration` (auto-applied under `tests/integration`), `live`
(real providers), `eval` (real model); default runs exclude `live` and `eval`. `filterwarnings = ["error"]`
makes any new warning fail the suite.

## What every story's tests cover

Pick from this list in the test plan; each line that applies becomes at least one test:
- Happy path for each criterion.
- Invalid input at each boundary (too long, wrong type, unknown field, wrong enum, past dates, time zones).
- Permission: a role without the permission gets 403 `forbidden`; a plan without the feature gets 403
  `feature_not_in_plan`; another tenant's object, or one in a branch or department outside the caller's
  scope, gets 404, never 200 or 403 (P2-S10-AC2, P3-S05-AC2).
- Tenant isolation: the second tenant cannot see or affect the first.
- Audit: the audit row exists with actor, tenant, action, entity and request ID, and holds no personal data
  beyond what the design allows.
- Metering and entitlement: usage event recorded once; feature blocked on plans without it.
- Idempotency and concurrency for writes; replay for webhooks.
- External failure: provider timeout, 5xx, bad signature, malformed payload; the user sees the designed
  fallback and nothing is half-written.
- Language and accessibility for anything a person sees.
- Logs: the request's log lines carry `request_id` and `tenant_id` and no personal data.

## How to work (QA engineer or any agent writing tests)

1. Read the story, its criteria, the LLD sections and the existing tests near the code.
2. Write the test plan: criterion -> test name -> level -> data -> expected result. Add the isolation,
   permission, audit, metering and failure tests above.
3. Run the baseline. Write the tests; run them and watch them fail for the right reason.
4. After the implementation, run the full suite, the relevant end-to-end specs against the restarted
   stack, and the eval suite when the change is model-facing (ask first: it spends quota).
5. Check the database rows and logs by hand once (read-only queries), as the delivery skill describes.
6. Report.

## Report format

```
## Test report: <task or story id>
Baseline: <command> -> <passed/failed/skipped counts>
After:    <command> -> <counts>; regressions: <none | list>
| Criterion | Test (file::name) | Level | Result |
Isolation tests: <names, result>
Authorisation matrix rows covered: <roles x actions>
E2E: <specs, projects, console clean yes/no, a11y result>
Evals (if run): <suite, pass rates per category, p95>
Not verified: <check, reason, how to run it>
Flaky or quarantined: <test, evidence, owner, tracker id>
```
