"""E10 S05-S08: languages, regional languages, handoff inbox, checkpoint resume."""

from common import (A11Y, SR, AIE, AUDIT, BE, DBE, FEN, OPSE, PO, RLS, SECE, UI, XT, ep, evn, finding, job,
                    judgement, needs_doc, new_col, story, tb)


def build() -> None:
    s05()
    s06()
    s07()
    s08()


def s05() -> None:
    s = story("E10-S05")
    s.task("AI", AIE, 6, "Reply in the patient's language and script and keep it for the conversation",
           "`assistant/app/locale.py` detects Devanagari Hindi, romanised Hindi and English per message and keeps "
           "the conversation's locale on the account holder unless the patient switches; output guard step 5 checks "
           "the reply's script and language, regenerates once with a stricter instruction, then sends the fixed "
           "fallback in the right language. Done when: AC1 passes in "
           "`apps/backend/tests/unit/assistant/test_locale.py` and the Hindi eval cases for script matching.",
           acs=[1], deps=["E10-S01-T02", "E10-S02-T03"])
    s.task("BE", BE, 6, "Serve fixed texts only from staff-approved translations, with English as the stand-in",
           f"`platform/app/texts.py`: fixed texts (confirmations, errors, emergency reply, handoff messages) are "
           f"read from {tb('translation_strings')} kind `message_phrase` with status `approved` for the locale; a "
           f"new English text creates a Hindi `machine_draft` through the `translation_draft` task, marked "
           f"`pending approval`, and until approval the English text is sent with a staff note. Endpoints "
           f"{ep('GET', '/tenant/texts')}, {ep('POST', '/tenant/texts')} and "
           f"{ep('POST', '/tenant/texts/{text_id}/approve')} (an approver who is the author gets 403 `SEGREGATION_OF_DUTIES`). Done when: AC2 and AC3 "
           f"pass in `apps/backend/tests/integration/platform/test_fixed_texts.py`.",
           acs=[2, 3], deps=["P2-S06-T02", "E10-S02-T05", "E10-S12-T01"])
    s.task("AI", AIE, 3, "Draft Hindi translations of fixed texts with placeholders preserved",
           "`translation_draft` task through `AiTasks` with prompt `assistant/prompts/translation_draft/v001.md` "
           "(flash-lite, 15 s, 'Translation unavailable' on timeout); the grounding function rejects a draft whose "
           "placeholders, numbers or times differ from the English text. Done when: AC3 passes in "
           "`apps/backend/tests/unit/assistant/test_translation_draft.py`.",
           acs=[3], deps=["E10-S02-T05"])
    s.task("AI", AIE, 4, "Gate the Hindi assistant on a 40-scenario Hindi suite within 5 points of English",
           "At least 40 Hindi scenarios (Devanagari and romanised) in `apps/backend/tests/evals/languages/hi/`, run "
           "twice at production settings; the gate compares with the English subset and, below English minus 5 "
           "points, keeps Hindi on its previous prompt version through the per-language rollout. Done when: AC4 "
           "passes in CI and a seeded weaker Hindi prompt is held back.",
           acs=[4], deps=["E10-S01-T07"])
    s.task("FE", FEN, 3, "Add tenant text and approval calls to the staff API client",
           "Zod schemas and calls for texts and approval in `apps/web/lib/api/`; query keys per locale; problem "
           "codes mapped. Done when: AC3 flows are covered in `apps/web/tests/unit/texts-api.test.ts`.",
           acs=[3], deps=["T02"])
    s.task("FE", UI, 6, "Build the translation approval screen",
           f"`/settings/translations` in `apps/web/features/settings/translations/`: English and Hindi side by side, "
           f"status shown as `Pending approval` or `Approved` in text with an icon, approve action for a second "
           f"person, a note where the English stand-in is in use. {A11Y}. Done when: AC3 and AC5 pass in "
           f"`apps/web/tests/e2e/translations.spec.ts` with axe-core and keyboard-only runs, and {SR}.",
           acs=[3, 5], deps=["T05"])
    s.task("SEC", SECE, 2, "Confirm no machine translation reaches patients before approval",
           "Verifies CTL-49 (unapproved drafts never served) and CTL-46 (translation inputs carry no patient data). "
           "Done when: AC2 and AC3 are confirmed by inspecting outbound messages for a tenant with pending drafts.",
           acs=[2, 3], deps=["T02", "T03"])
    s.qa(6, "Automate AC1-AC5: locale and script tests, fixed-text source tests, pending-approval stand-in test, "
         "Hindi eval gate, and Playwright `apps/web/tests/e2e/translations.spec.ts` with axe-core and keyboard-only "
         "runs in English (staff screens add Hindi in R2), plus the NVDA and TalkBack manual pass recorded for the "
         "release. Done when: all five pass.")


