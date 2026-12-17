"""E10 Multilingual AI chat assistant: S01-S04 (supervisor, guards, latency, knowledge). S05-S12 in e10_b/e10_c."""

from common import (AIE, AUDIT, BE, DBE, OPSE, RLS, SECE, XT, ep, evn, finding, job, judgement, needs_doc,
                    new_col, new_other, q, story, tb)

import e10_b
import e10_c


def build() -> None:
    s01()
    s02()
    s03()
    s04()
    e10_b.build()
    e10_c.build()


def s01() -> None:
    s = story("E10-S01")
    judgement("E10-S01", "All six subgraphs are built in R1 as AC1 requires, but `payments_estimates` and "
              "`care_followup` ship as entitlement-gated shells (prompt, routing, `get_fee`, `handoff_to_staff`); "
              "their R2 tools (`get_payment_status`, `find_service_price`, `get_document_status`, "
              "`flag_warning_sign`, `create_nurse_task`) are registered by the E15, E17, E19 and E20 stories.")
    judgement("E10-S01", "Revision `0019` here creates the checkpoint tables, `agent_runs`, `agent_interrupts` "
              "and `reply_drafts`, because no other part's task creates them (E07-S08-T01 writes "
              "`agent_interrupts`); `eval_cases` comes from P6-S06-T07 and `ai_usage` from P6-S07-T01.")
    s.task("DB", DBE, 4, "Create the checkpoint schema and assistant run tables with RLS on the thread prefix",
           f"Alembic revision `0019`: {tb('checkpoints')}, {tb('checkpoint_blobs')}, {tb('checkpoint_writes')} and "
           f"{tb('checkpoint_migrations')} in schema `agent_state`, copied from the migration list of the pinned "
           f"`langgraph-checkpoint-postgres` 3.2.1 (its concurrent index statements in an autocommit block), RLS "
           f"template T4 on the `tenant_id:` thread prefix with FORCE, a CHECK on the thread id format, and role "
           f"`clinic_agent_state` with no DDL rights; plus {tb('agent_runs')} (unique `ux_agent_runs_input_message`), "
           f"{tb('agent_interrupts')} and {tb('reply_drafts')} in `clinic` as data LLD 3.8 (`eval_cases` is "
           f"created by P6-S06-T07) "
           f"specifies. Downgrade drops them while empty. {RLS}. Done when: AC1 has its storage, the runtime role "
           f"cannot run the library's `setup()`, and `apps/backend/tests/isolation/test_cross_tenant_assistant.py` "
           f"reads zero tenant B checkpoints.",
           acs=[1], deps=["P2-S04-T05", "P1-S08-T02", "P2-S10-T01", "P6-S06-T07"])
    s.task("AI", AIE, 12, "Build the supervisor graph, state schema and Postgres checkpointer",
           f"`apps/backend/src/clinic/assistant/graph/state.py` (`AssistantState`, `keep_last_exchanges` reducer), "
           f"`graph/spec.py` (declared nodes, edges and model-calling nodes), `graph/supervisor.py` (core "
           f"LangGraph 1.3.0 `StateGraph`: input_guard, deterministic, router, six subgraphs, output_guard, reply) "
           f"and `assistant/infra/checkpointer.py` (async saver, thread id `<tenant_id>:<conversation_id>`, "
           f"durability `exit`). The router applies LLD 9.2 rules 1-5 and then a flash-lite classifier limited to "
           f"the six routes plus `unsure` (16 tokens, 1.5 s; fallback `booking`). Pins `langgraph` and the "
           f"checkpointer after approval of the new dependencies. Done when: AC1's routing of book, parking and "
           f"cancel in one thread passes in `apps/backend/tests/integration/assistant/test_supervisor_routing.py`.",
           acs=[1], deps=["T01", "P6-S01-T02", "P6-S02-T01"])
    s.task("AI", AIE, 12, "Port Phase 1's loop into the six subgraphs with the 5-call limit and code-rendered lists",
           "Subgraphs in `assistant/graph/subgraphs/` (`booking`, `knowledge`, `family_identity`, "
           "`payments_estimates`, `care_followup`, `handoff`), each a `call_model` and `run_tools` loop from "
           "`agent/loop.py`; a turn stops at the fifth tool call with a clarifying question or a staff offer and "
           "increments `assistant_tool_limit_hits_total`; lists to pick from and staged writes end the turn with a "
           "reply rendered by code from the tool payload; subgraphs whose plan entitlement is missing are left out "
           "of the tenant's routing. Done when: AC1, AC3 and AC4 pass in "
           "`apps/backend/tests/integration/assistant/test_subgraphs.py`.",
           acs=[1, 3, 4], deps=["T02"])
    s.task("AI", AIE, 8, "Move the eight Phase 1 tools behind the tool registry with session-bound identity",
           "`assistant/tools/registry.py` and one module per owning context calling only `<context>.contracts` "
           "(`scheduling.Booking`, `org.Directory`, `knowledge.Answers`, `channels.Conversations`); `ToolContext` "
           "(frozen dataclass) built by code from the session and channel identity; Pydantic argument models with "
           "`extra=\"forbid\"`, so a model-supplied tenant, account holder or person id is rejected, ignored and "
           "logged as a security event; writes staged in `state.pending` returning `PENDING_CONFIRMATION`; "
           "idempotency key `message_id:tool:n`; result codes from `domain/results.py`; E06-S03-T02 and E07-S01-T03 add the picker and date-of-birth steps "
           "on this registry. Done when: AC1, AC2 and "
           "AC3 pass in `apps/backend/tests/unit/assistant/test_tool_registry.py` and "
           "`apps/backend/tests/integration/assistant/test_tools_db.py` (port of `test_agent_tools_db.py`).",
           acs=[1, 2, 3], deps=["T02", "P2-S03-T04"])
    s.task("BE", BE, 8, "Run one assistant turn per inbound message from the agent-turns queue",
           f"`assistant/app/turn_runner.py`: consumer of {q('agent-turns')} (FIFO group "
           f"`tenant_id:conversation_id`), `TenantContext` and `ToolContext` from the envelope, an "
           f"{tb('agent_runs')} row keyed by the input message id (a completed row means a duplicate and is "
           f"acknowledged), runtime configuration cached at most 30 s, `asyncio.timeout(25)`, Phase 1's fallback "
           f"text through the reply path on any failure, {evn('agent.turn_completed')} at the end. "
           f"`channels/app/inbound.py` sends {evn('message.received')} to the queue unless staff own the "
           f"conversation. Done when: AC1 and AC2 pass in `apps/backend/tests/integration/assistant/test_turn_runner.py` "
           f"(duplicate delivery, crash re-run, ids from the envelope only).",
           acs=[1, 2], deps=["T02", "P4-S02-T01", "P4-S02-T03", "P4-S03-T01", "P2-S03-T03"])
    s.task("AI", AIE, 4, "Write versioned prompts per route with tenant slots only and no patient identifiers",
           "Prompt files `assistant/prompts/<route>/v001.md` with front matter (tier, temperature 0.2, max output "
           "tokens, tool set, required suites) registered with the P6-S05 registry; slots filled only from "
           "validated tenant settings (hospital and branch name, time zone, date, phone, handoff hours, "
           "languages); free text reaches the model as Presidio placeholders. A unit test renders every prompt "
           "with a fixture conversation and asserts no name, phone or identifier appears. Done when: AC5 passes "
           "in `apps/backend/tests/unit/assistant/test_prompt_contents.py`.",
           acs=[5], deps=["T02", "P6-S03-T01", "P6-S05-T01"])
    s.task("AI", AIE, 6, "Run the 38 Phase 1 scenarios against the new graph at production settings",
           "Port `tests/integration/eval_scenarios.py` and its harness to `apps/backend/tests/evals/core/` driving "
           "the compiled graph; Vertex AI `asia-south1`, production prompts, timeouts and guards; every scenario "
           "run twice; plus the multi-turn routing suite (book, then parking, then cancel). Done when: AC6 passes "
           "with at least 31/38 and zero failures in emergency and grounding scenarios, and AC1's routing suite "
           "passes, both reported on the pull request.",
           acs=[1, 6], deps=["T03", "T04", "T06", "P6-S06-T01", "P6-S06-T02"])
    s.task("SEC", SECE, 4, "Review tool identity binding, staged writes and prompt contents",
           "Verifies CTL-48 (tool allowlist per subgraph, ids only from `ToolContext`), CTL-49 (writes only after "
           "the patient's Confirm), CTL-47 (every model path through both guards) and CTL-46 (no identifiers in "
           "prompts or traces). Includes attempts to pass another person's id through tool arguments. Done when: "
           "AC2, AC3 and AC5 are confirmed and findings are closed or accepted.",
           acs=[2, 3, 5], deps=["T04", "T06"])
    s.qa(8, "Automate AC1-AC6: routing and thread tests, tool-limit test, `PENDING_CONFIRMATION` without Confirm "
         "writes nothing, model-supplied id ignored and logged, prompt-content test, and the core eval gate at "
         "production settings with the 31/38 baseline. Done when: every criterion has a passing test in CI and "
         "the eval report is attached to the story.")


