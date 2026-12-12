"""E11 S07-S12: outbound reminder calls, recording and summaries, metering, eval gate, settings, fail-safe."""

from common import (A11Y, A11Y_R2, SR, AIE, AUDIT, BE, COMP, DBE, FEN, INTE, OPSE, PO, RLS, SECE, UI, XT, ep, evn, finding,
                    job, judgement, needs_doc, new_col, new_ep, new_other, story, tb)


def build() -> None:
    s07()
    s08()
    s09()
    s10()
    s11()
    s12()


def s07() -> None:
    s = story("E11-S07")
    judgement("E11-S07", "Added an AI task (the story lists none) for the reminder-call prompt, because AC3's "
              "content rules live in the prompt; the outbound columns come from E11-S11-T01.")
    s.task("BE", BE, 6, "Allow outbound calls only from the tenant's own caller IDs with DLT evidence",
           f"{ep('POST', '/voice/numbers/{number_id}/dlt-evidence')} "
           f"returns a presigned upload (scanned before use) and records the evidence document; enabling outbound "
           f"calls through {ep('PATCH', '/voice/numbers/{number_id}')} without evidence returns 409 "
           f"`OUTBOUND_CLI_NOT_DECLARED` and sets nothing; calls use only that tenant's declared caller id (1601 "
           f"series where the hospital qualifies) from {tb('channel_accounts')}; there is no shared number pool in "
           f"code or configuration. Audited. Done when: AC1 and AC2 pass in "
           f"`apps/backend/tests/integration/voice/test_outbound_cli.py`.",
           acs=[1, 2], deps=["E11-S11-T01", "E11-S11-T02", "P7-S10-T05"])
    s.task("BE", BE, 6, "Schedule reminder calls inside 09:00-20:00 IST, skip opted-out patients and stop flagged IDs",
           f"Reminder dispatch (E14-S01) gains channel `voice_call` for tenants with outbound enabled: a call due "
           f"outside 09:00-20:00 IST waits until the window opens; a patient who opted out of calls in "
           f"{tb('consent_records')} gets WhatsApp or SMS instead. Flags per caller id are a patient's opt-out "
           f"during a call (spoken or keypad) and operator or DLT complaint notices that staff enter through "
           f"{ep('POST', '/voice/numbers/{number_id}/flags')}; "
           f"when the count reaches the tenant setting (default 5 in 10 days), `outbound_suspended_at` and "
           f"`outbound_suspended_reason = 'recipient_flags'` are set on {tb('channel_accounts')} and the tenant and "
           f"SlotSense operations are alerted. Audited. Done when: AC4, AC5 and AC6 pass in "
           f"`apps/backend/tests/integration/voice/test_reminder_calls.py`.",
           acs=[4, 5, 6], deps=["T01", "E14-S01-T02", "E02-S02-T03"])
    s.task("INT", INTE, 6, "Place reminder calls through the tenant's outbound trunk and record in-call opt-outs",
           "Outbound call through `CreateSIPParticipant` on the tenant's trunk with its declared caller id, the "
           "voice agent joined with the reminder prompt; a patient's opt-out during the call, spoken or by keypad, "
           "is recorded as a flag against that caller id and as a call opt-out in the consent ledger. Done when: "
           "AC2, AC3 and AC6 pass in `apps/backend/tests/integration/voice/test_outbound_call.py` against a LiveKit "
           "test server.",
           acs=[2, 3, 6], deps=["T01", "T02", "E11-S01-T02", "E11-S05-T02"])
    s.task("AI", AIE, 4, "Write the reminder-call prompt limited to the appointment with confirm, reschedule and cancel",
           "Prompt `assistant/prompts/voice.reminder/v001.md`: AI and hospital disclosure first, mention only the "
           "appointment (no offers or upsell), tools for confirm, reschedule and cancel with the read-back rule; an "
           "eval set checks content limits. Done when: AC3 passes in `apps/backend/tests/evals/voice/reminder/`.",
           acs=[3], deps=["E11-S02-T01"])
    s.task("FE", UI, 6, "Build the outbound caller-ID section with DLT evidence upload and flag entry",
           f"In `/settings/channels` voice numbers: outbound section with evidence upload, declared status, the "
           f"`outbound_cli_not_declared` refusal message, a form to enter an operator or DLT complaint notice "
           f"against a caller id, the flag count against the tenant's threshold, and a suspended caller-id banner "
           f"with the reason. {A11Y_R2}. Done when: AC1 and AC6 pass in `apps/web/tests/e2e/outbound-calls.spec.ts`.",
           acs=[1, 6], deps=["T01", "T02"])
    s.task("SEC", COMP, 4, "Check outbound reminder calls against the TRAI TCCCPR rules",
           "Review DLT declaration evidence handling, the 1601-series rule for qualifying hospitals, no shared "
           "number pool, appointment-only content, the calling window and the auto-stop against TRAI TCCCPR Third "
           "Amendment (18 September 2026) and the 27 November 2026 direction; record Not verified items. Done when: "
           "AC1, AC2, AC3, AC5 and AC6 are signed off or have open questions recorded in the story.",
           acs=[1, 2, 3, 5, 6], deps=["T02", "T04"])
    s.task("SEC", SECE, 3, "Review outbound call controls and the evidence upload",
           "Verifies CTL-26 (limits on a sensitive business flow), CTL-55 (evidence upload scanned) and CTL-44 "
           "(opt-out from the consent ledger honoured). Done when: AC1 and AC4 are confirmed.",
           acs=[1, 4], deps=["T01", "T02"])
    s.qa(8, "Automate AC1-AC6: 409 refusal without evidence, tenant-only caller id, reminder content eval, opt-out "
         "fallback to WhatsApp or SMS, window wait, and auto-stop with alerts when in-call opt-outs and "
         "staff-entered complaint notices reach the tenant threshold (default 5 in 10 days). Done when: all six "
         "pass.")