def s06() -> None:
    s = story("E10-S06")
    judgement("E10-S06", "Language certification is read from the latest passing language-suite run in the P6-S06 "
              "evaluation run store (`GET /api/ops/v1/ai/eval-runs`), not a new table.")
    s.task("BE", BE, 4, "Refuse regional languages without the plan feature or a passed evaluation",
           f"Enabling a locale through {ep('PATCH', '/assistant/settings')} checks plan feature `F10.regional` "
           f"(403 `FEATURE_NOT_IN_PLAN`, backlog `feature_not_in_plan`) and the language's certification from the "
           f"evaluation run store (409 `LANGUAGE_NOT_CERTIFIED`, backlog `language_not_certified`). Done when: AC2 "
           f"and AC3 pass in `apps/backend/tests/integration/assistant/test_language_enablement.py`.",
           acs=[2, 3], deps=["E10-S12-T02", "P2-S07-T02"])
    s.task("AI", AIE, 6, "Converse in an enabled regional language and fall back for disabled ones",
           "Locale detection for the first-wave languages (Marathi first; Tamil, Telugu, Bengali, Kannada and "
           "Gujarati Proposed), including Marathi versus Hindi in Devanagari; fixed texts from the approved set for "
           "that locale; a message in a language the tenant has not enabled gets a reply in the tenant's default "
           "language listing the enabled ones. Done when: AC1 and AC4 pass in "
           "`apps/backend/tests/unit/assistant/test_regional_locale.py` and the Marathi eval cases.",
           acs=[1, 4], deps=["E10-S05-T01"])
    s.task("AI", AIE, 6, "Build the per-language evaluation subsets that certify a regional language",
           "Harness in `apps/backend/tests/evals/languages/<locale>/` with at least 40 scenarios per language "
           "(Marathi set written first), pass rule within 5 points of English, results recorded per language in the "
           "evaluation run store. Done when: AC2's certification signal exists for Marathi and an uncertified "
           "language is reported as such.",
           acs=[2], deps=["E10-S05-T04"])
    s.task("SEC", SECE, 2, "Confirm entitlement and certification checks are server-side",
           "Verifies CTL-03 (plan entitlement in the service layer) and CTL-51 (certification gate). Done when: AC2 "
           "and AC3 refusals are reproduced through the API directly, not only the UI.",
           acs=[2, 3], deps=["T01"])
    needs_doc("E10-S06")
    s.task("DOC", PO, 2, "Document how hospitals enable regional languages",
           "Admin guide `docs/product/tenant-settings/assistant-languages.md`: plan requirement, certification, the "
           "first-wave list and fallback behaviour. Done when: AC1-AC4 behaviour is described.",
           acs=[1, 2, 3, 4], deps=["T01"])
    s.qa(6, "Automate AC1-AC4: Marathi conversation with approved fixed texts, refusal codes for uncertified and "
         "unentitled languages, and the fallback reply for a disabled language. Done when: all four pass.")


