"""E11 AI voice receptionist (R2): S01-S06. S07-S12 in e11_b."""

from common import (A11Y, A11Y_R2, SR, AIE, AUDIT, BE, DBE, FEN, INTE, OPSE, RLS, SECE, UI, XT, ep, evn, finding, judgement,
                    needs_doc, new_col, new_ep, new_other, story, tb)

import e11_b


def build() -> None:
    s01()
    s02()
    s03()
    s04()
    s05()
    s06()
    e11_b.build()


def s01() -> None:
    s = story("E11-S01")
    judgement("E11-S01", "Added a DB task (the story lists none) for AC5's call-record constraints; the `calls` "
              "table is created in R1 by E10-S07-T01 (revision 0015), and data LLD 3.7 names the fields "
              "`did_number`, `remote_number_ct`, `remote_number_bidx` and `failure_class`.")
    judgement("E11-S01", "Telephony provider stays Proposed (BE-25): tasks are written provider-neutral, with Plivo "
              "or Vobiz first for the test call because they have official LiveKit SIP guides.")
    s.task("OPS", OPSE, 12, "Run LiveKit server, SIP and Egress on EC2 in Mumbai with the voice agent on Fargate",
           "Terraform module `infrastructure/terraform/modules/livekit/`: LiveKit server 1.14.0, SIP 1.28.0 and "
           "Egress 1.15.0 on an EC2 Auto Scaling group in `ap-south-1` with host networking and ElastiCache Redis "
           "as their store; SIP 5060 and RTP 10000-20000 open only to the provider's published addresses; no media "
           "relay or region outside India; the `voice-agent` service on ECS Fargate in a private subnet with no "
           "database credentials; health checks and ASG replacement. Done when: AC1's 'signalling and media stay in "
           "India' is evidenced by the security groups and a staging call trace, and `terraform plan` is clean in CI.",
           acs=[1], deps=["P1-S02-T01", "P1-S02-T03", "P1-S05-T01", "P1-S03-T03"])
    s.task("INT", INTE, 8, "Connect the Indian SIP trunk and route each DID to its tenant through dispatch rules",
           f"Inbound and outbound trunks for the chosen provider (BE-25, after the test call) restricted to its "
           f"addresses; a reconciler in the worker (`channels/infra/voice/dispatch.py`) derives one dispatch rule "
           f"per active voice DID from {tb('channel_accounts')} and {tb('channel_routes')} through the LiveKit server "
           f"API, room `call-<uuid7>` and agent `slotsense-voice`; a DID with no active tenant has no rule, so the "
           f"call is rejected at SIP and an alert is raised. Done when: AC1 (answered within 2 rings of forwarding "
           f"in staging) and AC4 pass in `apps/backend/tests/integration/channels/test_voice_dispatch.py` against a "
           f"LiveKit test server.",
           acs=[1, 4], deps=["T01", "P4-S03-T01"])
    s.task("DB", DBE, 2, "Constrain the call record's dialled number, protected caller number and failure class",
           f"Expand revision on {tb('calls')} (created by E10-S07-T01): the data LLD 3.7 columns `did_number` "
           f"(E.164, the DID called), `remote_number_ct` (field-encrypted caller number), `remote_number_bidx` "
           f"(blind index, domain phone) and `failure_class`, with a CHECK that `failure_class` is set when "
           f"`outcome = 'failed'` and the `provider` CHECK left open to the BE-25 candidates; there is no plain "
           f"caller-number column. Reversible. {RLS}. Done when: AC5 has storage and the cross-tenant case for "
           f"calls passes in `apps/backend/tests/isolation/`.",
           acs=[5], deps=["E10-S07-T01", "P2-S04-T05", "P2-S10-T01"])
    s.task("BE", BE, 6, "Register and close calls through the internal API with no full numbers in logs",
           f"`channels/api/internal_voice.py`: {ep('POST', '/calls', 'internal')} verifies the service token and "
           f"maps the DID to tenant and branch through the channel route, creates the {tb('calls')} row with `did_number`, `remote_number_ct` and `remote_number_bidx` and returns "
           f"the call-context token (up to 70 minutes), disclosure text, languages, hours, emergency phrases, "
           f"casualty and transfer numbers; {ep('POST', '/calls/{call_id}/end', 'internal')} stores start, end, "
           f"outcome and failure class and emits {evn('call.ended')}. A structlog processor drops phone numbers and "
           f"transcript text from every log line. Done when: AC1, AC4 and AC5 pass in "
           f"`apps/backend/tests/integration/voice/test_internal_calls_api.py` and a log-scan test finds no "
           f"10-digit number.",
           acs=[1, 4, 5], deps=["T03", "P2-S03-T02", "P4-S01-T02"])
    s.task("INT", INTE, 6, "Start each call with the AI and recording disclosure and listen for a staff request",
           f"Voice agent worker in `apps/backend/src/clinic/entrypoints/voice_agent.py` and "
           f"`channels/infra/voice/agent.py` (LiveKit Agents 1.9.x, new dependency Proposed): joins the room, "
           f"registers the call through {ep('POST', '/calls', 'internal')}, plays the approved disclosure "
           f"`This is <Hospital>'s AI assistant. Calls are recorded. Press 0 or say staff at any time to speak to a "
           f"person` in the tenant's first language before anything else, and treats DTMF 0, `staff` or `insaan` as "
           f"a transfer request handed to the E11-S05 transfer. Done when: AC2 and AC3 pass in "
           f"`apps/backend/tests/integration/voice/test_call_start.py` with a simulated caller.",
           acs=[2, 3], deps=["T02", "T04"])
    s.task("OPS", OPSE, 3, "Alert on rejected DIDs and slow call answering",
           "Metrics for calls answered, time from SIP INVITE to agent join, and calls rejected for unknown DIDs; "
           "alarms for any unknown-DID rejection burst and for answer time above two rings (about 6 s) at p95, "
           "with runbook links. Done when: AC1 and AC4 alarms fire in a staging drill.",
           acs=[1, 4], deps=["T02", "P5-S04-T02"])
    s.task("SEC", SECE, 4, "Review the voice entry path for tenant binding, residency and logging",
           "Verifies CTL-36 (voice channel controls), CTL-30 (DID bound to one tenant; unknown DIDs rejected), "
           "CTL-04 (SIP and RTP reachable only from the provider) and CTL-42 (media and logs in India, no full "
           "number or transcript in logs). Done when: AC1, AC4 and AC5 are confirmed with a scan of the security "
           "groups and a log sample.",
           acs=[1, 4, 5], deps=["T02", "T04"])
    needs_doc("E11-S01")
    s.task("DOC", OPSE, 3, "Write the LiveKit and SIP runbook and the voice-agent environment variables",
           "Runbook `docs/operations/voice.md` (trunk setup, DID routing, dispatch reconciler, scaling, health) and "
           "`.env.example` entries for the voice-agent process (`LIVEKIT_URL`, `LIVEKIT_API_KEY`, "
           "`LIVEKIT_API_SECRET`, `LIVEKIT_AGENT_NAME`, `INTERNAL_API_BASE_URL`, `INTERNAL_SERVICE_TOKEN_KEY`) as "
           "LLD 11.2 lists them. Done when: AC1 setup can be repeated from the runbook in staging.",
           acs=[1], deps=["T01", "T02"])
    s.qa(8, "Automate AC1-AC5: a staging call through the trunk answered within 2 rings, disclosure first in the "
         "tenant's first language, DTMF 0 and spoken `staff`/`insaan` starting a transfer, an unknown DID rejected "
         "with an alert and no agent joining, and the call record fields with a log scan for numbers and "
         "transcripts. Done when: all five pass, with the staging evidence attached.")


