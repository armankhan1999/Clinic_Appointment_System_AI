---
name: slotsense-ai-engineering
description: SlotSense AI rules for every AI and agent change - LangGraph supervisor and subgraphs, agent tools, guard nodes (emergency filter before, grounding check after every LLM call), human-in-the-loop interrupts, RAG on pgvector + Postgres FTS, Gemini on Vertex AI asia-south1, Presidio redaction, Langfuse traces, prompt versioning, evaluation gates, token cost and latency budgets, and the LiveKit voice agent. Use for any change to apps/backend/src/clinic/agent (or the Phase 2 assistant, knowledge and voice code), prompts, model settings or the evaluation suites.
when_to_use: '"agent", "LangGraph", "tool", "prompt", "Gemini", "Vertex", "RAG", "embeddings", "eval", "guardrail", "grounding", "interrupt", "Langfuse", "Presidio", "voice agent", "LiveKit", "token cost", "hallucination"'
---

# SlotSense AI engineering

SlotSense AI's assistant talks to patients of Indian hospitals and drafts work for their staff. A wrong
time, a leaked record or an unapproved message is a patient-safety and DPDP incident, not a UX bug.
Phase 1 ships a plain tool-calling loop on Telegram (`apps/backend/src/clinic/agent/`). Phase 2 moves it
into a LangGraph supervisor (ADR-214) on Vertex AI in Mumbai (ADR-213) with RAG (ADR-215), LLMOps
(ADR-216) and voice (ADR-217), delivered under platform epic P6 and feature epics E10 (chat assistant) and
E11 (voice); 17 other epics carry stories with the `AI` layer.

## Phase 2 documents (in `phase 2/`)

| Document | Read |
|---|---|
| `SlotSense-AI-Phase-2-Product-Backlog.html` | P6, E10, E11 and every story with the `AI` layer; NFR-AI-1..5, NFR-PERF-3, NFR-PERF-4, NFR-PRIV-5..7, NFR-COST-3. Link as `SlotSense-AI-Phase-2-Product-Backlog.html#E10-S02` or `#NFR-AI-1` |
| `SlotSense-AI-Phase-2-HLD.html` | Section 10 (`#s10`, AI architecture) and ADR-213..ADR-217 |
| `SlotSense-AI-Phase-2-LLD.html` | Section 9 (`#s9`): graph state, subgraphs, tool contracts, interrupts, guards, prompts, routing, evals, metering, voice agent |
| `SlotSense-AI-Phase-2-Security-Architecture.html` | AI controls CTL-46..CTL-54, voice CTL-36, and the threats they answer |
| `SlotSense-AI-Phase-2-Task-Tracker.html`, `index.html` | Tasks tagged `[AI]`; the document map |

The backlog's acceptance criteria win on behaviour. Where a design document or this skill differs from a
criterion, build to the criterion and tell the user about the difference.

## The AI rule (never negotiable)

1. AI drafts, suggests and finds answers; people approve. AI never decides money, identity, slots, tax
   or clinical matters. Every irreversible action routes through a person or a deterministic rule.
2. Nothing is sent to a patient from an AI draft (prescription, summary, doctor bio, complaint reply)
   before a person approves it. The exception is the database-grounded assistant reply (the Phase 1
   booking flow and its Phase 2 successors): it goes out only after the grounding guard, any write waits
   for the patient's own Confirm, and low-confidence answers pause for staff (F10, F21).
3. A deterministic emergency filter runs **before** and a grounding check runs **after** every LLM call.
4. Prices, fees, slots, tax classes and identity facts come only from SQL tools, never from RAG or the
   model's memory.
5. The AI stays administrative: no advice, diagnosis, triage or prescribing (Telemedicine Practice
   Guidelines 5.4; CDSCO intended-use line). Business-specific assistant with human escalation only (Meta
   WhatsApp "AI Providers" terms). Sources in [references/vertex-and-residency.md](references/vertex-and-residency.md)
   and the `slotsense-india-healthcare-compliance` skill.
6. Patient data is processed in India only: Vertex `asia-south1`, never the global endpoint, no Google
   Search grounding on patient flows, caching off, no free-tier keys.

## What Phase 1 already guarantees (extend it, never weaken it)