def s08() -> None:
    s = story("E11-S08")
    judgement("E11-S08", "Added an INT task (the story lists none) for LiveKit Egress recording to S3, which is "
              "provider work.")
    s.task("DB", DBE, 4, "Add the manual-summary state to interaction summaries and recording retention",
           f"Expand revision: the `status` CHECK of {tb('interaction_summaries')} (data LLD 3.7: draft, confirmed, "
           f"corrected, discarded) gains `needs_manual_summary` for drafts rejected by the grounding check "
           f"(E12-S09-AC2); `recording_purge_after` on {tb('calls')} set from the tenant's recording retention "
           f"(default 90 days); an index for erasure lookups by person. Both tables come from E10-S07-T01. "
           f"Reversible. {RLS}. Done when: AC1, AC2 and AC5 have storage and cross-tenant cases for both tables "
           f"pass.",
           acs=[1, 2, 5], deps=["E10-S07-T01", "P2-S04-T05"])
    s.task("INT", INTE, 6, "Record calls with LiveKit Egress to S3 Mumbai after the disclosure has played",
           "Start audio Egress only after `recording_notice_played_at` is set, writing to the tenant prefix in "
           "`ap-south-1` with SSE-KMS; tag objects with the retention class so the bucket lifecycle rule deletes "
           "them after the tenant's period; `egress_ended` from `/v1/livekit` stores the object key. Done when: AC1 "
           "passes in `apps/backend/tests/integration/voice/test_recording.py` and the lifecycle rule is in the "
           "bucket Terraform.",
           acs=[1], deps=["E11-S01-T01", "T01"])
    s.task("AI", AIE, 6, "Draft call summaries and intent tags after each call for staff confirmation",
           f"On {evn('call.ended')}, an `interaction_summary` task on the {tb('ai_usage')}-metered ai-batch queue "
           f"through `AiTasks`: emergency filter before, grounding after (dates, times and amounts in the "
           f"transcript or tool results), saved encrypted in {tb('interaction_summaries')} with status `draft` for "
           f"confirmation in E12. Done when: AC2 passes in `apps/backend/tests/integration/voice/test_call_summary.py`.",
           acs=[2], deps=["T01", "E10-S02-T05"])
    s.task("BE", BE, 4, "Play recordings only with permission through a 5-minute link, audited",
           f"{ep('GET', '/calls/{call_id}/recording')} "
           f"requires `calls.recording.play` (403 `FORBIDDEN` otherwise, attempt audited), returns a presigned URL "
           f"valid 5 minutes and writes the audit action `calls.recording_played` {AUDIT}. Done when: AC4 passes in "
           f"`apps/backend/tests/integration/channels/test_recording_playback.py`.",
           acs=[4], deps=["T02", "E02-S09-T01"])
    s.task("AI", AIE, 3, "Mask transcripts with Presidio before Langfuse and logs",
           "Voice spans and summary inputs pass the Presidio analyzer (names, phone numbers, dates of birth, ABHA, "
           "UHID) through the Langfuse mask hook in `assistant/infra/langfuse.py` before export; logs carry entity "
           "counts only. Done when: AC3 passes in `apps/backend/tests/unit/assistant/test_voice_trace_masking.py`.",
           acs=[3], deps=["P6-S03-T01", "P6-S04-T03"])
    s.task("BE", BE, 2, "Hold back call erasure under a legal hold and prove recordings, transcripts and summaries go",
           f"The E02-S07 steps delete recordings and transcripts (E02-S07-T04) and {tb('interaction_summaries')} "
           f"(E02-S07-T02); this task makes both skip any call under {tb('legal_holds')} and lists the held items on "
           f"the certificate. Done when: AC5 passes in `apps/backend/tests/integration/compliance/test_erasure_calls.py` "
           f"with one held and one unheld call.",
           acs=[5], deps=["T01", "E02-S07-T04", "E02-S07-T02", "E02-S05-T01"])
    s.task("SEC", SECE, 4, "Review call recordings, transcripts and playback",
           "Verifies CTL-38 (SSE-KMS), CTL-43 (retention and erasure), CTL-46 and CTL-54 (masking before traces), "
           "CTL-56 (playback by permission and short-lived link) and CTL-57 (playback audit). Done when: AC1, AC3, "
           "AC4 and AC5 are confirmed.",
           acs=[1, 3, 4, 5], deps=["T02", "T04", "T05", "T06"])
    s.qa(8, "Automate AC1-AC5: recording location, encryption and lifecycle tag, summary drafts with both guards, "
         "masked traces, permission and 5-minute link with audit, and erasure with a legal-hold exception. Done "
         "when: all five pass.")