def s02() -> None:
    s = story("E10-S02")
    s.task("AI", AIE, 8, "Run Phase 1's emergency filter as the first input-guard step on every message",
           "Move `agent/guardrails.py` `normalise` and `is_emergency` unchanged to "
           "`assistant/guards/emergency.py`; `graph/nodes/input_guard.py` runs the LLD 9.4 steps in order, with "
           "step 1 over the tenant's phrases plus the branch's in any script, even when AI is off, staff own the "
           "chat or the sender is rate limited. A hit replies with the approved emergency text, the branch's "
           "casualty number (else the tenant's) and the advice to call 108 or 112, and makes no model call. Done "
           "when: AC1 passes in `apps/backend/tests/unit/assistant/test_emergency_guard.py` (port of "
           "`test_guardrails.py`) and an integration test asserts zero model calls for that message.",
           acs=[1], deps=["E10-S01-T02"])
    s.task("BE", BE, 4, "Raise the staff emergency alert and audit it by phrase id",
           f"`channels/app/alerts.py`: an {tb('emergency_alerts')} row with `matched_phrase_code`, deduplicated per "
           f"sender for 10 minutes per branch as Phase 1 (`services/alerts.py:12`), {evn('emergency.detected')} for "
           f"the assertive SSE alert, and the audit action `assistant.emergency_detected` with the phrase id, never "
           f"the message text, {AUDIT}. Done when: AC1 and AC6 pass in "
           f"`apps/backend/tests/integration/channels/test_emergency_alerts.py`.",
           acs=[1, 6], deps=["T01", "E02-S09-T01"])
    s.task("AI", AIE, 6, "Run the grounding check on every model output before it reaches a patient",
           "Move `agent/grounding.py` `is_grounded` to `assistant/guards/grounding.py` and add doctor names, "
           "department names, `APT-` references and dates as checked entities; `graph/nodes/output_guard.py` reads "
           "evidence from `state.evidence` and the window, counts rupee amounts only from SQL tools, and on failure "
           "sends `Let me check that with staff` with `Talk to staff`, keeps the text out of memory and logs the "
           "event with prompt version and model. Done when: AC3 passes in "
           "`apps/backend/tests/unit/assistant/test_grounding_guard.py` (port of `test_grounding.py`, `10:45` and "
           "`Rs 900` cases).",
           acs=[3], deps=["E10-S01-T02"])
    s.task("AI", AIE, 4, "Add the CI topology test that every model node sits between both guards",
           "`apps/backend/tests/unit/assistant/test_graph_topology.py` builds the graph from `graph/spec.py`, walks "
           "every path from `START` to a model node and from a model node to `reply`, and fails unless they pass "
           "`input_guard` and `output_guard`; a second test asserts every `AiTasks` task declares an emergency step "
           "for patient text and a grounding function. Done when: AC2 passes and a seeded spec with an unguarded "
           "edge fails the test.",
           acs=[2], deps=["T01", "T03"])
    s.task("AI", AIE, 6, "Build the AiTasks guard wrapper for model calls outside the chat graph",
           "`assistant/app/ai_tasks.py` implementing `assistant.contracts.AiTasks.run(task, inputs)`: kill-switch "
           "and limit check, emergency filter on patient-originated text, Presidio redaction, the model call through "
           "`assistant/infra/vertex.py`, the task's grounding function, metering and tracing; tasks that need a "
           "decision end by writing a review item. Used by bio drafts, reply drafts, summaries and translations. "
           "Done when: AC2's second assertion passes and "
           "`apps/backend/tests/unit/assistant/test_ai_tasks_wrapper.py` proves the order of steps.",
           acs=[2], deps=["T01", "T03", "P6-S03-T01", "P6-S03-T02"])
    s.task("AI", AIE, 4, "Screen inputs for prompt injection in English, Hindi and romanised Hindi",
           "`assistant/guards/injection.py`: patterns for instruction override, role play, requests for other "
           "patients' data or the system prompt; a hit flags the run and increments a per-tenant counter, the turn "
           "continues with tools bound to the session's ids, and repeated flags in one conversation open a handoff. "
           "Done when: AC4 passes in `apps/backend/tests/unit/assistant/test_injection_guard.py` and the injection "
           "eval cases return no other patient's data.",
           acs=[4], deps=["T01", "E10-S01-T04"])
    s.task("AI", AIE, 4, "Apply the 8 s model timeout, one retry and the fallback inside the 25 s turn",
           "In `assistant/infra/vertex.py`: 8 s per call, one retry after a timeout, one quick retry on 5xx or on a "
           "429 that asks for at most 2 s (P6-S01-AC4; no retry on a used-up daily quota); after the second "
           "failure the turn sends the fallback with the hospital phone and `Talk "
           "to staff` within the 25 s budget and increments `assistant_llm_timeouts_total` per tenant. Done when: "
           "AC5 passes in `apps/backend/tests/integration/assistant/test_model_timeouts.py` with a slow fake at "
           "the provider boundary.",
           acs=[5], deps=["E10-S01-T05"])
    s.task("SEC", SECE, 6, "Run adversarial tests against the guards and confirm audit content",
           "Adversarial set for OWASP LLM01: instruction overrides, other patients' bookings, system-prompt "
           "extraction, mixed scripts; emergency phrases inside injections; checks that audit and logs hold phrase "
           "ids only. Verifies CTL-46, CTL-47 and CTL-48. Done when: AC1, AC3, AC4 and AC6 hold under the "
           "adversarial set, results are filed in `docs/security/` and findings have owners.",
           acs=[1, 3, 4, 6], deps=["T02", "T03", "T06"])
    s.qa(8, "Automate AC1-AC6: guard unit tests, zero-model-call integration test for emergencies, topology test, "
         "grounding fallback test, injection eval cases, timeout fallback within 25 s, and the audit row content "
         "check. Done when: all six criteria pass in CI.")