def s07() -> None:
    s = story("E10-S07")
    s.task("DB", DBE, 6, "Extend handoff tickets and create the call and summary tables of revision 0015",
           f"Revision `0016` on {tb('handoff_tickets')}: `conversation_id`, `work_queue_id`, `priority`, "
           f"`assigned_staff_user_id`, `claimed_at`, `sla_due_at`, `sla_breached_at`, `summary_id`, reasons widened "
           f"to include `patient_requested`, `agent_failed`, `identity_review` and `other`, "
           f"`ix_handoff_tickets_queue` and the open-per-patient unique index. Revision `0015` creates "
           f"{tb('calls')}, {tb('call_transfers')}, {tb('callbacks')} and {tb('interaction_summaries')} born final "
           f"as data LLD 3.7 specifies, because `summary_id` references `interaction_summaries` and no other part's "
           f"task creates these tables (E11 and E12 fill them from R2). Reversible. {RLS}. Done when: AC1, AC3 and "
           f"AC6 have schema support and the cross-tenant cases for the five tables pass in "
           f"`apps/backend/tests/isolation/`.",
           acs=[1, 3, 6], deps=["P2-S04-T05", "E03-S01-T01", "E06-S01-T01", "P2-S10-T01"])
    s.task("BE", BE, 8, "Serve the handoff inbox with SLA timers, breach alerts and holder grouping",
           f"`channels/app/inbox.py`: {ep('GET', '/inbox')} (cursor, filters by channel, status, assignee, branch) "
           f"and {ep('GET', '/conversations/{conversation_id}/messages')} (last 20); items carry channel, person "
           f"name and relationship, reason and an SLA due time from the tenant's target (default 15 minutes in "
           f"handoff hours) set as a `scheduled_jobs` timer fired by {job('timers.fire_due')}; a breach sets "
           f"`sla_breached_at`, notifies the branch supervisor through P4-S07 and is counted; "
           f"{evn('handoff.requested')} reaches the SSE `inbox` topic within 5 s; items of one account holder on "
           f"WhatsApp and web chat are grouped. Every read {XT}. Done when: AC1, AC3, AC5 and AC6 pass in "
           f"`apps/backend/tests/integration/channels/test_handoff_inbox.py`.",
           acs=[1, 3, 5, 6], deps=["T01", "P4-S08-T02", "P4-S07-T01", "P8-S04-T02", "E10-S01-T04"])
    s.task("BE", BE, 6, "Let staff claim, reply through the original channel and release a chat",
           f"{ep('POST', '/conversations/{conversation_id}/assign')} claims and pauses the assistant "
           f"(`conversations.ai_active = false`); {ep('POST', '/conversations/{conversation_id}/messages')} sends "
           f"through the conversation's own channel showing the staff member's first name; "
           f"{ep('POST', '/conversations/{conversation_id}/close')} hands back to the assistant and writes a trusted "
           f"code note into the thread ('staff handled the previous part') through `assistant.contracts`. Done when: "
           f"AC2 and AC4 pass in `apps/backend/tests/integration/channels/test_handoff_claim.py`.",
           acs=[2, 4], deps=["T02", "E10-S01-T05"])
    s.task("FE", FEN, 6, "Wire the inbox to the SSE stream with server-time timers",
           f"`apps/web/features/inbox/use-inbox.ts`: {ep('GET', '/events?topics=')} subscription for `inbox`, query "
           f"invalidation on ids, cursor pages, timers from server time in the response, reconnect with a visible "
           f"'Updating every 30 s' fallback. Done when: AC1 and AC3 timing is covered in "
           f"`apps/web/tests/unit/inbox-live.test.ts`.",
           acs=[1, 3], deps=["T02"])
    s.task("FE", UI, 8, "Build the handoff inbox and conversation screens",
           f"`/inbox` and `/inbox/[conversationId]` in `apps/web/app/(staff)/inbox/` with components in "
           f"`apps/web/features/inbox/`: rows with channel, person and relationship, reason, timer, and `Breached` in "
           f"text with an icon; grouping by account holder; transcript of the last 20 messages; claim, reply and "
           f"release actions. {A11Y}. Done when: AC1, AC2, AC3, AC4, AC5 and AC7 pass in "
           f"`apps/web/tests/e2e/inbox.spec.ts` with axe-core and keyboard-only runs, and {SR}.",
           acs=[1, 2, 3, 4, 5, 7], deps=["T04", "T03"])
    s.task("SEC", SECE, 3, "Review inbox isolation and reply binding",
           "Verifies CTL-15 and CTL-16 (cross-tenant and branch scope on inbox reads and writes), CTL-37 (staff "
           "replies only to the conversation's own sender, first name only) and CTL-57 (claim and reply audit). "
           "Done when: AC2 and AC6 are confirmed.",
           acs=[2, 6], deps=["T03"])
    s.qa(8, "Automate AC1-AC7: inbox arrival within 5 s, claim and reply through WhatsApp, breach state and "
         "supervisor notice, release and resume with the staff note, grouping across WhatsApp and web chat, the "
         "cross-tenant case, and Playwright `apps/web/tests/e2e/inbox.spec.ts` with axe-core and keyboard-only "
         "runs in English (staff screens add Hindi in R2), plus the NVDA and TalkBack manual pass recorded for the "
         "release. Done when: all seven pass.")


