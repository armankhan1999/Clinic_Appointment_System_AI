"""E12 Contact centre and enquiry desk (R2): S01-S06. S07-S12 in e12_b."""

from common import (A11Y, A11Y_R2, SR, AUDIT, BE, DBE, FEN, INTE, RLS, SECE, UI, XT, ep, evn, finding, job, judgement,
                    needs_doc, new_col, new_ep, new_table, story, tb)

import e12_b


def build() -> None:
    s01()
    s02()
    s03()
    s04()
    s05()
    s06()
    e12_b.build()


def s01() -> None:
    s = story("E12-S01")
    judgement("E12-S01", "Added an INT task (the story lists none) for inbound enquiry email through SES receiving "
              "and `POST /v1/email/inbound` (now in LLD 7.6), and E12-S01-T01 creates `work_queue_members`, which no "
              "other part's task creates.")
    s.task("DB", DBE, 6, "Create the unified inbox view and the queue member table",
           f"Security-invoker view {tb('inbox_items')} (data LLD 3.7) over {tb('handoff_tickets')}, "
           f"{tb('conversations')}, {tb('calls')} and {tb('callbacks')} exposing channel, queue, waiting time, SLA "
           f"due time and owner, so RLS of each table applies; {tb('work_queue_members')} with skills; supporting "
           f"indexes for the first page of 50 among 500 open items (checked with `EXPLAIN (ANALYZE, BUFFERS)` on "
           f"seeded data). Reversible. {RLS}. Done when: AC1, AC3, AC4 and AC5 have the data shape and the "
           f"cross-tenant case passes through the view in `apps/backend/tests/isolation/`.",
           acs=[1, 3, 4, 5], deps=["E10-S07-T01", "E11-S01-T03", "E03-S01-T01", "P2-S10-T01"])
    s.task("BE", BE, 8, "Route items to skilled agents and enforce first-claim ownership",
           f"`channels/app/routing.py` places handoffs, web chats, emails and call events in the queue by skill "
           f"({tb('work_queue_members')}); {ep('GET', '/inbox')} returns channel, waiting time and SLA timer per "
           f"item with cursor pages of 50; new items reach SSE topic `inbox` within 5 s; "
           f"{ep('POST', '/conversations/{conversation_id}/assign')} claims with a conditional update so the first "
           f"claim wins, and a second agent gets 409 `CONFLICT` naming the owner and cannot send. Every read and "
           f"write {XT}. Done when: AC1, AC3, AC4 and AC5 pass in "
           f"`apps/backend/tests/integration/channels/test_unified_inbox.py` (two concurrent claims, 500 items).",
           acs=[1, 3, 4, 5], deps=["T01", "E10-S07-T02"])
    s.task("INT", INTE, 8, "Receive enquiry email through SES, thread it and send replies from the tenant domain",
           f"SES receiving rule for the tenant's enquiry address writes to an encrypted S3 bucket in `ap-south-1` "
           f"and notifies "
           f"{ep('POST', '/v1/email/inbound', 'hooks')} "
           f"on the gateway (SNS signature checked, inbox row deduped by message id); the worker threads by "
           f"`Message-ID`, `In-Reply-To` and `References` into one {tb('conversations')} row, stores attachments as "
           f"documents after a malware scan with SSE-KMS, and replies go out through SES from the tenant's verified "
           f"sender. Done when: AC2 passes in `apps/backend/tests/integration/channels/test_email_inbound.py` with SES "
           f"fixtures.",
           acs=[2], deps=["P4-S04-T01", "P4-S04-T02", "E03-S06-T03", "P7-S10-T05", "E15-S01-T01"])
    s.task("FE", FEN, 6, "Load the unified inbox fast and push new items without reload",
           "Inbox query with cursor pages of 50 and list virtualisation, SSE `inbox` updates merged by id, claim "
           "conflict handling that shows the owner and disables send, outcome-unknown handling on send. Done when: "
           "AC3 and AC4 pass in `apps/web/tests/e2e/unified-inbox.spec.ts` with 500 seeded items and a p95 first "
           "page under 1 s.",
           acs=[3, 4], deps=["T02"])
    s.task("FE", UI, 8, "Extend the inbox screen to calls and email with channel, wait and SLA shown as text",
           f"`/inbox` rows show channel as icon plus text (call, WhatsApp, web chat, email), waiting time and SLA "
           f"timer; an email thread view with scanned attachments; owner shown on claimed items. {A11Y_R2}. Done "
           f"when: AC1, AC2, AC3 and AC6 pass in `apps/web/tests/e2e/unified-inbox.spec.ts` with axe-core, "
           f"keyboard-only, English and Hindi runs, and {SR}.",
           acs=[1, 2, 3, 6], deps=["T04", "T03"])
    s.task("SEC", SECE, 3, "Review the unified inbox for isolation, email intake and attachment handling",
           "Verifies CTL-15 and CTL-16 (cross-tenant and scope), CTL-28 (SNS signature on inbound mail), CTL-55 "
           "(attachments scanned before display) and CTL-24 (first claim wins). Done when: AC2, AC3 and AC5 are "
           "confirmed.",
           acs=[2, 3, 5], deps=["T02", "T03"])
    s.qa(8, "Automate AC1-AC6: four channels arriving within 5 s, email threading and attachments, concurrent "
         "claims, 500-item load time and push, the cross-tenant case, and Playwright with axe-core and en/hi, plus the NVDA and TalkBack manual pass recorded for the release. Done "
         "when: all six pass.")