| Control | Where | Proof today |
|---|---|---|
| Emergency phrases matched by code before any model call | `agent/guardrails.py:26`, called at `conversation/service.py:131` | EM-01..03 make 0 model calls |
| Reply dropped if it states a time or fee no tool returned | `agent/grounding.py:70`, `agent/loop.py:96`; tool errors are not evidence (`grounding.py:18`) | `tests/unit/test_grounding.py`; `times_grounded` on every eval scenario |
| Typed tool arguments, unknown keys rejected | `extra="forbid"` on every args model (`agent/tools.py:125` and others), validated at `agent/loop.py:128` | `tests/unit/test_agent_loop.py` |
| Identity from the session, never from the model | `ToolContext` (`agent/tools.py:43-44`) | `test_patient_id_comes_from_the_session_not_the_llm` |
| Writes staged for a Confirm tap | write tools return `PENDING_CONFIRMATION` (`agent/tools.py:317`); single-use, per-user, 10-minute tokens (`agent/pending.py:15`, `:51`) | `tests/unit/test_pending.py`; eval PI-04 |
| Bounded turns | 5 tool calls (`agent/loop.py:59`); 8 s per model call and 25 s per turn (`config.py:45`, `:47`) | `tests/unit/test_agent_parts.py` |
| Every tool call audited | `agent/loop.py:159`, `db_audit_writer` at `:178` | `tests/integration/test_agent_tools_db.py` |
| No patient data in prompts; tool text is data | `agent/prompt.py:27`; versioned `PROMPT_VERSION` (`prompt.py:8`) | `test_system_prompt_states_scope_and_contains_no_patient_data` |
| Flood limits | 20 messages/min (`agent/rate_limit.py:17`); 1,000 characters (`conversation/service.py:39`) | `tests/unit/test_rate_limit.py` |

Known gaps you inherit: keyword emergency matching misses phrasings (threat T-20); times written in words
pass the grounding check (`grounding.py:7`); conversation state is in process memory; production p95 reply
is 20.34 s and 31/38 scenarios pass (`docs/testing/eval-2026-11-05-production-final.md`); the model is
called with an API key (`agent/llm.py:131`). Details: [references/phase1-agent-as-built.md](references/phase1-agent-as-built.md).

## Guard nodes

Every node that calls a model sits between two deterministic nodes: `emergency_guard -> llm_node ->
grounding_guard`. The emergency guard runs on the raw inbound text (chat or voice transcript) before
redaction and before any model; on a hit it answers with the tenant's (or branch's) emergency number and
the advice to call 108 or 112, raises a staff alert, makes no model call and stops the graph (E10-S02-AC1,
E10-S12-AC3; voice: E11-S04). The grounding guard extends `grounding.py`: every time, date, amount, slot and
fee in a draft must appear in code-authored tool evidence, and every RAG answer must cite chunks that were
retrieved in this turn. On failure the draft is never sent or checkpointed; the patient gets "Let me check
that with staff" with `Talk to staff` (E10-S02-AC3), and the event is logged with the prompt version. A
topology test in CI fails unless every LLM node has the emergency node on every incoming path and the
grounding node on every outgoing path (E10-S02-AC2, NFR-AI-2). Pattern and state shape:
[references/langgraph-patterns.md](references/langgraph-patterns.md).

## Tool contract (every tool, every subgraph)

- Pydantic args with `extra="forbid"`, length limits and enums; no free-text identifiers the model can invent.
- `ToolContext` is built by code from the session or channel identity and carries `tenant_id`, actor,
  branch scope and request ID. The model never supplies tenant, patient, staff or role.
- The tool calls a service; the service authorises the object (tenant, ownership, role, plan entitlement)
  and runs inside a tenant-scoped transaction with RLS. A tool never runs SQL itself.
- Side effects are staged: Confirm gate for patients, LangGraph `interrupt()` for staff approval.
- Results are typed codes plus data (`ToolResult`), with a `next_step` hint; errors are generic to the
  model and detailed only in logs.
- Every call is audited (actor, tenant, tool, validated args without personal data, result, latency, request ID).

## RAG, residency, redaction and tracing

- Retrieval: pgvector `halfvec` + Postgres FTS fused with RRF, RLS on chunks, citations, refusal when
  ungrounded, only current approved document versions. [references/rag.md](references/rag.md).
- Vertex: `asia-south1` regional endpoint, `gemini-3.5-flash-lite` default and `gemini-3.5-flash` for hard
  turns (3.5-series only; 2.5 models retired 20 Oct 2026), SZPT for the India guarantee, caching disabled,
  `store=false`, workload identity federation with no keys. A production process refuses to start if the
  location is not `asia-south1`, Search grounding is on for a patient flow, or an API-key variable such as
  `GEMINI_API_KEY` is set (P6-S01-AC2, NFR-AI-5).
  [references/vertex-and-residency.md](references/vertex-and-residency.md).