def s09() -> None:
    s = story("E11-S09")
    s.task("DB", DBE, 2, "Seed the AI voice-minute meter and its price-book terms",
           f"Platform migration adding the `meter.voice_ai_minute` row to {tb('features')} as the data LLD 3.2 meter "
           f"catalogue lists it (aggregation `sum`) and price-book item terms for the allowance per facility and the "
           f"per-minute overage rate. Reversible. Done when: AC1 and AC3 can be rated.",
           acs=[1, 3], deps=["E05-S04-T01", "P2-S07-T01"])
    s.task("BE", BE, 6, "Meter AI minutes per call, rounded up, for the facility that owns the DID",
           f"On {evn('call.ended')}: AI minutes = AI-leg seconds rounded up to the next minute per call (a transferred "
           f"call counts until the staff leg is accepted), written to {tb('usage_events')} as `meter.voice_ai_minute` with the call id as "
           f"idempotency key for the facility mapped from the DID's branch; the staff leg is left for E12-S11. "
           f"Done when: AC1 and AC2 pass in `apps/backend/tests/integration/platform/test_voice_minutes.py` (3 min "
           f"10 s gives 4; transfer after 1 min 5 s gives 2).",
           acs=[1, 2], deps=["T01", "E05-S07-T02", "E11-S01-T04", "E11-S05-T03"])
    s.task("BE", BE, 3, "Notify at 80% and 100% of the voice allowance and rate overage per minute",
           "The E05-S08 threshold check for `meter.voice_ai_minute` sends one notice per threshold per month to the "
           "admin; minutes beyond the allowance are rated at the per-minute overage rate. Done when: AC3 passes in "
           "`apps/backend/tests/integration/platform/test_voice_allowance.py`.",
           acs=[3], deps=["T02", "E05-S08-T01", "E05-S08-T02"])
    s.task("BE", BE, 4, "Reconcile metered minutes with the telephony provider's monthly CDRs",
           f"Telephony CDR import (provider export, CSV or API through the provider adapter) added to "
           f"{job('usage.reconcile_providers')}; a difference above 1% per facility opens a reconciliation task "
           f"before invoicing. Done when: AC4 passes in `apps/backend/tests/integration/platform/test_voice_cdr_reconcile.py`.",
           acs=[4], deps=["T02", "E05-S07-T04"])
    s.task("SEC", SECE, 2, "Review voice metering for idempotency and tenant-safe usage",
           "Verifies CTL-24 (one usage event per call id under redelivery) and CTL-19 (usage reads per tenant). "
           "Done when: AC1 and AC4 are confirmed.",
           acs=[1, 4], deps=["T02", "T04"])
    s.qa(6, "Automate AC1-AC4: rounding and facility attribution, transfer split, threshold notices and overage, "
         "and CDR comparison with a 1% difference opening a task. Done when: all four pass.")


