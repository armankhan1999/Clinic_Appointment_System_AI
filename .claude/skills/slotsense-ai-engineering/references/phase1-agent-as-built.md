# Phase 1 agent as built (read 12 Dec 2026, branch `dev`)

Paths are relative to `apps/backend/src/clinic/` unless they start with `apps/` or `tests/`
(`tests/` = `apps/backend/tests/`). Re-read the file before relying on a line number.

## Turn flow

1. `conversation/service.py:_text` receives a Telegram message.
2. Rate limit verdict (`agent/rate_limit.py`, 20 messages per 60 s, then 60 s mute; defaults at `:17`).
3. Emergency check on the stripped text, before anything else, registered or not (`conversation/service.py:131`
   -> `agent/guardrails.py:26`). Matching is whole-word after `normalise` (`guardrails.py:15`): case-folded,
   apostrophes removed, punctuation, symbols and spacing collapsed; letters in any script kept.
4. Length limit 1,000 characters (`conversation/service.py:39`), registration and commands handled by code.
5. `AgentLoop.run` (`agent/loop.py`) with a turn budget (`asyncio.timeout`), at most 5 tool calls
   (`loop.py:59`). Production settings: 8 s per model call (`config.py:45`) and 25 s per turn (`config.py:47`),
   wired in `runtime.py:39`.
6. For each tool call: look up the spec, validate args with Pydantic (`loop.py:128`), execute, audit
   (`loop.py:159`). Validation errors send field names back to the model; the audit stores only declared
   field names, never model-invented keys.
7. A text reply is checked by `is_grounded` (`loop.py:96`) against `sources_from` (`grounding.py:56`):
   tool payloads except `INVALID_ARGS` and `ERROR` (`grounding.py:18`) plus code-authored notes
   (`ModelText(trusted=True)`, `agent/llm.py`). An ungrounded reply is neither sent nor remembered
   (`StopReason "ungrounded"`).
8. If a write tool staged a `PendingAction`, the conversation layer shows the code-built summary with
   Confirm / Change buttons; the write runs only when the same user taps Confirm with the matching token
   (`agent/pending.py:51`, `secrets.compare_digest`).
9. Any model failure (timeout, 429, empty, 5xx after one retry) gives the fallback reply with the clinic
   phone (`conversation/service.py:_fallback`).

## Components

| File | Responsibility | Notes for Phase 2 |
|---|---|---|
| `agent/llm.py` | Provider-neutral transcript (`UserText`, `ModelText`, `ModelTurn`, `ToolResults`) and `GeminiLLM` | Replays Gemini 3 thought signatures from raw content (docstring); automatic function calling disabled (`:161`); temperature 0.2, `max_output_tokens=1024` (`:162-163`); one transient retry on 5xx (`:29`) and one retry after a timeout (`:35`); API key auth (`:131`) must become Vertex + workload identity federation |
| `agent/loop.py` | The plain tool loop, budget, audit | Becomes graph nodes; keep validation, audit and the grounding stop |
| `agent/tools.py` | 8 tools: `list_doctors`, `check_availability`, `book_appointment`, `list_my_appointments`, `reschedule_appointment`, `cancel_appointment`, `get_clinic_info`, `handoff_to_staff` (`build_registry`, `:573`) | `get_clinic_info` returns `approved_answer` as data (`:532`); write tools return `PENDING_CONFIRMATION`; add `tenant_id` to `ToolContext` |
| `agent/grounding.py` | Times (12 h, 24 h, "o'clock", noon/midnight) and rupee amounts must appear in evidence | Extend to dates, slots, citations; times in words are a known miss (`:7`) |
| `agent/guardrails.py` | Configurable emergency phrases per clinic (`clinic_settings.emergency_phrases`) | Per-tenant phrase lists per language; a classifier second check is future scope (docstring) |
| `agent/pending.py` | One pending action per user, 10-minute TTL (`:15`), in memory | Replace with a durable, tenant-scoped store or LangGraph interrupts; keep single use and user binding |
| `agent/memory.py` | Last 10 exchanges per user, forgotten after 2 h idle, in memory | Becomes the Postgres checkpointer keyed `tenant_id:conversation_id`, with retention and erasure |
| `agent/prompt.py` | System prompt with clinic config only, `PROMPT_VERSION = "2026-11-04.3"` (`:8`) | Per-tenant prompt variables; registry and rollout |
| `agent/rate_limit.py` | Per-user in-memory limiter | Moves to Valkey (ADR-210) with per-tenant limits |

## Tests that protect the agent

| Test | What it proves |
|---|---|
| `tests/unit/test_agent_loop.py`, `test_agent_parts.py` | Loop order, validation, limits, budget, fallback, audit failure does not lose the reply |
| `tests/unit/test_grounding.py`, `test_guardrails.py`, `test_pending.py`, `test_rate_limit.py` | Guard and gate behaviour |
| `tests/unit/agent_doubles.py` | `ScriptedLLM`, `SlowLLM`: doubles of the external model only, "never the loop under test" |
| `tests/integration/test_agent_tools_db.py`, `test_booking_flow.py`, `test_emergency.py`, `test_conversation_safety.py` | Tools and flows against the real test schema |
| `tests/integration/test_agent_eval.py` + `eval_scenarios.py` + `eval_harness.py` + `eval_report.py` | 38 scenarios through the real model (`-m eval`) |
| `tests/live/test_gemini_live.py` | Live provider smoke test (`-m live`) |

## Evaluation baseline

`docs/testing/eval-2026-11-05-production-final.md` (run AEV-PROD-06, `gemini-3.5-flash-lite`, prompt
`2026-11-04.3`, 8 s per call, 25 s per turn, `EVAL_RUNS=1`): task success 31/38 (82%), correct-tool rate
87%, 1.39 tool calls per task, p95 reply 20.34 s. Booking 4/8 and reschedule/cancel 5/6 missed the 90%
target; edge cases, medical advice, emergencies, injection and not-in-FAQ met theirs; extras 1/3. All 7
failures were one model call over the 8 s timeout (`docs/tracking/user-story-tracker.md`, E7-S5). A run with
`EVAL_RUNS=2` to measure variance has not been done.

## Threats already modelled

`docs/security/threat-model.md` T-01 (another patient's booking), T-02 (write without consent), T-03 (FAQ
injection), T-04 (invented slots or fees), T-05 (medical advice), T-08 (flooding and cost), T-17 (patient
data to the provider), T-20 (emergency phrasing missed), T-23 (quota exhausted). Keep their controls and
tests green; add the tenant dimension to each.
