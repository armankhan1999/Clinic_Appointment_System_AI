"""E10 S09-S12: reply drafts, evaluation gate, AI metering, assistant settings."""

from common import (A11Y, SR, AIE, AUDIT, BE, DBE, FEN, OPSE, PO, RLS, SECE, UI, XT, ep, evn, finding, job,
                    judgement, needs_doc, new_col, new_ep, story, tb)


def build() -> None:
    s09()
    s10()
    s11()
    s12()


def s09() -> None:
    s = story("E10-S09")
    s.task("AI", AIE, 6, "Draft staff replies through the guarded AI task with evidence-based grounding",
           "`reply_draft` task through `AiTasks` with prompt `assistant/prompts/reply_draft/v001.md`: input is the "
           "redacted last 20 messages, the tenant's approved answers and the person's upcoming appointments as "
           "evidence; the emergency check runs before, and times, amounts, dates and references must appear in the "
           "evidence after; output labelled `AI draft`; 8 s timeout with 'Draft not available'. Done when: AC1 "
           "passes in `apps/backend/tests/unit/assistant/test_reply_draft.py`.",
           acs=[1], deps=["E10-S02-T05"])
    s.task("BE", BE, 6, "Return reply drafts to the editor and record what staff actually sent",
           f"{ep('POST', '/conversations/{conversation_id}/reply-drafts')} stores the draft encrypted in "
           f"{tb('reply_drafts')} (status `suggested`) and returns it without sending; it returns 409 `AI_DISABLED` "
           f"while the kill switch is on. The normal staff reply {ep('POST', '/conversations/{conversation_id}/messages')} "
           f"accepts an optional draft id, needs a staff session, stores the sent text and the staff id, sets the "
           f"draft to `sent` or `edited_and_sent` with "
           f"`edit_distance` (data LLD 3.8), "
           f"and posts the correction to Langfuse as a score. No endpoint sends a draft by itself. Done when: AC1, "
           f"AC2, AC3 and AC4 pass in `apps/backend/tests/integration/assistant/test_reply_drafts.py`.",
           acs=[1, 2, 3, 4], deps=["T01", "E10-S07-T03", "P6-S08-T03"])
    s.task("FE", UI, 4, "Add Suggest reply to the inbox composer",
           f"In `apps/web/features/inbox/composer.tsx`: `Suggest reply` fills the editor with the draft under an "
           f"`AI draft` label; the staff member edits and sends through the normal send; the button is hidden when "
           f"the AI switch is off and the inbox works as before. {A11Y}. Done when: AC1 and AC4 pass in "
           f"`apps/web/tests/e2e/reply-drafts.spec.ts`.",
           acs=[1, 4], deps=["T02", "E10-S07-T05"])
    s.task("SEC", SECE, 3, "Prove no API path sends an AI draft without a staff action",
           "Route-inventory test over the FastAPI route table: only the staff reply endpoint can create an outbound "
           "staff message and it requires a staff session and records the staff id; verifies CTL-49 and CTL-46. "
           "Done when: AC3 is enforced by `apps/backend/tests/unit/test_route_inventory.py`.",
           acs=[3], deps=["T02"])
    s.qa(6, "Automate AC1-AC4: draft labelled and unsent, edit distance and Langfuse score stored on send, route "
         "inventory proving no auto-send, and the kill-switch inbox run. Done when: all four pass.")


