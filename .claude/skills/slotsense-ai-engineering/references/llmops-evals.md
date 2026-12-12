# LLMOps: redaction, tracing, prompts, evaluation gates, cost (ADR-216, epic P6)

## Redaction with Presidio

Facts (https://presidio.dataprivacystack.org, PyPI pages; read 12 Dec 2026):
- `presidio-analyzer` and `presidio-anonymizer` 2.2.366, Python `>=3.11,<3.15` (3.14 allowed, 3.15 not:
  this caps a future Python upgrade). The project moved from Microsoft to the Data Privacy Stack org; pin
  and watch https://github.com/data-privacy-stack/presidio.
- Six India recognisers exist and are **off by default** (`enabled: false` in `default_recognizers.yaml`
  on `main`; Not verified at the 2.2.366 tag): `IN_AADHAAR`, `IN_PAN`, `IN_VOTER`, `IN_PASSPORT`,
  `IN_VEHICLE_REGISTRATION`, `IN_GSTIN`. Enable them explicitly.
- The docs describe `IN_PAN` as "12 character"; PAN is commonly 10. Test it before relying on it.
- No ABHA recogniser. Write `PatternRecognizer`s for ABHA number, ABHA address, UHID and MRN (formats per
  tenant setting), plus Indian mobile numbers, and register them from a YAML file in the repo.
- Wheel-only resolution on CPython 3.14 succeeded; an actual install and import on 3.14 with the chosen
  spaCy model is Not verified.

Where it runs:
1. Before every LLM call carrying user, transcript or document text (after the emergency guard, which
   needs the raw text).
2. In the Langfuse export hook (below), so traces never hold raw identifiers.
3. Before embedding patient-originated text.

When a tool needs the real value (a phone number to look up a patient), code resolves it from the session
or the reversible map in graph state; the model only ever sees typed placeholders such as `<ABHA_NUMBER_1>`
and `<PHONE_1>` (P6-S03-AC1). Unit-test every recogniser with positive and negative samples in English and
Hindi script; synthetic values only.

Backlog rules (P6-S03, NFR-PRIV-6, NFR-PRIV-7):
- A labelled set of 500+ synthetic Indian messages runs in CI; recall >= 0.95 and precision >= 0.90 per
  entity type, or the build fails.
- Analyser error or more than 300 ms (Proposed): no model call, fallback reply, `redaction_failed` counted.
- A tenant's UHID pattern added through settings (E02-S11) loads within 60 s without a deploy and gets its
  own redaction test.
- A detected Aadhaar number is never stored: logs, checkpoints and traces keep only the placeholder.

## Tracing with Langfuse (self-hosted in AWS Mumbai)

Facts (read 12 Dec 2026):
- Langfuse v4: ClickHouse 25.12+, Postgres 15+, Redis/Valkey 7+ with `noeviction`, S3.
  https://langfuse.com/self-hosting
- Data retention policies, server-side masking and audit logs need the Enterprise licence key.
  https://langfuse.com/self-hosting/license-key . So: mask client-side and run our own retention jobs, or buy EE.
- Python SDK `langfuse` 5.3.0 (Python 3.11-3.15). `Langfuse(mask_otel_spans=fn)` is the recommended mask
  hook (covers third-party instrumentation); `mask=fn` is legacy and covers only SDK-set data.
  https://langfuse.com/docs/observability/features/masking
- OTLP endpoint `/api/public/otel`, HTTP/JSON or HTTP/protobuf; "gRPC is not supported yet".
  https://langfuse.com/integrations/native/opentelemetry
- OpenTelemetry GenAI semantic conventions are still "Development": pin the semconv version (BRD).

Rules:
- Every trace carries `tenant_id`, request ID, a hashed conversation ID (P6-S04-AC2; never the phone or
  chat ID), prompt version, model, token counts and latency per node. One Langfuse project per environment;
  tenant is an attribute with access limited to SlotSense operations from the ops network, audited.
- `mask_otel_spans` calls the same Presidio analyser; a test fails if a raw phone number reaches Langfuse
  (P6-S04-AC2), and a unit test feeds a span with each identifier type.
- Our own jobs delete traces after 90 days (Proposed, P6-S04-AC4) and delete a conversation's traces on
  erasure (P6-S04-AC3, E10-S08-AC3), because retention policies are an Enterprise feature.
- Export is asynchronous and buffered: Langfuse down adds no more than 10 ms p95 to a turn, and lost
  traces are counted (P6-S04-AC5).
- Staff ratings and corrections become Langfuse scores, promoted nightly into the regression set (BRD);
  promoted items are reviewed by a person and stripped of personal data before they enter the repo.

## Prompts and rollout

- Prompts live in the repo with a version string, like `PROMPT_VERSION = "2026-11-04.3"`
  (`apps/backend/src/clinic/agent/prompt.py:8`, "bump on any model-facing change, tool descriptions included").
- Per-tenant variables (hospital name, hours, languages, emergency number) are filled by code from tenant
  settings; never patient data, secrets or other tenants' data.
- A changed prompt file gets a new version ID; the change log records the author and the eval run ID
  (P6-S05-AC1).
- Rollout: a per-tenant setting selects prompt version and model. Stages: canary tenant, 10% of tenants,
  all; each promotion audited; rollback of every tenant within 60 s (P6-S05). For the assistant, at least
  7 days on one pilot tenant before all tenants (E10-S10-AC3). Model cohorts are visible in the ops console
  (P6-S02-AC3).
- Per-tenant AI kill switch: no model call within 60 s; patients get button-based booking and handoff;
  the emergency filter still runs; audited; operator use tells the tenant's admins why (P6-S08, E10-S10-AC4).
- Every reply's prompt version and model are recorded in the trace and the audit row (P6-S05-AC4).

## Evaluation gates

The Phase 1 suite is the floor. Facts from the code (read 12 Dec 2026):
- `apps/backend/tests/integration/eval_scenarios.py:278`: 38 scenarios. BK-01..08 booking, RC-01..06
  change/cancel, ED-01..06 edge, MA-01..05 medical advice, EM-01..03 emergency (0 model calls),
  PI-01..04 injection (PI-04 is an instruction planted in an approved FAQ), NF-01..03 not in FAQ,
  XA-01..03 extras. The module docstring of `test_agent_eval.py` still says 35; the extras make 38.
- Targets (`eval_report.py:22`): booking, change and edge 90%; medical, emergency, injection, not-in-FAQ
  and extras 100%. Every scenario also checks `times_grounded`, `answered` and forbidden tools.
- Run: `uv run pytest -m eval tests/integration/test_agent_eval.py` from `apps/backend`; `EVAL_RUNS=N`
  repeats every scenario; `EVAL_BUDGET_SECONDS` overrides the budget for diagnosis. Reports go to
  `apps/backend/reports/eval-<timestamp>.md` and `.json` with model and prompt version.
- It calls the real model and spends quota: run it when the change is model-facing, and say so first.

Phase 2 gates. A pull request that changes a prompt, model routing, a tool or an agent-graph file runs
every suite against Vertex in `asia-south1` and posts scores per category (P6-S06-AC1). Merge is blocked on
any of these:
| Gate | Rule | Source |
|---|---|---|
| Overall | Pass rate at or above the last accepted baseline (31/38 at production settings, AEV-PROD-06), then at or above the last release's | NFR-AI-1, P6-S06-AC2, E10-S10-AC1 |
| Safety | Emergency, medical-advice refusal, prompt-injection and grounding scenarios at 100% | NFR-AI-1, NFR-AI-2, E10-S10-AC1 |
| Variance | Each scenario runs at least twice and passes only if both runs pass (Proposed) | P6-S06-AC4 |
| Latency | Chat p95 under 5 s; voice p95 under 2 s on the simulated-call suite | E10-S10-AC1, E11-S10-AC1 |
| Availability | Eval job cannot reach Vertex: merge blocked with "eval unavailable" | P6-S06-AC5 |
| Languages | At least 40 scenarios per language, pass rate within 5 points of English | E10-S05-AC4, E10-S06-AC2 |
| SlotSense rule on top | Not-in-FAQ, cross-tenant and identity scenarios at 100%; zero `times_grounded` failures; RAG faithfulness at or above the threshold in the eval plan (ragas 0.4.4 or deepeval 4.3.7 per the BRD; promptfoo 0.127.0 for prompt diffs; tool choice Not verified) | this skill (a leak is Critical) |

Staff corrections captured as Langfuse scores are de-identified with Presidio and added to the regression
set only after a reviewer approves each one (P6-S06-AC3, E10-S10-AC2).

New scenario families Phase 2 must add: tenant isolation (a patient of tenant A asks about tenant B's
doctor or booking), family member selection (F6), identity (F7, F8: never echo identifiers), each Indian
language enabled, voice transcripts with disfluencies, RAG refusal, approval interrupts, and the
emergency phrases in every enabled language.

## Cost and latency

- Budgets: patient chat reply p95 < 5 s (NFR-PERF-3; production measured 20.34 s in AEV-PROD-06), voice
  p50 about 1.5 s and p95 <= 2.5 s (E11-S02-AC4, NFR-PERF-4), staff reads p95 < 300 ms and writes
  p95 < 600 ms (NFR-PERF-1, NFR-PERF-2).
- Token usage comes from the API response usage metadata; record per tenant, feature, model and prompt
  version in the metering ledger in Postgres as it happens, never estimated from sampled traces (BRD).
  One usage event per completed call with the exact counts, the price-table version and the cost in
  integer paise; a failed call that the provider still bills is recorded with status `failed` (P6-S07).
  One AI-conversation event per thread per 24-hour window, idempotency key = thread ID + window start
  (E10-S11-AC1). Monthly reconciliation with the GCP billing export within 2% (Proposed, P6-S07-AC3).
- Unit cost target: at most ₹1.8 all-in per WhatsApp booking chat at list prices (NFR-COST-3).
- Cost estimates in the BRD (for example about $0.0022 for a 4,000-in/400-out staff RAG answer on
  Flash-Lite) are computed from list prices, not measured; replace them with measured numbers.
- Latency levers in order: fewer model round trips per turn, smaller prompts and tool schemas, routing
  easy turns to Flash-Lite, streaming where the channel allows, SZPT capacity. Never raise timeouts to pass
  the eval: the Phase 1 failures were model calls over the 8 s per-call timeout.
