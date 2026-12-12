"""P6 AI platform and LLMOps: stories S01-S04."""

from common import AI_AGENT, OPS_AGENT, qa, story, t

story(
    "P6-S01",
    t("OPS", "Set up GCP workload identity federation that trusts only our prod account and task roles",
      "`infrastructure/terraform/gcp/`: a workload identity pool and AWS provider trusting only the production AWS account, with "
      "attribute conditions limited to the api and worker task roles (and voice-agent when E11 lands); one service account with only the "
      "Vertex AI user role; an organisation policy that disables service-account key creation; a repository scan rule for key files. "
      "Done when: a task gets a short-lived token for that service account and no key file exists (P6-S01-AC1).",
      6, acs=[1], deps=["P1-S07-T01"]),
    t("AI", "Call Vertex AI in `asia-south1` with task-role credentials and fail closed on unsafe configuration",
      "`apps/backend/src/clinic/assistant/infra/vertex.py` replacing the API-key client in `agent/llm.py:121-135` (backend LLD 9.10): a "
      "custom `AwsSecurityCredentialsSupplier` handing the task role's credentials to google-auth, `genai.Client(vertexai=True, "
      "location='asia-south1', credentials=...)`; at start-up the process refuses to run if the location is not `asia-south1`, if any "
      "patient-flow configuration enables Search grounding, or if `GEMINI_API_KEY` is set; a token-exchange failure is logged without "
      "credentials and raises an alert. The supplier method names are Not verified: prove them with one real call from a Fargate task "
      "first. Done when: P6-S01-AC2 start-up checks and AC5 logging and alert pass.",
      8, acs=[2, 5], deps=["T01"]),
    t("OPS", "Disable implicit caching once and check it daily",
      "Apply the project-wide `cacheConfig` PATCH (`disableCache: true`) and add the daily `vertex.cache_config_check` (backend LLD 8.5) "
      "that alerts if caching is ever enabled; request-response logging stays off. Done when: the daily check alerts on an enabled "
      "fixture project (P6-S01-AC2).",
      3, acs=[2], deps=["T01"]),
    t("AI", "Upgrade google-genai from 2.34.0 to 3.9.0 off the free tier and compare the 38-scenario results",
      "Pin `google-genai` 3.9.0 in `apps/backend/pyproject.toml` and `uv.lock`, switch to the paid Vertex endpoint, and run "
      "`tests/integration/test_agent_eval.py` before and after with production settings, storing both reports with their model IDs in "
      "`docs/testing/`. Done when: the after-run scores at or above the before-run (P6-S01-AC3).",
      6, acs=[3], deps=["T02"]),
    t("AI", "Retry once on 429 or 5xx, then answer with the hospital phone fallback within the turn budget",
      "In the provider boundary: one retry as Phase 1 D-54 (`agent/llm.py:27-35`), then the deterministic fallback reply with the "
      "hospital's phone number within the 25 s turn budget (`docs/architecture/hld-lld.md:249-250`); the failure is counted per tenant "
      "as a metric; the same fallback applies when the identity-federation token exchange fails. Done when: P6-S01-AC4 and AC5 pass.",
      4, acs=[4, 5], deps=["T02"]),
    t("SEC", "Review Vertex residency, credentials and data-retention settings",
      "Verifies CTL-53 (Vertex AI residency and retention settings) and CTL-40 (secrets management): no stored Google key, regional "
      "endpoint only, caching and logging off, Search grounding blocked on patient flows. Done when: findings closed (P6-S01-AC1, AC2).",
      3, acs=[1, 2], deps=["T02", "T03"]),
    t("DOC", "Replace the Gemini API key with the Vertex settings in `.env.example`",
      "Remove `GEMINI_API_KEY` and `GEMINI_MODEL` and add `GOOGLE_APPLICATION_CREDENTIALS` (path to the federation configuration file, "
      "which holds no private key), the GCP project and audience variables of backend LLD 9.10 and 11.2, with comments. Done when: the "
      "`.env.example` check passes (P6-S01-AC1, AC2).",
      1, acs=[1, 2], deps=["T02"], agent=AI_AGENT),
    qa("Automate the Vertex access acceptance tests",
       "`apps/backend/tests/unit/test_vertex_startup.py` and a scheduled `tests/live/test_vertex_wif.py` from a dev Fargate task: token "
       "for the single service account and the repository and GCP key scans clean (AC1); start-up refuses a wrong location, grounding on a "
       "patient flow and a set `GEMINI_API_KEY`, and the cache check alerts (AC2); stored before and after eval reports with model IDs "
       "(AC3); a fake provider returning 429 then 5xx yields the fallback within 25 s and a per-tenant count (AC4); a failing token "
       "exchange logs without credentials, alerts and falls back (AC5). Done when: all pass.",
       8, deps=["T04", "T05", "T06"]),
)