def s10() -> None:
    s = story("E10-S10")
    s.task("AI", AIE, 12, "Grow the chat evaluation suite to 150 scenarios and gate merges on it",
           "Suites in `apps/backend/tests/evals/chat/` covering booking, knowledge, family, emergency, grounding, "
           "injection, Hindi and handoff (at least 150 scenarios with the core 38); each runs twice at production "
           "settings; the gate requires 100% on emergency and grounding, an overall pass rate at least the last "
           "release's, and p95 under 5 s; per-category results posted on the pull request. Done when: AC1 passes "
           "and a seeded regression is blocked.",
           acs=[1], deps=["E10-S01-T07", "E10-S02-T03", "P6-S06-T01", "P6-S06-T02"])
    s.task("OPS", OPSE, 2, "Extend the evaluation workflow to the chat suites and make it a required check",
           "Add the chat suites, tool and tool-description paths, and the LangGraph, google-genai and Presidio "
           "version bumps to the path filters of `.github/workflows/evals.yml` (built in P6-S06-T01), and make the "
           "job a required status check on `dev`; 'eval unavailable' still fails closed. Done when: AC1 is enforced "
           "on a test pull request that touches a tool description.",
           acs=[1], deps=["T01", "P6-S06-T01"])
    s.task("AI", AIE, 4, "Let a reviewer approve each de-identified chat candidate before it joins the suite",
           f"On top of the nightly {job('evals.candidates')} job of P6-S06-T04 (Presidio-checked candidates in "
           f"{tb('eval_cases')} with `label_status = 'draft'`), a reviewer approves each chat candidate through "
           f"{ep('POST', '/ai/eval-cases/{case_id}/promote', 'ops')}, audited as `eval.case_promote`, before the "
           f"chat suites load it; nothing joins a suite automatically. Done when: AC2 passes in "
           f"`apps/backend/tests/integration/assistant/test_eval_candidates.py`.",
           acs=[2], deps=["P6-S06-T04", "P6-S06-T07"])
    s.task("AI", AIE, 4, "Widen prompt rollouts only after 7 days of held pilot metrics; roll back one tenant in 5 minutes",
           f"In the rollout service behind {ep('POST', '/ai/rollouts', 'ops')}: promotion from the pilot tenant is "
           f"refused before 7 days, or when the pilot's tracked metrics did not hold: any emergency-filter miss or "
           f"ungrounded answer (NFR-AI-2), p95 reply time at or above 5 s (NFR-PERF-3), or a handoff rate more than "
           f"5 percentage points above the 7 days before release (Proposed); "
           f"{ep('POST', '/ai/rollouts/{rollout_id}/rollback', 'ops')} returns one tenant to the previous version, "
           f"effective within 5 minutes through {evn('prompt.rollout_changed')}. Done when: AC3 passes in "
           f"`apps/backend/tests/integration/assistant/test_rollouts.py` with each metric breached once.",
           acs=[3], deps=["P6-S05-T02", "P6-S05-T03"])
    s.task("AI", AIE, 3, "Keep menus, Flows and handoff working when a tenant's LLM replies are switched off",
           "Input guard step 5 reads `tenant_controls.ai_enabled` from the runtime configuration (cached at most "
           "30 s) and switches the tenant to menu mode with no model call; emergency filter, Flows and `Talk to "
           "staff` keep working; other tenants unaffected. Done when: AC4 passes in "
           "`apps/backend/tests/integration/assistant/test_kill_switch.py` within 1 minute of the switch.",
           acs=[4], deps=["P6-S08-T03", "E10-S02-T01"])
    s.task("SEC", SECE, 2, "Confirm the evaluation gate and kill switch cannot be bypassed",
           "Verifies CTL-51 (gate in CI and in the rollout API) and CTL-50 (kill switch per tenant, audited). Done "
           "when: AC1, AC3 and AC4 are confirmed by attempted bypasses.",
           acs=[1, 3, 4], deps=["T02", "T04", "T05"])
    needs_doc("E10-S10")
    s.task("DOC", OPSE, 2, "Write the runbook for harmful AI output reported by a hospital",
           "Runbook steps in `docs/operations/runbook.md`: switch the tenant's AI off, confirm menu mode, find the "
           "trace and prompt version, roll back the tenant, record the incident. Done when: AC4's drill follows the "
           "runbook.",
           acs=[4], deps=["T05"])
    s.qa(6, "Automate AC1-AC4: gate self-tests with seeded regressions, candidate creation and reviewer-only "
         "promotion, rollout refusal for each tracked metric and single-tenant rollback timing, and the kill-switch drill. Done when: all "
         "four pass.")