def s02() -> None:
    s = story("E12-S02")
    judgement("E12-S02", "Added a DB task (the story lists none) for the disposition and links on `calls` (columns "
              "now in data LLD 3.7). The provider CTI webhook is now in LLD 7.6 as "
              "`POST /v1/telephony/{provider}/{channel_account_id}`.")
    s.task("DB", DBE, 2, "Add disposition, handling agent and callback link to calls",
           f"Expand revision on {tb('calls')} with the data LLD 3.7 columns `disposition`, "
           f"`handled_by_staff_user_id` and `callback_id` (foreign key to {tb('callbacks')} `NOT VALID` then "
           f"validated); reversible. {RLS}. Done when: AC2 and AC3 have storage.",
           acs=[2, 3], deps=["E11-S01-T03"])
    s.task("INT", INTE, 8, "Build the telephony provider adapter for call events and click-to-call",
           f"`channels/infra/telephony/` with a `TelephonyProvider` protocol and one provider at launch: "
           f"{ep('POST', '/v1/telephony/{provider}/{channel_account_id}', 'hooks')} "
           f"verifies the provider signature on the raw body and the provider's source address list, or, for a "
           f"provider that does not sign webhooks, a per-number secret in the webhook URL plus the address list "
           f"(DECISIONS-FOR-USER item 14 records which applies); failures get 401 and a security log; events go to "
           f"{tb('webhook_inbox')} deduplicated by provider call id; click-to-call places the call from the tenant "
           f"line with the agent's extension, 10 s timeout, and before any retry looks the call up by our client "
           f"reference so no duplicate is placed; credentials encrypted per channel account; a contract test "
           f"against the provider sandbox. Done when: AC1, AC2, AC4 and AC5 pass in "
           f"`apps/backend/tests/integration/channels/test_telephony_adapter.py`.",
           acs=[1, 2, 4, 5], deps=["T01", "P4-S04-T01", "P4-S04-T02", "P4-S05-T01"])
    s.task("BE", BE, 6, "Pop the caller's family on screen and place calls from callback tasks",
           f"The inbox-integration handler matches the caller number by blind index to an account holder and family "
           f"members, or `unknown caller`, and pushes SSE topic `calls` within 2 s of the ringing event; "
           f"{ep('POST', '/callbacks/{callback_id}/call')} "
           f"places the call with an Idempotency-Key and links the call record to the task; a provider failure "
           f"returns 503 `PROVIDER_UNAVAILABLE` (retryable) shown as `Call could not be placed` and is counted. Done "
           f"when: AC1, AC2 and AC4 pass in `apps/backend/tests/integration/channels/test_screen_pop.py`.",
           acs=[1, 2, 4], deps=["T02"])
    s.task("BE", BE, 4, "Require a disposition from the tenant's list before a call is closed",
           f"Disposition list in the `contact_centre` section of `settings_doc` in {tb('clinic_settings')} "
           f"(defaults `booked`, `information given`, `call back`, `not interested`); "
           f"{ep('PATCH', '/calls/{call_id}')} refuses "
           f"closing without one (422 `VALIDATION_ERROR`). Done when: AC3 passes in "
           f"`apps/backend/tests/integration/channels/test_dispositions.py`.",
           acs=[3], deps=["T01"])
    s.task("FE", FEN, 3, "Wire screen pop, click-to-call retry and dispositions in the console client",
           "SSE `calls` subscription, click-to-call mutation that retries with the same Idempotency-Key, "
           "disposition calls and error mapping. Done when: AC1 and AC4 are covered in "
           "`apps/web/tests/unit/telephony-client.test.ts`.",
           acs=[1, 4], deps=["T03", "T04"])
    s.task("FE", UI, 6, "Build the screen-pop card, Call button and disposition step",
           f"In `/contact-centre`: incoming-call card with the account holder and family or `unknown caller`; "
           f"`Call` on callback tasks; failure message with `Retry`; disposition picker required before close. "
           f"{A11Y_R2}. Done when: AC1, AC2, AC3 and AC4 pass in `apps/web/tests/e2e/telephony.spec.ts`.",
           acs=[1, 2, 3, 4], deps=["T05"])
    s.task("SEC", SECE, 4, "Test the telephony webhook and provider credentials",
           "Tests for bad signatures, a wrong or missing per-number URL secret where the provider does not sign, "
           "foreign source addresses, replayed events and oversized bodies; credential storage review; verifies "
           "CTL-28, CTL-29, CTL-30 and CTL-32. Done when: AC1 and AC5 hold under the tests for the verification "
           "mode the telephony decision chose.",
           acs=[1, 5], deps=["T02"])
    needs_doc("E12-S02")
    s.task("DOC", INTE, 2, "Document the telephony webhook and provider onboarding",
           "Webhook entry in `docs/api/webhooks.md` (path, signature, dedupe key, answers) and an onboarding runbook "
           "section for connecting a tenant's telephony account. Done when: AC1 and AC5 behaviour is documented.",
           acs=[1, 5], deps=["T02"])
    s.qa(8, "Automate AC1-AC5: verified and deduplicated ringing event with screen pop in 2 s, click-to-call with "
         "the task link, disposition required, provider failure and retry without a duplicate call, and 401 for a "
         "bad signature, a wrong per-number URL secret or a foreign address. Done when: all five pass against the "
         "provider sandbox.")