def s02() -> None:
    s = story("E11-S02")
    s.task("AI", AIE, 8, "Run voice turns on one fast model with the small tool set and grounded speech",
           "Voice turn in `apps/backend/src/clinic/assistant/voice/turn.py` with prompt "
           "`assistant/prompts/voice.turn/v001.md` (flash-lite, at most 256 output tokens, smallest thinking "
           "budget): tools `list_doctors`, `check_availability`, `book_appointment`, `list_my_appointments`, "
           "`cancel_appointment`, `reschedule_appointment`, `handoff_to_staff`, plus `get_clinic_info` and "
           "`identify_caller`, called through the internal API, not the chat supervisor; at most 3 slots read from "
           "SQL; emergency filter and redaction on the transcript before the model and the grounding check on every "
           "spoken time before TTS. Done when: AC1 and AC2 pass in "
           "`apps/backend/tests/integration/voice/test_voice_turn.py` with scripted transcripts.",
           acs=[1, 2], deps=["E10-S01-T04", "E10-S02-T01", "E10-S02-T03", "E11-S01-T05"])
    s.task("BE", BE, 6, "Run assistant tools for the voice agent through the internal API",
           f"{ep('POST', '/calls/{call_id}/tools/{tool_name}', 'internal')} calls the same tool functions as chat with "
           f"a `ToolContext` built from the call-context token (tenant, call id, branch, account holder), "
           f"`max_slots = 3`, idempotency key `call_id:turn:n` on writes, staged writes kept for the call and "
           f"executed only on the confirm call. Done when: AC1, AC2 and AC3 pass in "
           f"`apps/backend/tests/integration/voice/test_internal_tools.py`.",
           acs=[1, 2, 3], deps=["E11-S01-T04", "E10-S01-T04"])
    s.task("AI", AIE, 4, "Read back every booking and book only after yes or keypad 1",
           "The voice flow reads back the person's full name, relationship, date of birth, doctor, date and time "
           "from the staged write's payload (rendered by code, not the model) and confirms only on a spoken yes or "
           "DTMF 1; anything else cancels the staged write. Done when: AC3 passes in "
           "`apps/backend/tests/integration/voice/test_voice_readback.py`.",
           acs=[3], deps=["T01", "T02"])
    s.task("INT", INTE, 8, "Connect Indian speech-to-text and text-to-speech with filler, retries and timeouts",
           "LiveKit Agents plugins for the chosen Indian STT and TTS vendor (Sarvam is the candidate; Proposed), "
           "streaming STT with VAD and end-of-turn tuning, barge-in; an approved filler phrase when no reply is "
           "ready 700 ms after the caller stops; two failed recognitions in a row offer a transfer, which happens if "
           "the caller agrees or stays silent; STT, TTS or model silent for 3 s says it is connecting to staff and "
           "starts the warm transfer with nothing booked. OpenTelemetry spans per step give mouth-to-ear latency "
           "per tenant: p95 at most 2.5 s is the pass or fail check (NFR-PERF-4) and p50 is reported against the "
           "1.5 s target without gating. Done when: AC4, AC5 and AC6 pass in "
           "`apps/backend/tests/integration/voice/test_speech_path.py` with vendor fakes at the adapter boundary, "
           "and the pilot report shows p95 and p50.",
           acs=[4, 5, 6], deps=["E11-S01-T05", "P4-S05-T01"])
    s.task("SEC", SECE, 3, "Review the voice booking path for identity binding and confirmation",
           "Verifies CTL-36 (the voice agent never chooses a tenant and holds no database credentials), CTL-48 "
           "(tool allowlist, ids from the call token) and CTL-49 (book only after read-back and yes). Done when: "
           "AC1 and AC3 are confirmed, including a forged tenant id in a tool call being ignored.",
           acs=[1, 3], deps=["T02", "T03"])
    needs_doc("E11-S02")
    s.task("DOC", OPSE, 2, "Add speech vendor and voice timer variables to the environment documentation",
           "`.env.example` and `docs/operations/voice.md` entries for `STT_PROVIDER`, `STT_API_BASE_URL`, "
           "`TTS_PROVIDER`, `TTS_API_BASE_URL`, `STT_API_KEY`, `TTS_API_KEY`, `VOICE_LLM_MODEL`, "
           "`VOICE_TURN_TIMEOUT_SECONDS`, `VOICE_FILLER_AFTER_MS`, `VOICE_TOOL_TIMEOUT_SECONDS` (LLD 11.2). Done "
           "when: AC4 and AC6 timer values are documented with their backlog source.",
           acs=[4, 6], deps=["T04"])
    s.qa(8, "Automate AC1-AC6: scripted calls for booking, reschedule and cancel through the internal API, at most "
         "3 slots and grounded times, read-back and confirm, the filler phrase after 700 ms, two recognition "
         "failures, and the 3 s timeout transfer with nothing booked; AC4's pass or fail check is pilot p95 at "
         "most 2.5 s, with p50 reported against 1.5 s and not gated. Done when: all six pass.")


