# LangGraph patterns for SlotSense AI (ADR-214)

Versions from the BRD stack table (`phase 2/Hospital chain SaaS phase 2 features.md`, read 10 Dec 2026):
`langgraph` 1.3.0 (released 8 Dec 2026, MIT, https://pypi.org/project/langgraph/) and
`langgraph-checkpoint-postgres` 3.2.1. Pin exact versions; patches ship about weekly. The API facts below
were re-read on 12 Dec 2026 on https://docs.langchain.com/oss/python/langgraph/interrupts ,
https://docs.langchain.com/oss/python/langgraph/use-time-travel and
https://docs.langchain.com/oss/python/langgraph/add-memory ; re-check before coding. Design detail lives in
`phase 2/SlotSense-AI-Phase-2-LLD.html#s9`; behaviour is fixed by backlog E10 and P6.

## Decisions already made

| Decision | Reason |
|---|---|
| Supervisor written in core LangGraph (`StateGraph`) | `langgraph-supervisor` and `langgraph-swarm` have had no release for about a year (BRD) |
| Runs inside the FastAPI service; no hosted LangSmith deployment | Hosted deployment moves data outside residency controls (BRD) |
| Postgres checkpointer on Supabase Mumbai, thread id `tenant_id:conversation_id` | BRD; ADR-214 |
| Human approval with `interrupt()` and `Command(resume=...)` | Built-in pause and resume (BRD) |
| LangChain optional; google-genai tool functions become graph tools directly | BRD |
| CrewAI and NeMo Guardrails rejected | Both declare `Requires-Python <3.14`; the backend needs `>=3.14` (`apps/backend/pyproject.toml:5`) |

## Graph shape

```
inbound (channel adapter: tenant resolved from the receiving number or session, never from text)
  -> emergency_guard            deterministic; on hit: emergency reply + staff alert + END
  -> redact                     Presidio; keeps a reversible map in state only when a tool needs the value
  -> supervisor (LLM router)    picks one specialist or answers "out of scope"
       -> booking | knowledge | family_identity | payments_estimates | care_followup | handoff
  -> grounding_guard            deterministic; on fail: fallback or human, never send
  -> outbound_policy            Confirm gate (patient) or interrupt (staff approval) for anything not pre-approved
  -> send (channel adapter)     records metering events in the same transaction as the outbox row
```

Specialist list is the BRD's "Supervisor with specialist subgraphs" row. Each specialist is a subgraph with
its own tool registry: a booking subgraph cannot call a payments tool. The supervisor never calls write
tools itself.

## State

- Typed state (`TypedDict` or Pydantic) with: `tenant_id`, `conversation_id`, `channel`, `locale`,
  `actor` (patient id or staff id, set by code), `messages` (redacted), `tool_evidence` (code-authored),
  `citations`, `pending_action`, `guard_flags`, `prompt_version`, `model`.
- Identity, tenant, branch scope and role travel in the run context, not in model-editable state. The
  LangGraph docs pass per-run context with `StateGraph(..., context_schema=Context)` and read it as
  `runtime.context` in nodes (https://docs.langchain.com/oss/python/langgraph/add-memory). Build that
  context from the authenticated session exactly as `ToolContext` is built today (`agent/tools.py:43`).
- Store the minimum. Checkpoints are personal data: they fall under the tenant's retention setting and the
  erasure flow (`/deletemydata` today; F2 rights requests in Phase 2).

## Checkpointer

- `AsyncPostgresSaver` from `langgraph.checkpoint.postgres.aio`; needs `psycopg[binary,pool]`
  (https://docs.langchain.com/oss/python/langgraph/add-memory). The backend uses asyncpg today, so this adds
  a driver: ask before adding the dependency and run `pip_audit` after.
- `setup()` must run once to create the checkpointer's schema (add-memory page; the table names are not
  listed there). Run it from an Alembic migration, never at app start under the app role (the app role
  owns no tables, ADR-204). Checkpoint retention is our job: delete rows older than the tenant's retention
  in batches without blocking active threads (E10-S08-AC4).
- A Valkey lock per thread ID serialises two instances writing the same thread (E10-S08-AC5). A pending
  confirmation older than 10 minutes is refused as expired and fresh slots are offered (E10-S08-AC2); a
  restart before Confirm must not lose it (E10-S08-AC1).
- Not verified: whether the checkpointer tables can carry a `tenant_id` column and RLS, and whether it
  uses prepared statements (the shared Supavisor pooler in transaction mode does not support them:
  https://supabase.com/docs/guides/database/connecting-to-postgres). Until verified: put the tables in their own schema, reach them only
  through the backend, prefix every thread id with the tenant id, scope every read, delete and export by
  that prefix, and connect through a direct or session-mode connection.
- Erasure and retention jobs delete by thread prefix and are tested with two tenants.

## Human-in-the-loop interrupts

Verified in https://docs.langchain.com/oss/python/langgraph/interrupts (12 Dec 2026):
- Resume with the **same thread id**; the value in `Command(resume=...)` becomes the return value of `interrupt()`.
- On resume the runtime **restarts the entire node from the beginning**: code before `interrupt()` runs again.
- Put side effects **after** `interrupt()`; anything before it must be idempotent; retries still need idempotency.
- Several pending interrupts are resumed with a map of interrupt ID to value; inside one node matching is
  by index, so keep the order of `interrupt()` calls stable.

SlotSense rules on top:
1. The resume endpoint is a staff API call: authenticate, authorise the approver's role and branch for
   that tenant, check the thread's tenant prefix matches the approver's tenant, then resume.
2. The approver sees the exact payload that will execute (code-built summary, not model prose).
3. The write after the interrupt uses an idempotency key derived from thread id + node + action, so a
   replay cannot double-book or double-refund.
4. Interrupts expire (per-action TTL in tenant settings); an expired interrupt resumes to "cancelled".
5. Audit: interrupt raised, approved or rejected, by whom, with request ID.
6. Time travel (`get_state_history`, `update_state`) re-executes every node after the checkpoint,
   including LLM calls, API requests and interrupts ("interrupts are always re-triggered during time
   travel", use-time-travel page). Never expose replay or fork to clients; operator use only, audited.
7. There is no endpoint that sends an AI draft without a staff action; the send endpoint requires a staff
   session and records the staff ID (E10-S09-AC3, NFR-AI-3).

Which actions need an interrupt is fixed by the BRD table: duplicate merges (F7), insurance document checks
(F20), overbooking (F14), refund exceptions (F19), low-confidence answers (F10, F21), prescription signing
(F15), warning signs (F17), complaint severity (F18), emergencies.

## Limits per turn

- Keep the Phase 1 limits as graph-level guards: maximum tool calls, per-call model timeout, turn budget
  (`agent/loop.py:59-60`, `config.py:45-47`), and set `recursion_limit` on every invoke. At the fifth tool
  call the turn stops and the patient gets a clarifying question or staff; the hit is counted (E10-S01-AC4).
- Independent tools run in parallel and every node has its own timeout, so one slow tool cannot spend the
  whole turn budget (E10-S03-AC3). Button taps and Flow steps take a deterministic path with no model call
  (E10-S03-AC2).
- Per-tenant AI rate limits and token quotas checked before the supervisor runs (P6, ADR-210 Valkey).
- On budget exhaustion return the fallback with the tenant's phone number; never a partial booking.

## Testing graphs

- Unit-test each node with the model faked at the adapter boundary; never mock the graph or node under test.
- Integration-test the compiled graph with the real Postgres checkpointer on the test schema, two tenants,
  and an interrupt resumed by a user from the other tenant (must fail with 404, not 403).
- Every subgraph gets eval scenarios before it ships (see [llmops-evals.md](llmops-evals.md)).