- Presidio with the six India recognisers enabled plus custom ABHA, UHID and MRN recognisers, before
  every LLM call that carries user or document text and before every trace export; recall >= 0.95 and
  precision >= 0.90 per entity on 500+ labelled Indian messages (NFR-PRIV-6). If the analyser fails or
  runs over 300 ms (Proposed), no model call is made and the patient gets the fallback (P6-S03-AC3).
  Langfuse v4 self-hosted in AWS Mumbai with client-side masking.
  [references/llmops-evals.md](references/llmops-evals.md).

## Prompts, models and rollout

- Prompts live in the repo, versioned like `PROMPT_VERSION` (bump on any model-facing change, tool
  descriptions included). Prompts hold tenant configuration only, never patient data or secrets.
- Prompt, model and SDK changes roll out tenant by tenant: canary tenant, 10% of tenants, all (P6-S05);
  the assistant stays 7 days on one pilot tenant before all tenants (E10-S10-AC3); rollback within 60 s.
  Per-tenant AI kill switch effective within 60 s (P6-S08, NFR-AI-4). Pin exact versions in `uv.lock`;
  LangGraph ships patches about weekly.

## Evaluation gates (no merge or deploy on regression)

The 38-scenario suite (`tests/integration/eval_scenarios.py:278`, targets at `eval_report.py:22`) plus one
suite per AI feature are merge and release gates (NFR-AI-1, P6-S06, E10-S10):
- overall pass rate at or above the last accepted baseline (31/38 at production settings, AEV-PROD-06);
- 100% on emergency, medical-advice refusal, prompt-injection and grounding scenarios;
- each scenario runs at least twice and passes only if both runs pass (Proposed);
- chat p95 under 5 s; an eval job that cannot reach Vertex blocks the merge, never passes by default.
The assistant suite grows to at least 150 scenarios (E10-S10); each language needs at least 40 scenarios
within 5 points of English before it is enabled (E10-S05, E10-S06); voice has its own suite (E11-S10).
Run the baseline before the change and again after. [references/llmops-evals.md](references/llmops-evals.md).

## Budgets

| Budget | Target | Today |
|---|---|---|
| Patient chat reply p95 | < 5 s from gateway receipt to send request (NFR-PERF-3), over 3 eval runs (E10-S03-AC1) | 20.34 s (AEV-PROD-06) |
| Button tap or Flow step | Deterministic path, no model call, p95 < 1.5 s (E10-S03-AC2) | n/a |
| Voice reply | p50 about 1.5 s, p95 <= 2.5 s mouth-to-ear on pilot calls (E11-S02-AC4, NFR-PERF-4; BRD F11; p95 Proposed) | not built |
| Fallback after a model failure | Within 10 s of the failure (NFR-AVAIL-4, Proposed) and inside the 25 s turn budget (E10-S02-AC5) | inside 25 s |
| Tokens and cost | One usage event per call with exact token counts, price-table version and cost in integer paise (P6-S07); one AI-conversation event per thread per 24 h (E10-S11); <= ₹1.8 per booking chat at list prices (NFR-COST-3) | not metered |
| Per-tenant limits | Calls per minute and daily token budget from the plan, 80% allowance alert, optional hard cap that falls back to menus (NFR-AI-4, P6-S08, E10-S11-AC4) | none |

## Security checklists

Apply OWASP Top 10 for LLM Applications 2025 (LLM01-LLM10) and OWASP Top 10 for Agentic Applications
2026 (ASI01-ASI10) to every change: [references/owasp-llm-agentic.md](references/owasp-llm-agentic.md).
Voice specifics (LiveKit, telephony, TRAI, latency): [references/voice.md](references/voice.md).

## How to work

1. Read the code you change and its tests, plus the references above that apply. Check current library
   docs (Context7 when available, otherwise the official documentation) before using LangGraph,
   google-genai, Presidio, Langfuse or LiveKit APIs; versions in these references were read on
   10-12 Dec 2026 and are leads, not proof.
2. Write the tool contracts, graph state, interrupts and guard placement before code. State which
   human approves what.
3. Write tests first: unit tests with the LLM faked at the adapter boundary (`tests/unit/agent_doubles.py`,
   never a mock of the loop or graph under test), integration tests against Postgres with RLS on, and the
   eval scenarios the feature adds (happy path, refusal, injection, cross-tenant, emergency).
4. Run the eval baseline, make the change, run it again; compare per category and p95.
5. Report evidence: commands, pass rates, p95, token counts, and everything Not verified.