def s03() -> None:
    s = story("E12-S03")
    s.task("DB", DBE, 3, "Add per-queue recording switches and notice text",
           f"Expand revision on {tb('work_queues')} with the data LLD 3.7 columns `recording_enabled` and "
           f"`recording_notice_key` beside `recording_retention_days`; reversible. {RLS}. Done when: AC1 and AC3 "
           f"have storage.",
           acs=[1, 3], deps=["E12-S01-T01", "E03-S01-T01"])
    s.task("BE", BE, 6, "Play the recording notice first and copy recordings to S3 Mumbai within 15 minutes",
           f"Through the telephony adapter, queues with recording on play the tenant's approved notice before the "
           f"agent joins; on the provider's recording-available event a worker copies the file to the tenant prefix "
           f"in `ap-south-1` with SSE-KMS within 15 minutes, sets `recording_object_key` and "
           f"`recording_purge_after` on {tb('calls')}, and deletes the provider copy where the provider allows. Done "
           f"when: AC1 and AC2 pass in `apps/backend/tests/integration/channels/test_staff_call_recording.py`.",
           acs=[1, 2], deps=["T01", "E12-S02-T02"])
    s.task("BE", BE, 3, "Delete recordings after the queue's retention unless on legal hold",
           f"{job('retention.apply')} deletes recordings whose `recording_purge_after` has passed, skips those under "
           f"{tb('legal_holds')}, and logs each deletion. Done when: AC3 passes in "
           f"`apps/backend/tests/integration/compliance/test_recording_retention.py` (30-day queue, 31-day recording).",
           acs=[3], deps=["T02", "E02-S05-T01", "E02-S05-T02"])
    s.task("BE", BE, 2, "Apply the playback permission and audit to staff-line recordings",
           "Use the E11-S08 playback endpoint for contact-centre calls: without `calls.recording.play` it returns "
           "403 `FORBIDDEN` and audits the attempt; with it, the audit action `calls.recording_played` is written. "
           "Done when: AC4 and AC5 pass in `apps/backend/tests/integration/channels/test_recording_playback.py`.",
           acs=[4, 5], deps=["E11-S08-T04", "T02"])
    s.task("FE", UI, 4, "Add a permission-aware recording player to call details",
           f"Player in the call detail of `/contact-centre`, shown only with `calls.recording.play`, refreshing an "
           f"expired 5-minute link on play. {A11Y_R2}. Done when: AC4 passes in `apps/web/tests/e2e/recordings.spec.ts`.",
           acs=[4], deps=["T04"])
    s.task("SEC", SECE, 3, "Review staff-line recording notice, storage, retention and playback",
           "Verifies CTL-44 (notice before the agent joins), CTL-38 (SSE-KMS), CTL-43 (retention with legal hold), "
           "CTL-56 and CTL-57 (permission and audit). Done when: AC1, AC3, AC4 and AC5 are confirmed.",
           acs=[1, 3, 4, 5], deps=["T02", "T03", "T04"])
    s.qa(6, "Automate AC1-AC5: notice before the agent, copy within 15 minutes and provider deletion, 31-day "
         "deletion unless on hold, 403 with audit, and the playback audit row. Done when: all five pass.")