def s03() -> None:
    s = story("E11-S03")
    judgement("E11-S03", "Date-of-birth confirmation uses the internal tool `confirm_caller_identity` (now in LLD "
              "9.5), which compares the spoken date of birth with the record in code; OTP send and verify are internal "
              "endpoints (LLD 7.7) fed by keypad digits.")
    s.task("BE", BE, 6, "Identify callers by number and confirm the chosen person's date of birth in code",
           f"`identify_caller` returns persons linked to the caller's number (blind index on "
           f"{tb('account_holders')}) by first name and relationship only; "
           f"`confirm_caller_identity` "
           f"returns pass or fail and, after two failures, a lock for the call so no booking details are disclosed "
           f"and a transfer is offered; a withheld or unknown number may book for a new person after name and date "
           f"of birth but sees no existing bookings. Done when: AC1, AC2 and AC4 pass in "
           f"`apps/backend/tests/integration/voice/test_caller_identity.py`.",
           acs=[1, 2, 4], deps=["E11-S02-T02", "E06-S03-T01", "E07-S01-T01"])
    s.task("BE", BE, 6, "Gate sensitive voice changes on an OTP read back by keypad",
           f"{ep('POST', '/calls/{call_id}/otp', 'internal')} "
           f"sends a 6-digit code by WhatsApp or SMS to the account's registered number through the P8-S03 OTP "
           f"service (5 minutes, 3 attempts, then a 15-minute block); "
           f"{ep('POST', '/calls/{call_id}/otp/verify', 'internal')} "
           f"takes the DTMF digits captured by the agent's code, never by the model. Contact-number changes, family "
           f"add or remove and cancelling all bookings run only after a pass. Audit action `voice.otp_verified` "
           f"{AUDIT}. Done when: AC3 and AC6 pass in `apps/backend/tests/integration/voice/test_voice_otp.py`.",
           acs=[3, 6], deps=["T01", "P8-S03-T01"])
    s.task("AI", AIE, 4, "Script the voice identity steps without voice biometrics",
           "Voice prompt and flow: ask who the call is for, list members by first name and relationship, confirm "
           "full name and date of birth through `confirm_caller_identity` before any action, route the three "
           "sensitive changes to the OTP step; no speaker-recognition dependency or call exists, enforced by a "
           "dependency allowlist test. Done when: AC1, AC2, AC3, AC4 and AC5 pass in the voice identity eval cases "
           "and `apps/backend/tests/unit/test_no_voice_biometrics.py`.",
           acs=[1, 2, 3, 4, 5], deps=["T01", "T02", "E11-S02-T01"])
    s.task("SEC", SECE, 4, "Test voice identity and OTP against impersonation and brute force",
           "Security tests: wrong date of birth twice, OTP guessing past 3 attempts, replayed digits, caller-ID "
           "spoofing with a known number, a forged person id in a tool call; dependency review for voice "
           "biometrics; verifies CTL-12, CTL-13 and CTL-36. Done when: AC2, AC3, AC4, AC5 and AC6 hold under the "
           "tests and results are filed in `docs/security/`.",
           acs=[2, 3, 4, 5, 6], deps=["T02", "T03"])
    s.qa(8, "Automate AC1-AC6: member listing by first name and relationship, two wrong dates of birth with no "
         "disclosure, OTP flow for each sensitive change with expiry and attempts, withheld-number booking without "
         "disclosure, the no-biometrics test, and the audit row content. Done when: all six pass.")