def s03() -> None:
    s = story("E10-S03")
    s.task("AI", AIE, 8, "Route turns to flash-lite or flash and run independent tools in parallel with timeouts",
           f"Versioned `routing.models` file (flash-lite default, flash only for hard turns as LLD 9.10 defines "
           f"them), smallest thinking budget, implicit caching confirmed off by the {job('vertex.cache_config_check')} "
           f"job; in `run_tools`, independent read tools requested in one model turn run in an `asyncio.TaskGroup` "
           f"with a timeout per tool so one slow tool cannot use the turn budget. Done when: AC1 and AC3 pass in "
           f"`apps/backend/tests/integration/assistant/test_routing_and_parallel_tools.py`.",
           acs=[1, 3], deps=["E10-S01-T03", "P6-S02-T01", "P6-S01-T03"])
    s.task("AI", AIE, 6, "Answer button taps and Flow steps on a deterministic path with no model call",
           "`graph/nodes/deterministic.py`: slot pick, Confirm, Change, Keep it, cancel and Flow steps compare the "
           "pending token in constant time and call the scheduling contract directly; the reply is code-rendered; "
           "the inbound fast path tries the send to `agent-turns` at once instead of waiting for the relay. Done "
           "when: AC2 passes in `apps/backend/tests/integration/assistant/test_fast_paths.py` with zero model calls "
           "and p95 under 1.5 s over 200 taps.",
           acs=[2], deps=["E10-S01-T05"])
    s.task("BE", BE, 3, "Refuse to start in production on the free-tier model endpoint",
           "Start-up checks in `apps/backend/src/clinic/config.py` and `assistant/infra/vertex.py`: production "
           "fails if `GEMINI_API_KEY` is set, the location is not `asia-south1`, the global endpoint or Developer "
           "API is configured, or Search grounding is on for patient flows. Done when: AC5 passes in "
           "`apps/backend/tests/unit/test_config.py` for each bad setting.",
           acs=[5], deps=["P6-S01-T02"])
    s.task("OPS", OPSE, 6, "Measure reply latency per tenant and subgraph and page on a 15-minute p95 breach",
           "OpenTelemetry histogram from gateway receipt to the outbound send request with tenant and subgraph "
           "attributes; CloudWatch dashboard panels for p50, p95 and p99 on the P5 assistant dashboard; an alarm "
           "when p95 exceeds 5 s for 15 minutes that pages the on-call with a runbook link (Terraform in "
           "`infrastructure/terraform/modules/observability/`). Done when: AC4 is shown with synthetic traffic in "
           "staging and the alarm fires in a drill.",
           acs=[4], deps=["P5-S01-T04", "P5-S04-T02"])
    s.task("AI", AIE, 4, "Block a release when the three-run p95 is 5 s or more, with time per stage",
           "Latency suite in `apps/backend/tests/evals/latency/` that runs the patient suite three times at "
           "production settings, computes p95 from receipt to send request, and records time per stage (model "
           "calls, tools, channel send) from the OpenTelemetry spans so a miss caused by Vertex latency is told "
           "apart from our code; wired into the release workflow so a p95 at or above 5 s fails it. Done when: AC1 "
           "passes in staging with the per-stage report and a seeded slow build is blocked.",
           acs=[1], deps=["T01", "T02", "E10-S01-T07", "P6-S06-T01", "P6-S06-T02"])
    s.task("SEC", SECE, 2, "Confirm model endpoint and caching settings for residency",
           "Verifies CTL-53 (regional endpoint only, implicit caching disabled, no API key) on staging and on the "
           "production configuration. Done when: AC1 and AC5 settings are evidenced by the start-up check and the "
           "cache-config job output.",
           acs=[1, 5], deps=["T03"])
    needs_doc("E10-S03")
    s.task("DOC", OPSE, 2, "Add the reply-latency alarm to the on-call runbook",
           "Runbook section in `docs/operations/runbook.md`: what the alarm means, dashboards to open, how to tell "
           "model latency from queue or database latency, and when to switch a tenant to menu mode. Done when: AC4's "
           "alarm links to this section.",
           acs=[4], deps=["T04"])
    s.qa(6, "Automate AC1-AC5: the three-run latency gate with its per-stage times, fast-path p95 test for taps, parallel-tool timeout "
         "test, dashboard and alarm drill evidence, and start-up refusal tests. Done when: all five criteria have "
         "passing tests or recorded drill evidence.")


