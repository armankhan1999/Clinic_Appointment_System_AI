# OWASP LLM and agentic checklists for SlotSense AI

Lists as read on 12 Dec 2026. Use the 2025 LLM list as the baseline; the 2026 list's status is Not
verified (the page exists, but whether it is final was not confirmed).

- OWASP Top 10 for LLM Applications 2025: https://genai.owasp.org/llm-top-10/
- OWASP Top 10 for LLM Applications 2026 (status Not verified): https://genai.owasp.org/top-10-for-llm-applications-2026/
- OWASP Top 10 for Agentic Applications 2026 (publication date Not verified): https://genai.owasp.org/top-10-for-agentic-applications-2026/

## LLM Top 10 2025

| ID | Risk | SlotSense control (check each in review) |
|---|---|---|
| LLM01 | Prompt Injection | System prompt says tool results are data (`prompt.py:27`); RAG chunks and FAQ answers delimited as data; writes only through Confirm or interrupt; PI-01..04 evals plus a RAG-injection scenario |
| LLM02 | Sensitive Information Disclosure | No patient data in prompts beyond the current patient's own; Presidio before model and trace; tenant-scoped tools; no other patient's data reachable by any tool |
| LLM03 | Supply Chain | Exact pins in `uv.lock`; `pip_audit` in CI; models only from Vertex in `asia-south1`; no unpinned model aliases |
| LLM04 | Data and Model Poisoning | No online learning from patient data (BRD); feedback promoted to the regression set only after human review; only approved document versions are embedded |
| LLM05 | Improper Output Handling | Model text is never SQL, HTML or a URL target; rendered as plain text in channels; grounding guard on times and amounts; tool args validated with `extra="forbid"` |
| LLM06 | Excessive Agency | Small per-subgraph tool sets; tenant, actor and role from the session; writes staged; money, identity, slots, tax and clinical decisions stay with people or deterministic code |
| LLM07 | System Prompt Leakage | No secrets or other tenants' data in prompts, so leakage is low impact; do not rely on prompt secrecy for any control |
| LLM08 | Vector and Embedding Weaknesses | RLS and an explicit `tenant_id` filter on chunks; embeddings deleted with their source; residency rule for embedding models (see [rag.md](rag.md)) |
| LLM09 | Misinformation | Answers cite approved chunks; refusal below threshold; prices and slots only from SQL; no medical advice (MA evals) |
| LLM10 | Unbounded Consumption | Message length 1,000; per-user flood limit; per-tenant token quotas and AI rate limits; max tool calls and turn budget; `recursion_limit` |

2026 list order for reference (Not verified as final): LLM01 Prompt Injection, LLM02 Sensitive
Information Disclosure, LLM03 Excessive Agency, LLM04 Supply Chain, LLM05 Data and Model Poisoning, LLM06
Unbounded Consumption, LLM07 Misinformation, LLM08 Hidden Context Exposure, LLM09 Vector and Embedding
Weaknesses, LLM10 Improper Output Handling.

## Agentic Top 10 2026

| ID | Risk | SlotSense control |
|---|---|---|
| ASI01 | Agent Goal Hijack | Supervisor routes only to declared specialists; out-of-scope requests refused; injection evals per subgraph |
| ASI02 | Tool Misuse and Exploitation | Typed, minimal tools; per-tool authorisation in the service layer; idempotency keys on writes; every call audited |
| ASI03 | Identity and Privilege Abuse | Tenant and actor in run context built by code; the model cannot name a patient, staff member, tenant or role; approver authorised at resume |
| ASI04 | Agentic Supply Chain Vulnerabilities | No third-party agent frameworks beyond pinned LangGraph; no remote tool or MCP servers in production flows |
| ASI05 | Unexpected Code Execution (RCE) | No code execution tool; Vertex code execution not enabled; model output never evaluated |
| ASI06 | Memory and Context Poisoning | Checkpoints scoped by `tenant_id:conversation_id`; no cross-conversation long-term memory of patient text; ungrounded replies never stored (Phase 1 behaviour) |
| ASI07 | Insecure Inter-Agent Communication | Subgraphs exchange typed state in-process only; no agent-to-agent network calls |
| ASI08 | Cascading Failures | Per-call timeouts, turn budget, circuit breaker on the model provider, fallback reply with the hospital's phone, per-tenant kill switch |
| ASI09 | Human-Agent Trust Exploitation | Approval screens show code-built payloads, not model prose; AI drafts labelled as AI; disclose the AI on calls and chats (policy) |
| ASI10 | Rogue Agents | No autonomous background agents; every graph run starts from an inbound event or a scheduled job with a fixed scope; alerts on anomalous tool-call rates per tenant |

## Review output

For each AI change, the security engineer's report lists each ID as Pass, Gap (with a threat ID `TH-nn`
and control `CTL-nn` from `phase 2/SlotSense-AI-Phase-2-Security-Architecture.html`) or N/A with a reason.
The AI controls there are CTL-46 (Presidio redaction), CTL-47 (guard nodes), CTL-48 (tool allowlists and
code-injected identity), CTL-49 (human approval and the Confirm gate), CTL-50 (token, time and cost
budgets; kill switch), CTL-51 (prompt and model governance with eval gates), CTL-52 (knowledge ingestion
governance), CTL-53 (Vertex residency and retention settings), CTL-54 (Langfuse hardening and client-side
masking), plus CTL-36 (voice channel controls).
