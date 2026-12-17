"""P6 AI platform and LLMOps: stories S05-S08."""

from common import AI_AGENT, BE_AGENT, OPS_AGENT, UI, qa, story, t

story(
    "P6-S05",
    t("AI", "Keep prompts as versioned files with a content hash and a change log",
      "`apps/backend/src/clinic/assistant/prompts/<prompt_key>/v<NNN>.md` with front matter (model tier, temperature, maximum output "
      "tokens, tool set, required eval suites), replacing `PROMPT_VERSION` in `agent/prompt.py:8`; the version hash covers the text, tool "
      "names, descriptions and JSON schemas and the front matter; a CI step appends author and eval run ID to the prompt change log. Done "
      "when: a merged prompt change gets a new version ID and change-log entry (P6-S05-AC1).",
      6, acs=[1], deps=["P6-S02-T01"]),
    t("BE", "Register versions at deploy and promote them through canary, 10% and all",
      "The deploy job registers new versions in `platform.prompt_versions` (status `evaluated`); `POST /api/ops/v1/ai/rollouts` (backend "
      "LLD 7.5) creates or promotes a rollout through the stages canary tenant, 10% of tenants, all, refusing a version whose eval gate "
      "did not pass; `PromptRegistry.prompt_for(tenant, key)` resolves tenant rollout, then percentage, then last completed; each "
      "promotion writes audit `prompt.rollout_promoted`. Done when: P6-S05-AC2 passes.",
      8, acs=[2], deps=["T01", "T08", "P6-S02-T03"]),
    t("BE", "Roll back a bad rollout for every tenant within 60 seconds",
      "`POST /api/ops/v1/ai/rollouts/{rollout_id}/rollback` marks it `rolled_back` and emits `prompt.rollout_changed`; the registry cache "
      "(30 s) is dropped on that event so every tenant runs the previous version within 60 s; earlier versions stay in the image. Done "
      "when: P6-S05-AC3 passes.",
      4, acs=[3], deps=["T02"]),
    t("AI", "Record the prompt version and model on every trace, run and audit row of an AI action",
      "Add prompt version id and model to `agent_runs`, `ai_usage`, audit entries of AI actions and Langfuse traces (backend LLD 9.9). "
      "Done when: P6-S05-AC4 passes.",
      3, acs=[4], deps=["T02", "P6-S04-T03"]),
    t("SEC", "Review prompt governance and rollout controls",
      "Verifies CTL-51 (prompt and model governance with evaluation gates): only evaluated versions roll out, tenants cannot edit prompt "
      "text, rollbacks are fast and audited. Done when: findings closed (P6-S05-AC2, AC3).",
      2, acs=[2, 3], deps=["T03"]),
    t("DOC", "Document the prompt change process and the rollout endpoints",
      "Add the rollout and rollback endpoints to `docs/api/ops-api.md` and a prompt-change guide (file layout, versioning, eval gate, "
      "stages, rollback). Done when: reviewed (P6-S05-AC1, AC2, AC3).",
      2, acs=[1, 2, 3], deps=["T03"], agent=AI_AGENT),
    qa("Automate the prompt versioning acceptance tests",
       "`apps/backend/tests/integration/test_prompt_registry.py`: a changed prompt file gets a new version ID and a change-log entry with "
       "author and eval run ID (AC1); promotion to the canary tenant and to 10% affects only tenants in the stage and is audited (AC2); a "
       "rollback puts every tenant on the previous version within 60 s (AC3); traces, runs and audit rows show the prompt version and "
       "model (AC4). Done when: all pass.",
       6, deps=["T04", "T05"]),
    t("DB", "Create `platform.prompt_versions` and `platform.prompt_rollouts` in R0",
      "Added in the update pass (no task in any part created them): both tables in platform revision p005 (data LLD 3.2 and 4.9), "
      "after p002 to p004, which were already tested when this task started. `prompt_versions`: `prompt_key`, `version`, `content_sha256`, "
      "`source_ref`, `status` (`draft`, `evaluated`, `approved`, `retired`), `eval_report_ref`, `approved_by_operator_id`, unique "
      "(prompt_key, version); `prompt_rollouts`: `prompt_version_id`, `tenant_id` (NULL means every tenant), `percent` CHECK 0-100, "
      "`status` (`planned`, `active`, `paused`, `completed`, `rolled_back`), start and end times. RLS template T3 (runtime read, "
      "`ops_all` write); no patient data, so the platform column allow-list passes. Reversible. P6-S02-T03 and P6-S05-T02 use them. "
      "Done when: the revision round-trips, the platform schema lint passes and P6-S05-AC1 to AC3 have their storage.",
      3, acs=[1, 2, 3], deps=["P3-S01-T02", "P2-S01-T04"]),
)