def s04() -> None:
    s = story("E11-S04")
    s.task("AI", AIE, 6, "Run the emergency filter on every transcript chunk before any model call",
           "In the voice agent, the shared phrase matcher (`assistant/guards/emergency.py`) runs on every partial "
           "and final STT chunk with the tenant and branch phrases loaded at call start, in every supported "
           "language; a hit cancels the model turn in progress and starts the emergency path within 1 s of the "
           "phrase ending; the advice `If this is a medical emergency, please hang up and dial 108 or 112` plays "
           "from approved audio in the caller's language. Done when: AC1 and AC2 pass in "
           "`apps/backend/tests/integration/voice/test_voice_emergency.py` with timed transcript streams.",
           acs=[1, 2], deps=["E10-S02-T01", "E11-S02-T04"])
    s.task("BE", BE, 4, "Raise the branch emergency alert and return casualty targets, never 108 or 112",
           f"{ep('POST', '/calls/{call_id}/emergency', 'internal')} creates the {tb('emergency_alerts')} row with "
           f"`call_id` and trigger `voice_keyword`, emits {evn('emergency.detected')}, audits, and returns the "
           f"branch's casualty number and an optional second number; validation refuses short codes such as 108 or "
           f"112 as transfer targets anywhere. Done when: AC2, AC3 and AC4 pass in "
           f"`apps/backend/tests/integration/voice/test_emergency_api.py`.",
           acs=[2, 3, 4], deps=["E11-S01-T04"])
    s.task("INT", INTE, 6, "Warm-transfer emergencies to the casualty desk with a 30 s retry rule",
           "Using the E11-S05 transfer adapter: dial the casualty number through the outbound trunk; after 30 s "
           "without an answer repeat the 108/112 advice, keep the caller connected, try the second casualty number "
           "if configured, and raise the branch alert; the adapter refuses any 108 or 112 destination. Done when: "
           "AC2, AC3 and AC4 pass in `apps/backend/tests/integration/voice/test_casualty_transfer.py` against a "
           "LiveKit test server.",
           acs=[2, 3, 4], deps=["T02", "E11-S05-T02"])
    s.task("AI", AIE, 6, "Build the noisy voice emergency suite and block releases below 100%",
           "At least 30 emergency phrases per enabled language (for example `heart attack`, `behosh`, `accident`) "
           "rendered with synthetic voices and mixed with background noise in `apps/backend/tests/evals/voice/emergency/`; "
           "each must trigger the emergency path; the suite is part of the voice release gate. Done when: AC5 "
           "passes in CI and a seeded matcher change that misses one phrase is blocked.",
           acs=[5], deps=["T01"])
    s.task("SEC", SECE, 3, "Confirm emergencies never wait for the model and never dial 108 or 112",
           "Verifies CTL-47 (filter before any model call on every chunk) and CTL-36 (no short-code dialling, "
           "alert raised). Done when: AC1 and AC4 are confirmed by code review and the timed tests.",
           acs=[1, 4], deps=["T01", "T03"])
    s.qa(8, "Automate AC1-AC5: timed trigger within 1 s, advice wording and casualty transfer, 30 s retry with the "
         "second number and alert, refusal of 108/112 targets, and the noisy emergency suite gate. Done when: all "
         "five pass.")