def s10() -> None:
    s = story("E11-S10")
    s.task("AI", AIE, 12, "Build the simulated-call evaluation harness scored on database state",
           "Harness in `apps/backend/tests/evals/voice/`: synthetic callers rendered with TTS voices, noise and "
           "accent profiles, dialled into a test LiveKit room against the voice agent; at least 50 calls per enabled "
           "language covering booking, reschedule, cancel, identity failure, emergency, transfer, noise and accents; "
           "booking cases pass on the resulting database state (person, doctor, time), not wording; reply latency "
           "p95 under 2 s; per-case audio, transcript and timing stored in the evaluation bucket, synthetic voices "
           "only. Done when: AC1, AC2 and AC3 pass on staging and a seeded misbooking fails.",
           acs=[1, 2, 3], deps=["E11-S02-T04", "E11-S04-T04", "E11-S03-T03"])
    s.task("OPS", OPSE, 6, "Gate voice releases on the simulated-call suite in CI",
           "`.github/workflows/voice-evals.yml` runs on voice prompt, model routing or speech-provider changes "
           "against the staging LiveKit; blocks the release unless emergency cases pass 100%, booking cases at "
           "least 90% and p95 is under 2 s; the evaluation bucket has its own lifecycle and refuses uploads not "
           "tagged synthetic. Done when: AC1 and AC3 are enforced on a test pull request.",
           acs=[1, 3], deps=["T01", "P1-S06-T01", "E11-S01-T01"])
    s.task("AI", AIE, 4, "Report pilot call outcomes weekly per tenant from the call records",
           f"Weekly job computing, per tenant, the count and share of calls fully automated, transferred and failed "
           f"by AI error from {tb('calls')} `outcome` and `failure_class`, shown beside the research baseline "
           f"(37-43%, 12%, 3-6%) on the ops console AI page and sent to the Quality and NABH coordinator; the check "
           f"is that the shares match the call records, not that they meet the baseline. Done when: AC4 passes in "
           f"`apps/backend/tests/integration/voice/test_weekly_call_report.py` on seeded call records.",
           acs=[4], deps=["E11-S12-T04"])
    s.task("SEC", SECE, 2, "Confirm the voice gate is enforced and the eval store holds no real calls",
           "Verifies CTL-51 (required check, rollout refusal) and CTL-42 (no real patient audio in the evaluation "
           "bucket). Done when: AC1 and AC3 are confirmed.",
           acs=[1, 3], deps=["T02"])
    s.qa(4, "Automate AC1-AC4: gate self-test with seeded failures, database-state scoring test, storage and "
         "synthetic-only checks, and the weekly report whose shares match the seeded call records. Done when: all four pass.")