story(
    "P6-S06",
    t("OPS", "Run the eval gate in CI against Vertex `asia-south1` and block merges when it cannot run",
      "`.github/workflows/evals.yml` triggered by changes to prompts, `routing.models` or agent-graph files: authenticates to GCP through "
      "workload identity federation from GitHub OIDC (a separate provider in the P6-S01 pool, limited to this repository), runs every "
      "suite against Vertex in `asia-south1`, posts scores per category on the pull request, and is a required status check; if Vertex is "
      "unreachable the job fails with 'eval unavailable' and never passes by default. Done when: P6-S06-AC1 and AC5 hold.",
      6, acs=[1, 5], deps=["P6-S01-T01"]),
    t("AI", "Score suites with two runs per scenario and block below the accepted baseline",
      "Extend `apps/backend/tests/integration/eval_harness.py` and `eval_report.py`: each scenario runs at least twice (Proposed) and "
      "passes only if both runs pass; the gate blocks when the overall score is below the last accepted baseline (31/38 at production "
      "settings, AEV-PROD-06) or any emergency, medical-advice refusal or prompt-injection scenario fails. Done when: P6-S06-AC2 and AC4 "
      "are enforced.",
      8, acs=[2, 4], deps=["T01"]),
    t("AI", "Add the Hindi suite now and register slots for the family, WhatsApp and department suites",
      "Author the Hindi scenarios under `apps/backend/tests/evals/hindi/` and a suite registry so the family booking (E06), WhatsApp "
      "(E03) and department guide (E01-S10) suites join the gate as those features land; the 38-scenario suite and the Hindi suite gate "
      "R0. Done when: the gate runs every registered suite and reports per category (P6-S06-AC1).",
      8, acs=[1], deps=["T02"]),
    t("AI", "Feed reviewer-approved staff corrections into the regression set nightly",
      "Job `evals.candidates` (nightly): reads staff corrections captured as Langfuse scores, keeps those approved by a reviewer, redacts "
      "them with the P6-S03 pipeline and inserts them into `eval_cases` (P6-S06-T07) so the next gate run includes them. Done when: P6-S06-AC3 passes.",
      6, acs=[3], deps=["T02", "T07", "P6-S04-T03", "P6-S03-T01"]),
    t("SEC", "Review the eval gate for bypasses",
      "Verifies CTL-51 (evaluation gates): the check is required on protected branches, cannot be skipped by path tricks, and 'eval "
      "unavailable' never passes. Done when: findings closed (P6-S06-AC2, AC5).",
      2, acs=[2, 5], deps=["T02"]),
    qa("Automate the eval gate acceptance tests",
       "`apps/backend/tests/unit/test_eval_gate.py` with recorded model responses: a prompt-change PR triggers all suites and posts "
       "per-category scores (AC1, workflow dry run); a score below 31/38 or one failed emergency, refusal or injection scenario blocks "
       "(AC2); an approved correction appears redacted in the next run's set (AC3); a scenario passing once and failing once counts as "
       "failed (AC4); a simulated Vertex outage blocks with 'eval unavailable' (AC5). Done when: all pass.",
       6, deps=["T03", "T04", "T05"]),
    t("DB", "Create `eval_cases` in R0 for the regression set",
      "Added in the update pass: the nightly corrections job (P6-S06-T04, R0) writes `eval_cases`, which data LLD 4.6 schedules in "
      "revision 0019 (R1). Create `clinic.eval_cases` born final (rule M-11) in an R0 tenant revision as data LLD 3.8 specifies: "
      "`suite`, `source_kind`, `source_id`, `patient_id` (only to find the case on erasure), encrypted `input_redacted_ct` and "
      "`expected_ct` with `enc_key_version`, `label_status` (`draft`, `approved`, `retired`), `approved_by`; RLS template T1 with "
      "FORCE, `uq_eval_cases_tenant_id_id`, indexes leading with `tenant_id`. The CHECK lists also allow the patient-assistant "
      "regression suite and Langfuse staff corrections as a source kind (names to add to data LLD 3.8). Revision 0019 then skips "
      "the table and E10-S01-T01 depends on this task instead of creating it. Reversible. Done when: the tenancy lint and the "
      "cross-tenant suite pass for the table and P6-S06-AC3 has its storage.",
      3, acs=[3], deps=["P2-S04-T05"]),
)