def s04() -> None:
    s = story("E12-S04")
    judgement("E12-S04", "Added a DB task (the story lists none) for the one-open-task-per-caller index and the "
              "`unreachable` state on `callbacks`; the columns (`remote_number_ct`, `remote_number_bidx`, "
              "`call_count`, `due_at`, `first_call_at`) are in data LLD 3.7 and created with the table by "
              "E10-S07-T01.")
    s.task("DB", DBE, 2, "Allow one open callback per caller and queue and the unreachable state",
           f"Expand revision on {tb('callbacks')} (created by E10-S07-T01 with the data LLD 3.7 columns "
           f"`remote_number_ct`, `remote_number_bidx`, `call_count`, `due_at` and `first_call_at`, and a nullable "
           f"`account_holder_id` for unknown callers): status CHECK with `unreachable`, and a partial unique index "
           f"on `(tenant_id, work_queue_id, remote_number_bidx)` for open and attempted tasks. Reversible. {RLS}. "
           f"Done when: AC1-AC4 have storage.",
           acs=[1, 2, 3, 4], deps=["E10-S07-T01"])
    s.task("BE", BE, 6, "Create one callback per caller and queue, due within working hours",
           "On abandoned, missed and no-answer-transfer events: a task with the caller's `remote_number_bidx` and queue, due within "
           "15 minutes inside the queue's working hours or at the next opening (23:00 gives 08:00), ordered by "
           "original call time; a repeat caller increments `call_count` on the open task. Done when: AC1, AC2 and "
           "AC4 pass in `apps/backend/tests/integration/channels/test_callbacks.py`.",
           acs=[1, 2, 4], deps=["T01", "E12-S02-T03", "P4-S08-T01"])
    s.task("BE", BE, 4, "Retry unanswered callbacks twice more, then close and offer booking on WhatsApp",
           f"Outcome `no answer` through {ep('PATCH', '/callbacks/{callback_id}')} reschedules 2 hours later; after "
           f"3 attempts the task closes as `unreachable` and an approved WhatsApp template offering booking is sent "
           f"through `channels.Outbound`. Done when: AC3 passes in `apps/backend/tests/integration/channels/test_callbacks.py`.",
           acs=[3], deps=["T02", "E03-S04-T03"])
    s.task("FE", UI, 4, "Show callbacks with due time, call count and attempt outcomes",
           f"Callback list in `/contact-centre`: due time, call count, attempts and outcome buttons. {A11Y_R2}. Done "
           f"when: AC2, AC3 and AC4 pass in `apps/web/tests/e2e/callbacks.spec.ts`.",
           acs=[2, 3, 4], deps=["T03"])
    s.task("SEC", SECE, 2, "Review callback storage of caller numbers",
           "Verifies CTL-39 (blind index and field encryption for caller numbers) and CTL-37 (the WhatsApp offer "
           "uses an approved utility template). Done when: AC1 and AC3 are confirmed.",
           acs=[1, 3], deps=["T02", "T03"])
    s.qa(6, "Automate AC1-AC4: abandoned call after 40 s, 23:00 missed call due at 08:00, three attempts then "
         "`unreachable` with the WhatsApp offer, and four calls folded into one task. Done when: all four pass.")