def s11() -> None:
    s = story("E11-S11")
    s.task("DB", DBE, 4, "Add voice number settings, casualty targets and outbound fields",
           f"Expand revision on {tb('channel_accounts')} (voice rows) with the data LLD 3.7 columns "
           f"`call_hours_doc`, `failover_number`, `dlt_evidence_document_id`, `outbound_enabled_at`, "
           f"`outbound_suspended_at` and `outbound_suspended_reason`; casualty and transfer numbers as validated "
           f"keys in `overrides_doc` of {tb('branch_settings')}; the outbound flag threshold (default 5 in 10 days) "
           f"in the tenant's `settings_doc`. Reversible. {RLS}. Done when: AC1, AC3 and AC4 have storage and the "
           f"cross-tenant case for voice settings passes in `apps/backend/tests/isolation/`.",
           acs=[1, 3, 4], deps=["E03-S01-T01", "P2-S06-T01", "P2-S04-T05", "E01-S01-T01", "P2-S10-T01"])
    s.task("BE", BE, 6, "Serve voice settings with casualty, E.164 checks and a test call",
           f"{ep('GET', '/voice/numbers')} and {ep('PATCH', '/voice/numbers/{number_id}')} (If-Match): enabling the "
           f"voice agent for a branch without a casualty number returns 422 `CASUALTY_NUMBER_REQUIRED`; transfer and "
           f"casualty numbers must be valid Indian E.164 numbers; "
           f"{ep('POST', '/voice/numbers/{number_id}/test-call')} "
           f"rings the target through the outbound trunk and reports answered or not; the response includes the "
           f"forwarding rules the hospital must set on its own lines, so a call answered at the desk never reaches "
           f"the agent. Every read and write {XT}; changes audited. Done when: AC1, AC2, AC3 and AC4 pass in "
           f"`apps/backend/tests/integration/channels/test_voice_settings.py`.",
           acs=[1, 2, 3, 4], deps=["T01", "E11-S05-T02", "E02-S09-T01"])
    s.task("FE", FEN, 3, "Add voice settings and test-call calls to the staff API client",
           "Zod schemas and calls for voice numbers, test call status and errors (`CASUALTY_NUMBER_REQUIRED`, "
           "E.164 field errors). Done when: AC1 and AC3 error mapping is covered in "
           "`apps/web/tests/unit/voice-settings-api.test.ts`.",
           acs=[1, 3], deps=["T02"])
    s.task("FE", UI, 8, "Build the voice settings section with forwarding rules and the test-call button",
           f"Voice section of `/settings/channels`: numbers, call hours, forwarding rules explained per case, "
           f"casualty and transfer numbers with a `Test call` button and its result, enable switch per branch "
           f"refused with `casualty_number_required` when no casualty number exists. {A11Y_R2}. Done when: AC1, AC2, "
           f"AC3 and AC5 pass in `apps/web/tests/e2e/voice-settings.spec.ts` with axe-core, keyboard-only, English "
           f"and Hindi runs, and {SR}.",
           acs=[1, 2, 3, 5], deps=["T03"])
    s.task("SEC", SECE, 2, "Review voice settings for isolation and safe call targets",
           "Verifies CTL-15 and CTL-16 (tenant and branch scope), CTL-21 (E.164 and Indian-number validation; no "
           "premium-rate or short codes) and CTL-36. Done when: AC3 and AC4 are confirmed.",
           acs=[3, 4], deps=["T02"])
    needs_doc("E11-S11")
    s.task("DOC", PO, 2, "Document voice settings and the forwarding a hospital must set up",
           "Admin guide `docs/product/tenant-settings/voice.md`: numbers, call hours, forwarding on no answer, busy "
           "and after hours, casualty and transfer targets, test call. Done when: AC1-AC3 setup is described.",
           acs=[1, 2, 3], deps=["T02"])
    s.qa(8, "Automate AC1-AC5: casualty-number refusal, forwarding rules with a desk-answered call untouched, "
         "E.164 validation and test call, the cross-tenant case, and Playwright `apps/web/tests/e2e/voice-settings.spec.ts` "
         "with axe-core and en/hi, plus the NVDA and TalkBack manual pass recorded for the release. Done when: all five pass.")