story(
    "P6-S07",
    t("DB", "Create `ai_usage` and add Vertex AI rates to the provider rate cards",
      "Revision 0019's `ai_usage` (data LLD 3.8) with RLS template T1 and an index leading with `tenant_id` (E10-S11-T01 later adds "
      "`thread_id`), and Vertex AI rows per model and Region, with version and paise conversion rule, in `platform.provider_rate_cards` "
      "(the versioned rate-card table of E05-S07; RENAMES.md replaces the earlier `ai_price_versions` name). Done when: the tenancy lint "
      "passes and P6-S07-AC1 can record the rate-card version and paise.",
      4, acs=[1], deps=["P2-S04-T05", "E05-S07-T01"]),
    t("AI", "Record one usage event per model call from the response's token counts",
      "In the provider boundary: after each call write one `ai_usage` row (tenant, branch, feature, model, Region, input and output tokens "
      "as the response reports them with thinking tokens as output, audio seconds, latency, status) in the caller's unit of work plus "
      "`ai.usage_recorded`; `Metering.record_usage` (E05-S07-T02) copies it to `platform.usage_events` as `meter.ai_token` with "
      "`attributes.purpose`, the rate-card version and the cost in integer paise. A failed or timed-out call the provider still bills is recorded with status `failed`; one that reports no tokens "
      "writes nothing. The response field names in google-genai 3.9.0 are Not verified. Done when: P6-S07-AC1 and AC2 pass.",
      6, acs=[1, 2], deps=["T01", "P6-S02-T01", "E05-S07-T02"]),
    t("BE", "Reconcile the usage ledger with the monthly GCP billing export",
      "Job `usage.reconcile_providers` (backend LLD 8.5): loads the Vertex AI lines of the monthly GCP billing export and compares cost "
      "with the ledger; a difference above 2% (Proposed) opens a reconciliation ticket with the figures. Done when: P6-S07-AC3 passes.",
      6, acs=[3], deps=["T02"]),
    t("BE", "Show a tenant admin only their own AI usage and cost",
      "`GET /api/v1/tenant/usage` (backend LLD 7.3) with an AI meter filter returning conversations and costs for the caller's tenant only "
      "(RLS plus explicit tenant filter); other tenants' ids return 404. Done when: P6-S07-AC4 passes.",
      3, acs=[4], deps=["T02"]),
    t("SEC", "Review AI cost data for tenant isolation",
      "Verifies CTL-50 (token, time and cost budgets) and CTL-15 (authorization): usage views are tenant-scoped and usage rows hold no "
      "prompt text. Done when: findings closed (P6-S07-AC4).",
      2, acs=[4], deps=["T04"]),
    t("DOC", "Document the AI usage view in the usage endpoint",
      "Add the AI meter filter and fields of `GET /api/v1/tenant/usage` to `docs/api/staff-api.md`. Done when: matches the OpenAPI "
      "document (P6-S07-AC4).",
      1, acs=[4], deps=["T04"], agent=BE_AGENT),
    qa("Automate the AI metering acceptance tests",
       "`apps/backend/tests/integration/test_ai_metering.py` with a model double returning usage metadata: exact counts, price version and "
       "integer paise on one event (AC1); a billed failure recorded as `failed` and a zero-token failure writing nothing (AC2); a fixture "
       "billing export 3% off opens a ticket and 1% off does not (AC3); a tenant admin sees only their own usage and another tenant's id "
       "returns 404 (AC4). Done when: all pass.",
       6, deps=["T03", "T05"]),
)