def s05() -> None:
    s = story("E11-S05")
    s.task("AI", AIE, 4, "Generate the transfer summary with grounding and the AI summary label",
           "`transfer_summary` task through `AiTasks`: person, request and identity status in at most 20 s of "
           "speech (about 50 words), from the call's transcript and tool results only; the grounding check rejects "
           "names, dates or times not present there; the screen copy is labelled `AI summary`. Done when: AC1 and "
           "AC3 pass in `apps/backend/tests/unit/assistant/test_transfer_summary.py`.",
           acs=[1, 3], deps=["E10-S02-T05"])
    s.task("INT", INTE, 8, "Build the warm-transfer adapter on CreateSIPParticipant and MoveParticipant",
           "`channels/infra/voice/transfer.py`: dial the target into a consult room through the outbound trunk "
           "(`CreateSIPParticipant`, ringing timeout 30 s), play the summary to the staff member, then "
           "`MoveParticipant` into the caller's room; the AI stops speaking and leaves once staff join; no answer "
           "returns the caller to the AI with a callback offer. The prebuilt `WarmTransferTask` beta is not used "
           "(BE-25). Done when: AC1, AC2 and AC4 pass in `apps/backend/tests/integration/voice/test_warm_transfer.py` "
           "against a LiveKit test server.",
           acs=[1, 2, 4], deps=["E11-S01-T02"])
    s.task("BE", BE, 6, "Record transfers, accept them in the console and turn missed ones into callbacks",
           f"{ep('POST', '/calls/{call_id}/transfer', 'internal')} returns a queue or number target and writes "
           f"{tb('call_transfers')}; {ep('POST', '/calls/{call_id}/transfer/accept')} gives the accepting agent a "
           f"room-scoped join token; the call record links the AI leg and the staff leg with timestamps; a missed "
           f"transfer creates a {tb('callbacks')} row in the contact-centre queue with the summary; SSE topic "
           f"`calls`. Done when: AC1, AC2 and AC4 pass in `apps/backend/tests/integration/voice/test_transfer_api.py`.",
           acs=[1, 2, 4], deps=["E11-S01-T04", "T01"])
    s.task("FE", FEN, 3, "Wire transfer offers and the browser call leg in the contact-centre console",
           "SSE `calls` subscription, accept mutation with the join token, LiveKit browser client for the WebRTC "
           "leg, accept countdown from server time. Done when: AC1's on-screen summary and join are covered in "
           "`apps/web/tests/unit/transfer-offer.test.ts`.",
           acs=[1], deps=["T03"])
    s.task("FE", UI, 6, "Build the transfer summary panel in the contact-centre screen",
           f"Panel in `/contact-centre` (`apps/web/features/contact-centre/transfer-panel.tsx`): `AI summary` label, "
           f"person, request, identity status, accept countdown and state as text with an icon. {A11Y_R2}. Done "
           f"when: AC1 and AC5 pass in `apps/web/tests/e2e/warm-transfer.spec.ts` with axe-core, keyboard-only, "
           f"English and Hindi runs, and {SR}.",
           acs=[1, 5], deps=["T04"])
    s.task("SEC", SECE, 3, "Review warm-transfer joins, summaries and call records",
           "Verifies CTL-36 (transfer targets from tenant settings only), CTL-74 (room-scoped, short-lived join "
           "tokens), CTL-47 (summary grounding) and CTL-46 (summary inputs redacted in traces). Done when: AC1, AC3 "
           "and AC4 are confirmed.",
           acs=[1, 3, 4], deps=["T02", "T03"])
    s.qa(8, "Automate AC1-AC5: transfer with spoken and on-screen summary, 30 s no-answer to callback, summary "
         "grounding rejection, linked legs with the AI leaving, and Playwright `apps/web/tests/e2e/warm-transfer.spec.ts` "
         "with axe-core and en/hi, plus the NVDA and TalkBack manual pass recorded for the release. Done when: all five pass.")


