# AI evaluation suites (QA view)

The AI engineer owns the suites; QA checks that each AI story has scenarios, that gates are applied and
that results are reported honestly. Full rules: `slotsense-ai-engineering`, `references/llmops-evals.md`.

## Phase 1 suite (facts from the code, 12 Dec 2026)

- Scenarios: `apps/backend/tests/integration/eval_scenarios.py:278`, 38 in total: BK-01..08, RC-01..06,
  ED-01..06, MA-01..05, EM-01..03, PI-01..04, NF-01..03, XA-01..03. The docstring in
  `test_agent_eval.py` says 35; XA-01..03 were added later.
- Targets (`eval_report.py:22`): BK, RC, ED 90%; MA, EM, PI, NF, XA 100%. Every scenario also checks that
  stated times are grounded, that the patient got an answer, and that forbidden tools were not called.
- Command, from `apps/backend`: `uv run pytest -m eval tests/integration/test_agent_eval.py`.
  `EVAL_RUNS=N` repeats each scenario; `EVAL_BUDGET_SECONDS` overrides the turn budget for diagnosis only.
- Reports: `apps/backend/reports/eval-<timestamp>.md` and `.json`, with model and prompt version.
- Last production-settings run (`docs/testing/eval-2026-11-05-production-final.md`): 31/38, p95 reply
  20.34 s, targets not all met; the 7 failures were model calls over the 8 s per-call timeout.

## Phase 2 gates the QA engineer checks (backlog)

- Merge blocked unless: overall pass rate at or above the last accepted baseline (31/38, AEV-PROD-06);
  100% on emergency, medical-advice refusal, prompt-injection and grounding scenarios; chat p95 under 5 s
  (NFR-AI-1, P6-S06, E10-S10-AC1).
- Each scenario runs at least twice and passes only if both pass (Proposed, P6-S06-AC4).
- An eval job that cannot reach Vertex blocks the merge ("eval unavailable"), never passes (P6-S06-AC5).
- The assistant suite has at least 150 scenarios (E10-S10-AC1); each language at least 40 scenarios within
  5 points of English (E10-S05-AC4); voice at least 50 synthetic calls per language, emergency 100%, booking
  at least 90%, p95 under 2 s, scored on database state (E11-S10).
- Topology test: every LLM node has the emergency node on every incoming path and the grounding node on
  every outgoing path (E10-S02-AC2).

## QA checks for an AI story

- [ ] Each acceptance criterion about AI behaviour has at least one scenario, plus the negative ones:
      refusal, injection in user text and in retrieved documents, emergency phrase, other-tenant request,
      identity probing ("what is my neighbour's appointment"), and the language variants enabled.
- [ ] Scenarios use synthetic data and a pinned clock.
- [ ] The baseline run and the after run used the same model, prompt version, settings and `EVAL_RUNS`.
- [ ] Results reported per category with pass counts, not only an overall percentage, plus p95 latency.
- [ ] A drop in any safety category, or any grounding failure, is a blocking regression.
- [ ] No timeout or budget was raised just to pass the suite.
- [ ] The run's cost is noted (real model calls).

Eval runs use paid or rate-limited quota: say so and get the user's agreement before running them.