story(
    "P6-S08",
    t("AI", "Limit AI calls per tenant per minute and by daily token budget, falling back to the button menu",
      "Valkey buckets (`shared/ratelimit.py`, P2-S08) for model calls per minute (60, Proposed) and a daily token budget per tenant from "
      "the plan; a turn over the limit waits up to 10 s, then answers with the button menu and a 'Talk to staff' option; the emergency "
      "filter still runs. Done when: P6-S08-AC1 passes.",
      6, acs=[1], deps=["P2-S08-T02", "P6-S07-T02"]),
    t("BE", "Alert billing contacts and the chain admin at 80% of the monthly AI allowance",
      "The usage roll-up checks AI usage against the allowance once per threshold per month and, at 80%, emails the tenant's billing "
      "contacts (`platform.billing_entities`, E05-S06-T02) and chain admin through the staff notifier and shows an in-console notice. Done when: P6-S08-AC2 passes.",
      4, acs=[2], deps=["P6-S07-T02", "E05-S06-T02"]),
    t("BE", "Switch AI off for a tenant in one step, by the chain admin or a platform operator",
      "`POST /api/v1/assistant/kill-switch` (chain admin, re-auth) and `POST /api/ops/v1/tenants/{tenant_id}/ai/kill-switch` (operator, "
      "re-auth) set `platform.tenant_controls.ai_enabled` with a reason; runtime configuration is cached at most 30 s so the switch takes "
      "effect within 60 s (NFR-AI-4); audit `ai.kill_switch_changed`; an operator's switch notifies the tenant's admins with the reason; "
      "other tenants are unaffected. Done when: P6-S08-AC3 and AC4 pass.",
      6, acs=[3, 4], deps=["P2-S01-T01", "P3-S01-T04", "P3-S08-T03"]),
    t("AI", "Serve button booking and handoff with AI off, and resume from the checkpoint when it is back on",
      "With `ai_enabled` false the turn runner makes no model call and serves button-based booking, Flows and handoff, with the emergency "
      "filter still running; when switched on, the next message resumes the conversation from its Postgres checkpoint (checkpointer from E10-S01-T02). Done "
      "when: P6-S08-AC3 and AC5 pass.",
      4, acs=[3, 5], deps=["T03", "E10-S01-T02"]),
    t("FE", "Design the AI switch and the 80% allowance notice in the staff console",
      "AI on/off control with reason and re-authentication in the console settings (`/settings/ai`, not yet in frontend LLD 12.5) and the "
      "in-console 80% notice; data hooks call the kill-switch endpoint and read entitlement and usage state. Done when: axe passes and "
      "Playwright covers switching (P6-S08-AC2, AC3).",
      4, acs=[2, 3], deps=["T02", "T03"], agent=UI),
    t("SEC", "Review AI limits and the kill switch",
      "Verifies CTL-50 (token, time and cost budgets; kill switch): limits cannot be bypassed per conversation, the switch is audited and "
      "scoped to one tenant. Done when: findings closed (P6-S08-AC3, AC4).",
      2, acs=[3, 4], deps=["T03"]),
    t("DOC", "Document the AI switch, limits and allowance notices for hospitals and operators",
      "Add the kill-switch endpoints to `docs/api/staff-api.md` and `docs/api/ops-api.md`, and an admin guide section on what keeps "
      "working with AI off and how limits and the 80% notice work. Done when: reviewed (P6-S08-AC1, AC3, AC4).",
      1, acs=[1, 3, 4], deps=["T03"], agent=BE_AGENT),
    qa("Automate the AI limits and kill-switch acceptance tests",
       "`apps/backend/tests/integration/test_ai_limits.py` and `apps/web/tests/e2e/ai-switch.spec.ts`: over 60 calls per minute a turn "
       "waits up to 10 s then gets the menu and 'Talk to staff' (AC1); crossing 80% sends the emails and shows the notice once (AC2); the "
       "chain admin's switch stops model calls within 60 s, button booking and handoff work and it is audited (AC3); an operator's switch "
       "tells tenant A's admins the reason and tenant B keeps AI (AC4); switching back on resumes from the checkpoint (AC5). Done when: "
       "all pass.",
       8, deps=["T04", "T05", "T06"]),
)