def s05() -> None:
    s = story("E12-S05")
    s.task("BE", BE, 6, "Compute the live wallboard per queue and agent, with over-target alerts",
           f"{ep('GET', '/contact-centre/wallboard')} returns "
           f"per queue the waiting count, longest wait, SLA percentage today and abandoned count, and per agent the "
           f"state and time in state (presence in Valkey from console heartbeats plus call events), refreshed "
           f"through SSE within 5 s; a queue whose longest wait passes its target is marked `over target` and the "
           f"supervisor is notified once per breach. Done when: AC1 and AC2 pass in "
           f"`apps/backend/tests/integration/channels/test_wallboard.py` (3 queues, 12 agents).",
           acs=[1, 2], deps=["E12-S01-T02"])
    s.task("BE", BE, 3, "Let a supervisor move a chat to another agent with its history",
           f"{ep('POST', '/conversations/{conversation_id}/assign')} by a supervisor reassigns with history, emits "
           f"{evn('conversation.assigned')} and is audited. Done when: AC3 passes in "
           f"`apps/backend/tests/integration/channels/test_reassign.py`.",
           acs=[3], deps=["E12-S01-T02"])
    s.task("INT", INTE, 6, "Add listen, whisper and barge where the provider's capability flags allow them",
           f"The telephony adapter exposes capability flags per provider and they decide what the console offers; "
           f"{ep('POST', '/calls/{call_id}/monitor')} with mode `listen`, `whisper` or `barge` for supervisors only, "
           f"each audited; a provider without support reports the capability off and the buttons are hidden. Done "
           f"when: AC4 passes in `apps/backend/tests/integration/channels/test_call_monitor.py` with Listen on the "
           f"chosen provider's sandbox and the hidden path with a provider stub that reports no support.",
           acs=[4], deps=["E12-S02-T02"])
    s.task("FE", FEN, 3, "Wire the wallboard to the SSE stream",
           "Wallboard query and SSE refresh, time in state from server time, capability flags hiding monitor "
           "buttons. Done when: AC1 refresh timing is covered in `apps/web/tests/unit/wallboard-live.test.ts`.",
           acs=[1], deps=["T01"])
    s.task("FE", UI, 8, "Build the supervisor wallboard with reassign and monitor actions",
           f"Supervisor tab of `/contact-centre`: queue and agent tables with `Over target` as text plus icon, "
           f"reassign dialog, monitor buttons shown only when the capability flags allow them. {A11Y_R2}. Done "
           f"when: AC1, AC2, AC3, AC4 and AC5 pass in `apps/web/tests/e2e/wallboard.spec.ts` with axe-core, "
           f"keyboard-only, English and Hindi runs, and {SR}.",
           acs=[1, 2, 3, 4, 5], deps=["T04", "T02", "T03"])
    s.task("SEC", SECE, 3, "Review supervisor monitoring and reassignment",
           "Verifies CTL-15 (only supervisors may monitor or reassign) and CTL-57 (each action audited). Done when: "
           "AC3 and AC4 are confirmed.",
           acs=[3, 4], deps=["T02", "T03"])
    s.qa(8, "Automate AC1-AC5: wallboard figures and 5 s refresh, over-target marking and notice, reassignment "
         "with history and audit, Listen with audit on the provider sandbox and hidden buttons with a stub that "
         "reports no support, and Playwright with axe-core and en/hi, plus the NVDA and TalkBack manual pass "
         "recorded for the release. Done when: all five pass.")