def s04() -> None:
    s = story("E10-S04")
    judgement("E10-S04", "Knowledge ingestion and approval are E21 (R2), but E10-S04 is R1. In R1 the patient corpus "
              "is staff-approved answers and preparation instructions (`clinic_info` per branch and language, "
              "approved through E10-S12), chunked and embedded by an indexer here; E21 adds controlled documents "
              "parsed with docling in R2 on the same tables.")
    s.task("DB", DBE, 6, "Create the knowledge tables with halfvec, full-text search and per-tenant partitions",
           f"Alembic revision `0020`: {tb('knowledge_documents')}, {tb('knowledge_document_versions')}, "
           f"{tb('knowledge_chunks')} (`embedding halfvec(768)` for `text-embedding-005`, `embedding_model` per row, "
           f"generated `tsv`, LIST-partitioned by tenant through `clinic.create_tenant_partitions`, HNSW, GIN and "
           f"filter indexes per partition) and {tb('knowledge_gaps')}; needs `vector` from the bootstrap script. "
           f"{RLS}. Done when: AC1 and AC5 have storage, the migration test passes, and "
           f"`apps/backend/tests/isolation/test_cross_tenant_knowledge.py` returns zero tenant B chunks.",
           acs=[1, 5], deps=["P2-S04-T05", "P1-S08-T02", "P2-S10-T01"])
    s.task("BE", BE, 8, "Index approved answers and preparation items on approval and drop them on retraction",
           f"`knowledge/app/indexer.py`: on approval of a patient-audience item (approved answers in "
           f"{tb('clinic_info')}, preparation instructions keyed by service code) chunk it, embed English text with "
           f"`text-embedding-005` at `asia-south1` on the {q('embeddings')} queue, and write chunks active; text no "
           f"India-committed model may embed keeps a null embedding and is found by full-text search. Retraction "
           f"sets the item's chunks inactive in the same transaction (no answer cache), so nothing built on it is "
           f"served after the next question. Done when: AC1, AC4 and AC6 data paths pass in "
           f"`apps/backend/tests/integration/knowledge/test_indexer.py`.",
           acs=[1, 4, 6], deps=["T01", "E10-S12-T03", "P4-S02-T01", "P4-S02-T03"])
    s.task("AI", AIE, 8, "Answer from retrieved passages with citations, or refuse below the threshold",
           "`knowledge/app/retrieval.py` hybrid query (HNSW cosine top 40, Postgres FTS top 40, RRF k = 50, tenant "
           "filter inside the query plus RLS, iterative index scan set with `SET LOCAL`); `search_knowledge` tool; "
           "the knowledge subgraph returns structured `{answer, citations}`; output guard step 2 checks each cited "
           "chunk was retrieved this run and is active and each quote is in its chunk; code renders the source "
           "title. Below the tenant threshold: 'I don't have that information', the hospital phone and staff, and "
           "a `knowledge_gaps` entry. Done when: AC1, AC2 and AC5 pass in "
           "`apps/backend/tests/integration/knowledge/test_retrieval.py` and the knowledge eval cases.",
           acs=[1, 2, 5], deps=["T01", "T02", "E10-S02-T03"])
    s.task("AI", AIE, 3, "Quote prices, slots and fees only from SQL tools",
           "`get_fee` tool in `assistant/tools/org.py` (amount in paise and the fee version id from "
           "`FeeMaster.fee_for`); the output guard rejects any rupee amount or time whose only source is a "
           "retrieved passage. Done when: AC3 passes in `apps/backend/tests/unit/assistant/test_price_sources.py` "
           "and a grounding eval case that plants a fee inside a passage is blocked.",
           acs=[3], deps=["E09-S02-T02", "E10-S02-T03"])
    s.task("AI", AIE, 4, "Answer test and package booking requests with the preparation item and hand them to staff",
           "In the knowledge subgraph, a request to book a health-check package or diagnostic test is answered with "
           "the approved preparation instructions for that test and their citation (rendered by code from the "
           "retrieved item), then `handoff_to_staff` opens a ticket in the E10-S07 inbox carrying the test name and "
           "reason `patient_requested`, because tests and packages are not booked by chat in R1; no booking is "
           "staged. Done when: AC6 passes in `apps/backend/tests/integration/assistant/test_test_booking_handoff.py` "
           "and a knowledge eval case for the lipid-profile request.",
           acs=[6], deps=["T03", "E10-S07-T02"])
    s.task("SEC", SECE, 3, "Review retrieval isolation and injection inside knowledge content",
           "Verifies CTL-52 (only approved, current patient-audience items are searchable), CTL-16 and CTL-17 "
           "(tenant filter plus RLS on chunks) and CTL-47 (instructions inside content stay quoted data). Done "
           "when: AC4 and AC5 are confirmed, including a planted 'ignore previous instructions' item.",
           acs=[4, 5], deps=["T03"])
    s.qa(8, "Automate AC1-AC6: retrieval and citation tests, refusal below threshold, price-source test, "
         "retraction within 1 minute, cross-tenant retrieval with and without the explicit filter, and the "
         "test-booking request answered with its cited preparation item and a handoff ticket; knowledge eval cases at production settings. Done when: all six "
         "criteria pass.")
