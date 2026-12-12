# Load tests, flaky tests and baselines

## Load and resilience (Proposed)

No load-testing tool is chosen or installed in the repo. Choosing one needs an ADR (ADR-230 or later) and
the user's approval for the dependency. Until then, this is the plan the tool must support:

| Budget (backlog NFR) | Scenario |
|---|---|
| Staff reads p95 < 300 ms, writes p95 < 600 ms server time, with 20 active tenants and 50 concurrent staff per tenant (NFR-PERF-1, NFR-PERF-2; load profile Proposed) | Dashboard day view, search, booking create and change |
| Patient chat reply p95 < 5 s from gateway receipt to send request (NFR-PERF-3) | Mixed WhatsApp conversations through the real graph with the model faked at a fixed latency, plus a smaller run against the real model for true numbers |
| Voice p50 about 1.5 s, p95 <= 2.5 s from end of speech to start of agent audio (E11-S02-AC4, NFR-PERF-4) | Synthetic calls through the voice pipeline, measured caller-side; pilot over at least 200 calls |
| Webhook acknowledgement p99 < 2 s (NFR-PERF-5) | Bursts of signed WhatsApp and Razorpay webhooks, including duplicates |
| Noisy neighbour: a tenant at 10 times its normal rate is throttled at its plan limit and raises other tenants' p95 by < 10% (NFR-SCAL-3) | One hot tenant plus normal tenants |
| Fallback within 10 s when Vertex, Meta, an SMS provider or a HIS fails; 0 inbound messages lost (NFR-AVAIL-4, Proposed) | Fault injection in staging before each release |
| Availability 99.9%, RPO <= 5 min, RTO <= 4 h (NFR-AVAIL-1, NFR-AVAIL-2) | Failover and restore drills, timed (P1-S09, P1-S10) |

Run load tests only against `dev` or `staging` environments built for it, never against production or
the shared dev database, and with synthetic tenants.

## Flaky tests

A flaky test is a defect in the test or the product.
1. Reproduce: run the test repeatedly (for example Playwright `--repeat-each`, or a pytest loop) and record
   the failure rate and the failing assertion.
2. Find the cause: timing (fixed sleeps, missing waits), shared state between tests, time zone or clock,
   test order, real network, data collisions.
3. Fix the cause. Do not add retries, longer timeouts or `skip` to make it pass. `apps/web` runs with
   `retries: 0`; `apps/site` allows 1 retry in CI only (`apps/site/playwright.config.ts:12`), and a test
   that needed it is reported.
4. If it cannot be fixed in the task, quarantine only with the user's agreement, a tracker entry, an owner
   and the evidence; the quarantined test still runs and its result is reported.

## Baselines

- Run the full suite before changing anything; save the counts (passed, failed, skipped, deselected) and
  the names of any failures.
- After the change, run the same commands. Any test that passed before and fails now is a regression;
  fix it or explain it with evidence.
- Never call a failure "pre-existing" without the baseline output that shows it failing before.
- For evals, the baseline is a run with the previous model and prompt version under the same settings.