def s06() -> None:
    s = story("E12-S06")
    s.task("DB", DBE, 4, "Create the enquiry tables and stop duplicate open enquiries",
           f"Revision creating {tb('enquiries')} and {tb('enquiry_links')} as data LLD 3.11 specifies (no other "
           f"part's task creates them): statuses `new`, `contacted`, `qualified`, `converted`, `lost`, "
           f"`ck_enquiries_outcome` (`lost` needs a reason, `converted` needs a linked appointment), a partial "
           f"unique index for one open enquiry per account holder, person and service, and filter indexes for "
           f"source, owner, status, service and date. Reversible. {RLS}. Done when: AC2, AC4, AC5 and AC6 have "
           f"schema support and the cross-tenant case passes in `apps/backend/tests/isolation/`.",
           acs=[2, 4, 5, 6],
           deps=["P2-S04-T05", "E06-S01-T01", "E01-S03-T01", "E10-S07-T01", "E03-S01-T01", "P2-S10-T01"])
    s.task("BE", BE, 8, "Record, link and move enquiries through their states",
           f"`engagement/app/enquiries.py`: {ep('POST', '/enquiries')} records source (call, WhatsApp, web chat, "
           f"email, walk-in, referral, campaign), service of interest, owner and status `new`, and links the "
           f"conversation in {tb('enquiry_links')}; an open enquiry for the same person and service returns it with "
           f"the new contact attached instead of a new one; {ep('PATCH', '/enquiries/{enquiry_id}')} allows only "
           f"`new`, `contacted`, `qualified`, `converted` and `lost`, with `converted` needing a linked booking and "
           f"`lost` a reason from the tenant's list; {ep('GET', '/enquiries')} filters by source, owner, status, "
           f"service and date with cursor pages. Every read and write {XT}. Done when: AC1, AC2, AC4, AC5 and AC6 "
           f"pass in `apps/backend/tests/integration/engagement/test_enquiries.py`.",
           acs=[1, 2, 4, 5, 6], deps=["T01", "E12-S01-T02"])
    s.task("BE", BE, 4, "Move an enquiry to converted when the person books within the attribution window",
           f"Handler for {evn('appointment.booked')}: an open enquiry of the person within the tenant's attribution "
           f"window (`contact_centre.attribution_window_days`, default 30 days from the latest enquiry contact) "
           f"moves to `converted` and links the appointment. Done when: AC3 passes in "
           f"`apps/backend/tests/integration/engagement/test_enquiry_attribution.py` (inside and outside the window).",
           acs=[3], deps=["T02"])
    s.task("FE", FEN, 3, "Add enquiry calls and filters to the staff API client",
           "Zod schemas, cursor lists with filter query keys, duplicate-attach response handling. Done when: AC4 and "
           "AC5 are covered in `apps/web/tests/unit/enquiries-api.test.ts`.",
           acs=[4, 5], deps=["T02"])
    s.task("FE", UI, 8, "Build the enquiries screen with sources, states and lost reasons",
           f"`/contact-centre/enquiries`: create from a conversation, state changes with a lost-reason picker, a "
           f"notice when the contact was attached to an open enquiry, filters. {A11Y_R2}. Done when: AC1, AC2, AC4 and "
           f"AC5 pass in `apps/web/tests/e2e/enquiries.spec.ts`.",
           acs=[1, 2, 4, 5], deps=["T04"])
    s.task("SEC", SECE, 2, "Review enquiries for isolation and minimal personal data",
           "Verifies CTL-15 and CTL-16 (cross-tenant and scope) and CTL-42 (service of interest holds no "
           "symptoms). Done when: AC1 and AC6 are confirmed.",
           acs=[1, 6], deps=["T02"])
    s.qa(8, "Automate AC1-AC6: creation with source and link, allowed transitions with `qualified`, the linked booking for `converted` and the lost reason, conversion to `converted` "
         "within 30 days, duplicate attach, filters with cursors, and the cross-tenant case. Done when: all six "
         "pass.")