def s12() -> None:
    s = story("E11-S12")
    s.task("INT", INTE, 4, "Configure and test provider failover to the hospital's number at onboarding",
           f"Provider trunk failover rule to `failover_number` when LiveKit SIP is unreachable, set through the "
           f"provider adapter, plus an onboarding checklist item `voice_failover_tested` in "
           f"{tb('onboarding_checklists')} that passes only after a test call. Done when: AC1 passes in a staging "
           f"drill with LiveKit SIP stopped.",
           acs=[1], deps=["E11-S01-T02", "E11-S11-T01", "E05-S01-T01"])
    s.task("INT", INTE, 6, "Open a speech circuit breaker at 50% failures and transfer new calls with a recorded message",
           "Breaker in `shared.http` keyed by speech provider and shared in Valkey: 50% failed STT requests over 60 s "
           "open it; new calls hear a pre-recorded bilingual message and are transferred to staff. Done when: AC2 "
           "passes in `apps/backend/tests/integration/voice/test_stt_breaker.py` with a failing vendor fake.",
           acs=[2], deps=["E11-S02-T04", "P4-S05-T02"])
    s.task("INT", INTE, 3, "Prompt once after 8 s of silence and end politely after another 8 s",
           "Silence timers in the voice agent: one prompt after 8 s, then a goodbye with the hospital's number and "
           "hang-up after another 8 s. Done when: AC3 passes in `apps/backend/tests/integration/voice/test_silence.py`.",
           acs=[3], deps=["E11-S01-T05"])
    s.task("BE", BE, 3, "Record the failure class and discard pending writes on every failure path",
           f"{ep('POST', '/calls/{call_id}/end', 'internal')} requires a failure class on failure outcomes and drops "
           f"any staged write for the call; a timer written at call start closes calls whose room finished without "
           f"`/end` (LiveKit webhooks are not guaranteed), with failure class `room_closed`. Done when: AC4 passes in "
           f"`apps/backend/tests/integration/voice/test_failure_paths.py` (no pending booking after each path).",
           acs=[4], deps=["E11-S01-T04"])
    s.task("OPS", OPSE, 4, "Page on-call for speech outages and an unreachable SIP service",
           "Alarms: STT breaker open pages the on-call; a synthetic SIP OPTIONS check every minute against LiveKit "
           "SIP; failover-route usage counted; each alarm links the voice runbook. Done when: AC1 and AC2 alarms fire "
           "in a staging drill.",
           acs=[1, 2], deps=["T02", "P5-S04-T02", "P5-S05-T01"])
    s.task("SEC", SECE, 2, "Review voice failure handling for safe outcomes",
           "Verifies CTL-27 (failures end in a person or a clear message, never silence or a loop) and CTL-49 (no "
           "partial booking on any failure path). Done when: AC3 and AC4 are confirmed.",
           acs=[3, 4], deps=["T03", "T04"])
    needs_doc("E11-S12")
    s.task("DOC", OPSE, 3, "Add voice failure modes to the runbook",
           "Runbook sections in `docs/operations/voice.md`: SIP down and provider failover, speech outage and the "
           "breaker, how to run the onboarding failover test. Done when: AC1 and AC2 drills follow it.",
           acs=[1, 2], deps=["T01", "T05"])
    s.qa(8, "Automate AC1-AC4: failover drill evidence, breaker at 50% over 60 s with recorded message and "
         "transfer, silence timers, and a failure class with no pending booking on each path. Done when: all four "
         "pass.")