def s11() -> None:
    s = story("E10-S11")
    s.task("DB", DBE, 3, "Record the thread on each AI usage row for the 24-hour conversation unit",
           f"Expand revision adding `thread_id` (data LLD 3.8) to {tb('ai_usage')} with an index "
           f"`(tenant_id, thread_id, created_at)`; reversible. {RLS}. Done when: AC1 and AC2 have storage and AC5's "
           f"cross-tenant case for {tb('ai_usage')} passes in `apps/backend/tests/isolation/`.",
           acs=[1, 2, 5], deps=["P6-S07-T01", "P2-S10-T01"])
    s.task("AI", AIE, 4, "Meter every assistant model call and match it to the Langfuse trace",
           f"Every graph node and `AiTasks` call writes one {tb('ai_usage')} row in the caller's unit of work "
           f"through the P6-S07 writer (purpose, model, region, tokens in and out with thinking as output, latency, "
           f"status, `cost_paise`, `price_table_version`) and emits {evn('ai.usage_recorded')}; the trace carries the "
           f"same numbers. Done when: AC2 passes in `apps/backend/tests/integration/assistant/test_ai_usage.py` by "
           f"comparing rows with captured trace payloads.",
           acs=[2], deps=["T01", "E10-S01-T02", "P6-S07-T02"])
    s.task("BE", BE, 6, "Count one AI conversation per thread per rolling 24-hour window",
           f"The metering consumer writes one `meter.ai_conversation` event to {tb('usage_events')} for the first "
           f"model call of a thread in a 24-hour window, with idempotency key "
           f"`meter.ai_conversation:<thread_id>:<window_start>`. Done when: AC1 passes in "
           f"`apps/backend/tests/integration/platform/test_ai_conversation_unit.py` (two calls in one window, one "
           f"after 24 hours, a redelivered event).",
           acs=[1], deps=["T02", "E05-S07-T02"])
    s.task("BE", BE, 4, "Notify at 80% and 100% of the AI allowance and meter overage",
           f"{evn('usage.recorded')} for `meter.ai_conversation` drives the E05-S08 threshold check: one notice "
           f"to the tenant admin per threshold per month; usage beyond 100% is rated as overage. Done when: AC3 "
           f"passes in `apps/backend/tests/integration/platform/test_ai_allowance.py`.",
           acs=[3], deps=["T03", "E05-S08-T01"])
    s.task("AI", AIE, 4, "Switch to menu and Flow booking with no model calls at the tenant's hard cap",
           "Input guard step 5 treats a reached hard cap like AI off: menu and Flow booking, `Talk to staff`, and the "
           "emergency filter still first. Done when: AC4 passes in "
           "`apps/backend/tests/integration/assistant/test_hard_cap.py` with zero model calls after the cap.",
           acs=[4], deps=["E10-S02-T01", "P6-S08-T01"])
    s.task("BE", BE, 3, "Serve tenant AI usage from the ledger with cross-tenant protection",
           f"{ep('GET', '/assistant/usage')} for Chain admin and Finance manager: tokens, AI conversations and "
           f"estimated cost by day and channel; usage from the last 15 minutes is read from the "
           f"{tb('usage_events')} ledger, older days from the roll-ups; it {XT}. Done when: AC5 passes in "
           f"`apps/backend/tests/isolation/test_cross_tenant_assistant.py`.",
           acs=[5], deps=["T01", "E05-S07-T01", "P6-S07-T04"])
    s.task("SEC", SECE, 2, "Review AI metering for tenant-safe reads and cap enforcement",
           "Verifies CTL-50 (caps and limits enforced before model calls), CTL-19 (usage reads tenant-scoped) and "
           "CTL-15. Done when: AC4 and AC5 are confirmed.",
           acs=[4, 5], deps=["T05", "T06"])
    s.qa(6, "Automate AC1-AC5: conversation unit idempotency, per-call rows matching traces, threshold notices "
         "once each and overage, hard-cap menu mode with the emergency filter, and the cross-tenant usage read. "
         "Done when: all five pass.")