story(
    "P6-S02",
    t("AI", "Route each AI task to a model through a versioned routing table",
      "`routing.models` as a versioned file under `apps/backend/src/clinic/assistant/prompts/` (backend LLD 9.9-9.10): task -> model, "
      "timeout and maximum output tokens; booking turns use `gemini-3.5-flash-lite`, a hard turn (after 2 failed tool calls in the "
      "conversation) uses `gemini-3.5-flash`; the chosen model is recorded on the run and the trace. Done when: P6-S02-AC1 passes.",
      6, acs=[1], deps=["P6-S01-T02"]),
    t("BE", "Allow only the provider boundary to import the Google SDK",
      "Import Linter contract (new development dependency, needs approval; backend LLD 6.2) forbidding `google.genai` and `google.auth` "
      "outside `clinic.assistant.infra.vertex`, run in `.github/workflows/ci.yml`. Done when: a fixture module importing the SDK fails CI "
      "(P6-S02-AC2).",
      2, acs=[2], deps=["T01"]),
    t("AI", "Roll model routing out by tenant cohort and show the cohort in the ops console",
      "Cohort resolution for `routing.models` versions through `platform.prompt_versions` and `platform.prompt_rollouts` (created in R0 by "
      "P6-S05-T08): a tenant-specific rollout first, then a percentage cohort by stable hash of the "
      "tenant id; `GET /api/ops/v1/ai/prompts` shows the active routing version per cohort. Done when: tenant A in the cohort uses the "
      "new model and others keep the old one (P6-S02-AC3).",
      6, acs=[3], deps=["T01", "P6-S05-T08"]),
    t("AI", "Fall back to the configured model or the deterministic reply when a model's breaker is open",
      "Per-model circuit breakers through `shared/http.py` semantics (P4-S05): flash unavailable falls back to flash-lite; flash-lite "
      "unavailable falls back to the deterministic reply with the hospital phone and menu mode; no other provider or Region (ADR-228). "
      "Done when: P6-S02-AC4 passes.",
      3, acs=[4], deps=["T01", "P4-S05-T02"]),
    t("SEC", "Review the provider boundary and model governance",
      "Verifies CTL-51 (prompt and model governance) and CTL-53 (residency): every model call passes through the boundary and every "
      "fallback stays in India. Done when: findings closed (P6-S02-AC2, AC4).",
      2, acs=[2, 4], deps=["T02", "T04"]),
    qa("Automate the model routing acceptance tests",
       "`apps/backend/tests/unit/test_model_routing.py` with a scripted model double: a booking turn uses flash-lite and a turn after two "
       "failed tool calls uses flash, with the model on the trace (AC1); the Import Linter fixture fails (AC2); a cohort rollout gives "
       "tenant A the new model and tenant B the old one, visible through the ops endpoint (AC3); an open breaker uses the fallback model or "
       "the deterministic reply (AC4). Done when: all pass.",
       6, deps=["T03", "T05"]),
)

story(
    "P6-S03",
    t("AI", "Redact Indian identifiers with Presidio into typed placeholders and resolve them server-side",
      "`apps/backend/src/clinic/assistant/guards/redaction.py` (backend LLD 9.8): presidio-analyzer 2.2.366 (new dependency, needs "
      "approval) with the India recognisers enabled (Aadhaar with checksum, PAN, voter ID, passport, vehicle registration, GSTIN), phone "
      "(Indian mobile pattern), email, address, and custom ABHA number, ABHA address and UHID recognisers; text becomes typed "
      "placeholders such as `<ABHA_NUMBER_1>` and `<PHONE_1>`; a vault in agent state maps placeholders to values so tools resolve them on "
      "the server, never from model output; names reach a model only in allow-listed flows. Done when: P6-S03-AC1 passes.",
      12, acs=[1], deps=["P6-S02-T01"]),
    t("AI", "Fail closed when redaction errors or exceeds 300 ms",
      "A wrapper around the analyzer: on an exception or more than 300 ms (Proposed) no LLM call is made, the patient gets the fallback "
      "reply and `redaction_failed` is counted per tenant. Done when: P6-S03-AC3 passes.",
      3, acs=[3], deps=["T01"]),
    t("AI", "Build the 500-message labelled Indian test set and the CI recall and precision gate",
      "`apps/backend/tests/evals/redaction/dataset.jsonl` with at least 500 synthetic messages in English, Hindi and romanised Hindi "
      "covering each entity type, and `test_redaction_quality.py` computing recall and precision per entity; CI fails below recall 0.95 "
      "or precision 0.90 (NFR-PRIV-6). No real patient data in the set. Done when: P6-S03-AC2 is enforced in CI.",
      12, acs=[2], deps=["T01"]),
    t("BE", "Load tenant identifier patterns within 60 seconds without a deploy",
      "Read approved rows of `tenant_identifier_patterns` (data LLD 3.15; created born final here if revision 0022 has not shipped, "
      "because this R0 story needs it and E02-S11 adds the approval screen in R1) into per-tenant recognisers, refreshed on "
      "`redaction.patterns_changed` or within 60 s; each approved pattern is added to that tenant's redaction test. Done when: "
      "P6-S03-AC4 passes.",
      4, acs=[4], deps=["T01", "P2-S04-T05"]),
    t("BE", "Keep Aadhaar numbers out of message logs, checkpoints and traces",
      "Scrub point 1 of backend LLD 9.8: Aadhaar numbers (checksum-verified) are replaced with `[AADHAAR]` before a message is stored, "
      "logged, traced or checkpointed, in the Phase 1 conversation path (`conversation/service.py`) and in the inbox consumer when it "
      "lands; no vault entry is kept for them. Done when: P6-S03-AC5 passes (NFR-PRIV-7).",
      4, acs=[5], deps=["T01"]),
    t("SEC", "Review redaction coverage and the fail-closed path",
      "Verifies CTL-46 (Presidio redaction before every LLM call and trace) and CTL-45 (prohibited-data guard): all five redaction "
      "points, the fail-closed wrapper and the Aadhaar rule. Done when: findings closed (P6-S03-AC1, AC3, AC5).",
      3, acs=[1, 3, 5], deps=["T02", "T05"]),
    qa("Automate the redaction acceptance tests",
       "`apps/backend/tests/unit/test_redaction.py` and integration tests with a scripted model double: the ABHA and phone example reaches "
       "the model as placeholders and the tool resolves the real value server-side (AC1); the 500+ set meets the thresholds (AC2); an "
       "injected analyzer error and a 400 ms delay make no LLM call, return the fallback and count `redaction_failed` (AC3); a new "
       "approved UHID pattern redacts within 60 s and joins the tenant's test (AC4); a message with an Aadhaar number leaves only the "
       "placeholder in messages, logs, checkpoints and spans (AC5). Done when: all pass.",
       8, deps=["T03", "T04", "T06"]),
)