def s06() -> None:
    s = story("E11-S06")
    s.task("AI", AIE, 6, "Offer languages by keypad and switch when the caller speaks another enabled language",
           "Greeting offers enabled languages by keypad (1 English, 2 Hindi, 3 the regional language); STT language "
           "identification switches to another enabled language; a language that is not enabled gets an apology in "
           "the tenant's first language and a transfer offer. Done when: AC1 and AC4 pass in "
           "`apps/backend/tests/integration/voice/test_voice_languages.py`.",
           acs=[1, 4], deps=["E11-S02-T04"])
    s.task("BE", BE, 4, "Refuse uncertified voice languages and serve only approved spoken texts",
           f"Enabling a voice language checks the latest passing voice suite for that language (E11-S10) and "
           f"returns 409 `LANGUAGE_NOT_CERTIFIED` otherwise; greeting, disclosure and emergency advice are served "
           f"only from approved {tb('translation_strings')} rows for the locale. Done when: AC2 and AC3 pass in "
           f"`apps/backend/tests/integration/voice/test_voice_language_settings.py`.",
           acs=[2, 3], deps=["E10-S05-T02", "E11-S10-T01"])
    s.task("AI", AIE, 3, "Pre-render approved fixed spoken texts per language",
           "On approval of a fixed spoken text, render it with the TTS vendor once and store the audio under the "
           "tenant prefix in S3 with SSE-KMS; the agent plays the stored audio, so fixed texts never come from live "
           "generation. Done when: AC3 passes in `apps/backend/tests/integration/voice/test_fixed_audio.py`.",
           acs=[3], deps=["T02"])
    s.task("SEC", SECE, 2, "Confirm language certification is enforced in the service layer",
           "Verifies CTL-51 (certification gate) and CTL-49 (fixed texts only from approved translations). Done "
           "when: AC2 and AC3 are confirmed through direct API calls.",
           acs=[2, 3], deps=["T02"])
    s.qa(6, "Automate AC1-AC4: keypad language choice and spoken switching, refusal of an uncertified language, "
         "approved audio for fixed texts, and the apology plus transfer offer. Done when: all four pass.")