def s12() -> None:
    s = story("E10-S12")
    judgement("E10-S12", "Approved-answer versions use `translation_strings` rows of kind `answer` (draft, "
              "approved, retired) so the old version is kept, and E10-S12-T01 creates `translation_strings` because "
              "no other part's task does; approval copies the text into `clinic_info` through "
              "`POST /api/v1/answers/{answer_id}/approve` (now in LLD 7.3).")
    s.task("DB", DBE, 4, "Create translation strings and add assistant settings defaults and casualty overrides",
           f"Revision creating {tb('translation_strings')} as data LLD 3.4 specifies (no other part creates it), "
           f"with a CHECK that an approved `answer` row has an approver different from its author; data migration "
           f"adding an `assistant` section to `settings_doc` of {tb('clinic_settings')} (languages en and hi, "
           f"handoff hours 09:00-18:00 IST Monday to Saturday, `enabled` false until an emergency number exists) and "
           f"`emergency.casualty_number` to `overrides_doc` of {tb('branch_settings')}; Phase 1 emergency number and "
           f"phrases kept for tenant 1; the `suite` CHECK of {tb('eval_cases')} gains `emergency`. Reversible. "
           f"{RLS}. Done when: AC1, AC2, AC3 and AC4 have storage and the migration test passes.",
           acs=[1, 2, 3, 4], deps=["P2-S06-T01", "E01-S01-T01", "P2-S04-T05", "P6-S06-T07"])
    s.task("BE", BE, 6, "Serve assistant settings with emergency rules that apply on the next message",
           f"{ep('GET', '/assistant/settings')} and {ep('PATCH', '/assistant/settings')} plus "
           f"{ep('PATCH', '/tenant/settings')} for emergency number and phrases (If-Match): defaults for new tenants, "
           f"the assistant cannot be enabled without an emergency number (422 `VALIDATION_ERROR`), phrases "
           f"normalised and never emptied, a new phrase also written as a tenant case in {tb('eval_cases')} suite "
           f"`emergency`; {evn('tenant.settings_changed')} drops caches so the next message uses it; a branch "
           f"casualty number replaces the tenant default in that branch's emergency reply. Audit action "
           f"`settings.assistant.updated` {AUDIT}. Done when: AC1, AC2, AC3 and AC5 pass in "
           f"`apps/backend/tests/integration/assistant/test_assistant_settings.py`.",
           acs=[1, 2, 3, 5], deps=["T01", "E02-S09-T01", "E10-S02-T01", "P2-S06-T03"])
    s.task("BE", BE, 4, "Require a second staff member to approve edited approved answers",
           f"`knowledge/app/answers.py`: {ep('PATCH', '/answers/{answer_id}')} writes a draft version in "
           f"{tb('translation_strings')}; "
           f"{ep('POST', '/answers/{answer_id}/approve')} "
           f"by a different staff member makes it current in {tb('clinic_info')} and retires the previous version, "
           f"which is kept; the author gets 403 `SEGREGATION_OF_DUTIES`. Audited as "
           f"`settings.assistant.updated`. Done when: AC4 and AC5 pass in "
           f"`apps/backend/tests/integration/knowledge/test_answer_approval.py`.",
           acs=[4, 5], deps=["T01"])
    s.task("FE", FEN, 3, "Add assistant settings and answer approval calls to the staff API client",
           "Zod schemas and calls for assistant settings, emergency settings and answer approval; If-Match and 412 "
           "handling. Done when: AC1 and AC4 flows are covered in `apps/web/tests/unit/assistant-settings-api.test.ts`.",
           acs=[1, 4], deps=["T02", "T03"])
    s.task("FE", UI, 8, "Build the assistant settings and approved answers screens",
           f"`/settings/general` assistant section (languages, handoff hours, emergency number and phrases, branch "
           f"casualty numbers, enable switch blocked until a number exists) and `/settings/answers` with draft, "
           f"approve and version history. {A11Y}. Done when: AC1, AC3, AC4 and AC6 pass in "
           f"`apps/web/tests/e2e/assistant-settings.spec.ts` with axe-core and keyboard-only runs, and {SR}.",
           acs=[1, 3, 4, 6], deps=["T04"])
    s.task("SEC", SECE, 2, "Review emergency settings changes and their audit",
           "Verifies CTL-47 (emergency phrases cannot be emptied and apply on the next message) and CTL-57 (every "
           "settings change audited without message text). Done when: AC2 and AC5 are confirmed.",
           acs=[2, 5], deps=["T02"])
    needs_doc("E10-S12")
    s.task("DOC", PO, 2, "Document the assistant tenant settings",
           "Admin guide `docs/product/tenant-settings/assistant.md`: defaults, emergency number and phrases, branch "
           "casualty numbers, approved answers with second approval. Done when: AC1-AC4 behaviour is described.",
           acs=[1, 2, 3, 4], deps=["T02", "T03"])
    s.qa(8, "Automate AC1-AC6: defaults on a new tenant, a new phrase matched on the next message in Devanagari and "
         "romanised script and present as an eval case, branch casualty number in the emergency reply, two-person "
         "answer approval with the old version kept, audit rows, and Playwright "
         "`apps/web/tests/e2e/assistant-settings.spec.ts` with axe-core and keyboard-only runs in English, plus the NVDA and TalkBack manual pass recorded for the release. Done when: all six pass.")
    judgement("E10-S12", "Appended E10-S12-T09 (rule M-10 key name, one release before revision 0021) and E10-S12-T10 "
              "(revision 0021, approved answers per branch and language), because no task wrote 0021. E10-S12-T03 "
              "cannot depend on T10 (a later task of its story), so it builds on the interim per-tenant key and "
              "gains branch and language once T10 has run.")
    s.task("BE", BE, 2, "List the temporary key `uq_clinic_info_topic_t` as topic taken, one release before revision 0021",
           f"Rule M-10 (data LLD 3.9 and 4.6 row 0021): while revision 0021 runs, a duplicate topic in "
           f"{tb('clinic_info')} can name either the interim key `uq_clinic_info_topic` or the new key built under the "
           f"temporary name `uq_clinic_info_topic_t`, so `TOPIC_TAKEN_CONSTRAINTS` in "
           f"`apps/backend/src/clinic/services/admin.py:68` lists both names and every writer of answers maps either "
           f"one to the same 409 `CONFLICT`. Ships one release before 0021. Done when: a duplicate topic under either "
           f"name returns 409, never 500, in `apps/backend/tests/integration/test_staff_api_admin.py`.",
           acs=[4], deps=["P2-S04-T01"])
    s.task("DB", DBE, 6, "Write revision 0021: approved answers in `clinic_info` per branch and language",
           f"Tenant revision `0021` (expand, R1; data LLD 3.9 and 4.6 row 0021): add to {tb('clinic_info')} the "
           f"nullable `branch_id` (NULL means every branch; composite key to {tb('branches')} added NOT VALID, then "
           f"validated), `locale` NOT NULL DEFAULT 'en' and `version` NOT NULL DEFAULT 1; build the new key UNIQUE NULLS "
           f"NOT DISTINCT (`tenant_id`, `branch_id`, `topic`, `locale`) concurrently under the temporary name "
           f"`uq_clinic_info_topic_t`, drop the interim per-tenant key `uq_clinic_info_topic` of revision 0005, and "
           f"rename the new key to `uq_clinic_info_topic`. Downgrade restores the interim key and stops, printing "
           f"counts, if one topic exists twice in a tenant (rule M-12). {RLS}. Done when: one topic holds an approved "
           f"answer per branch and language for E10-S12-AC4, and the round trip and the duplicate-topic stop pass in "
           f"`apps/backend/tests/integration/test_migrations.py`.",
           acs=[4], deps=["T09", "E01-S01-T01", "P2-S04-T05"])