story(
    "P6-S04",
    t("OPS", "Deploy Langfuse data stores in the Mumbai VPC",
      "`infrastructure/terraform/modules/langfuse/`: ClickHouse 25.12+ (on EC2 or ECS with EBS), Postgres 15+ (a small RDS instance), "
      "Redis 7+ (ElastiCache) and an S3 bucket with SSE-KMS, all in `ap-south-1` private subnets. Done when: every data store is in "
      "`ap-south-1` (P6-S04-AC1).",
      12, acs=[1], deps=["P1-S02-T02"]),
    t("OPS", "Run Langfuse v4 web and worker reachable only from the ops network, with a residency check",
      "Langfuse v4 web and worker ECS services, the UI behind an internal ALB or the ops WAF IP set; a script "
      "`infrastructure/tests/check_langfuse_residency.py` that lists every Langfuse component and storage location and fails if any is "
      "outside India. Done when: P6-S04-AC1 holds.",
      8, acs=[1], deps=["T01"]),
    t("AI", "Send only redacted traces tagged with tenant, hashed conversation, prompt version and model",
      "`apps/backend/src/clinic/assistant/infra/tracing.py`: Langfuse Python SDK 5.3.0 (new dependency, needs approval) with the `mask` "
      "hook applying the Presidio redaction from P6-S03, trace tags `tenant_id`, SHA-256 of the conversation id, prompt version and "
      "model; export asynchronous and buffered so turns slow by no more than 10 ms at p95; lost traces counted. Done when: P6-S04-AC2 and "
      "AC5 pass.",
      8, acs=[2, 5], deps=["T02", "P6-S03-T01"]),
    t("AI", "Delete traces by conversation on erasure and after 90 days",
      "Our own jobs because retention and deletion features need the Enterprise licence: a deletion call per conversation for the erasure "
      "flow (E02-S07 calls it) followed by a verification query, and `traces.purge` deleting traces older than 90 days (Proposed). The "
      "Langfuse deletion API's exact behaviour is Not verified; prove it on the self-hosted instance first. Done when: P6-S04-AC3 and AC4 "
      "pass.",
      6, acs=[3, 4], deps=["T03"]),
    t("SEC", "Review Langfuse hosting, masking and access",
      "Verifies CTL-54 (Langfuse hardening and client-side masking) and CTL-42 (residency). Done when: findings closed (P6-S04-AC1, "
      "AC2).",
      3, acs=[1, 2], deps=["T03"]),
    t("DOC", "Add the Langfuse variables to `.env.example` and write its operations runbook",
      "Add `LANGFUSE_HOST` and `LANGFUSE_SECRET_KEY` (backend LLD 11.2) to `.env.example`; `docs/operations/runbooks/langfuse.md` covers "
      "access, the residency check, the purge and erasure jobs and upgrades. Done when: reviewed (P6-S04-AC1, AC4).",
      1, acs=[1, 4], deps=["T04"], agent=OPS_AGENT),
    qa("Automate the Langfuse acceptance tests",
       "Residency check in CI against dev (AC1); `apps/backend/tests/integration/test_langfuse_tracing.py` asserting tags, redacted input "
       "and output, and failing if a raw phone number reaches the Langfuse test instance (AC2); erasure deletes a conversation's traces "
       "and a follow-up query finds none (AC3); the purge job removes traces older than 90 days (AC4); with Langfuse stopped turns slow by "
       "no more than 10 ms at p95 and the lost-trace count is reported (AC5). Done when: all pass.",
       8, deps=["T04", "T05"]),
)