def s08() -> None:
    s = story("E10-S08")
    s.task("DB", DBE, 3, "Add batch deletion by thread id for checkpoint pruning and erasure",
           f"Index on the thread id and the last checkpoint time in {tb('checkpoints')}, "
           f"{tb('checkpoint_blobs')} and {tb('checkpoint_writes')}; a definer function in `agent_state` that "
           f"deletes one thread's rows, and a batched delete for threads idle past a cutoff with `lock_timeout` so "
           f"active threads are not blocked; the RLS template T4 policy still applies. Done when: AC3 and AC4 deletions are proven "
           f"in `apps/backend/tests/integration/assistant/test_checkpoint_delete.py`.",
           acs=[3, 4], deps=["E10-S01-T01"])
    s.task("AI", AIE, 6, "Keep pending confirmations in the checkpoint instead of process memory",
           "Replace `agent/pending.py` with `state.pending`: single-use token from `secrets.token_urlsafe`, compared "
           "in constant time, 10-minute expiry, a repeated tap answered with the completed result; a Confirm after "
           "an `api` or worker restart reads the pending booking from the checkpoint and books; an expired one is "
           "refused and fresh slots are offered. Done when: AC1 and AC2 pass in "
           "`apps/backend/tests/integration/assistant/test_pending_resume.py` (restart between pick and Confirm).",
           acs=[1, 2], deps=["E10-S01-T03"])
    s.task("BE", BE, 4, "Serialise each thread with a Valkey lock",
           "`shared/ratelimit.py` lock `lock:thread:<tenant_id>:<conversation_id>` (TTL 30 s, renewed while "
           "running) taken by the turn runner, staff resumes and voice follow-ups; busy for 2 s returns the message "
           "with a 1 s visibility delay. Done when: AC5 passes in "
           "`apps/backend/tests/integration/assistant/test_thread_lock.py` with two concurrent workers.",
           acs=[5], deps=["E10-S01-T05", "P2-S08-T01"])
    s.task("BE", BE, 2, "Keep pending writes inside the checkpoint so the E02-S07 erasure step removes them",
           f"Pending staged writes live only in `state.pending` inside {tb('checkpoints')} and "
           f"{tb('checkpoint_writes')} (no side store in Valkey or memory), so the E02-S07-T02 erasure step that "
           f"deletes the person's threads also removes them, and the E02-S06 certificate lists the step. Done when: "
           f"AC3 passes in `apps/backend/tests/integration/compliance/test_erasure_assistant.py` with a pending "
           f"booking present before erasure.",
           acs=[3], deps=["T02", "E02-S07-T02", "E02-S06-T04"])
    s.task("OPS", OPSE, 3, "Schedule the daily checkpoint prune per tenant with failure alarms",
           f"Register {job('checkpoints.prune')} daily at 02:00 tenant time in the scheduler; batches with a row "
           f"limit; a metric for rows deleted and an alarm on two failed runs. Done when: AC4 runs in staging with "
           f"evidence of batches and no lock waits on active threads.",
           acs=[4], deps=["T01", "P4-S03-T02", "P2-S09-T01"])
    s.task("SEC", SECE, 2, "Confirm checkpoint content and deletion meet the privacy rules",
           "Verifies CTL-43 (erasure and retention cover checkpoints), CTL-46 (only redacted text and the encrypted "
           "placeholder vault are stored; no OTP) and CTL-16 (T4 policy). Done when: AC3 is confirmed on a sample "
           "thread dump.",
           acs=[3], deps=["T04"])
    needs_doc("E10-S08")
    s.task("DOC", OPSE, 2, "Document the checkpoint prune job and the erasure step in the runbook",
           "Runbook entries for `checkpoints.prune` and the `assistant.checkpoints` erasure step: schedules, "
           "metrics, re-run safety. Done when: AC3 and AC4 operations are described.",
           acs=[3, 4], deps=["T05"])
    s.qa(8, "Automate AC1-AC5: restart-before-Confirm test, expiry refusal with fresh slots, erasure certificate "
         "listing the checkpoint step, prune in batches beside an active thread, and concurrent writers on one "
         "thread. Done when: all five pass.")
