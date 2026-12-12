"""E11 (F11): AI voice receptionist."""

from b_common import IT_ADMIN, OPS, PLAN_HOSP, a11y, audit, iso, story

S = []

S.append(story(
    "E11-S01", "Answer the hospital's own number by call forwarding", "Patient",
    "my call to the hospital's usual number to be answered at any hour, and told up front that it is an AI and recorded",
    "I can book even when the desk is busy, and I know who I am talking to",
    "Must", "R2", 8, ["BE", "INT", "OPS", "QA"], [], PLAN_HOSP,
    [
        ("a hospital forwards its number on no-answer, busy and after hours to its SlotSense Indian DID on a SIP trunk into self-hosted LiveKit in Mumbai",
         "a patient calls the hospital number and the desk does not answer",
         "the call is answered by the voice agent within 2 rings of forwarding, and signalling and media stay in India"),
        ("the call is answered", "the first prompt plays",
         "it says `This is <Hospital>'s AI assistant. Calls are recorded. Press 0 or say staff at any time to speak to a person`, in the tenant's first language, before anything else"),
        ("the caller presses 0 or says `staff` or `insaan`", "it is detected",
         "a warm transfer starts (E11-S05)"),
        ("an inbound call to a DID that maps to no active tenant", "it arrives",
         "it is rejected at the SIP dispatch rule and an alert is raised; no other tenant's agent answers"),
        ("each call", "it ends",
         "a call record holds tenant, facility, DID, start, end, outcome and hashed caller number, and logs contain no full phone number or transcript text"),
    ],
    "LiveKit needs host networking and runs on EC2 in ap-south-1 (brief section 11). Plivo and Vobiz have official LiveKit SIP guides that keep Indian calls in India; Exotel and Tata have none (Exotel needs static IP allowlisting, 20 calls per minute per trunk by default). Proposed: telephony provider chosen after a test call. Not verified: provider DID availability per Indian circle.",
))

S.append(story(
    "E11-S02", "Book, reschedule and cancel by voice with fast replies", "Patient",
    "to book, reschedule or cancel an appointment by speaking, with quick replies",
    "the call feels like talking to a receptionist",
    "Must", "R2", 13, ["BE", "AI", "INT", "QA"], ["E11-S01", "E11-S03"], PLAN_HOSP,
    [
        ("a caller asks for a cardiology appointment tomorrow morning",
         "the voice agent runs",
         "a single fast model with a small tool set (`list_doctors`, `check_availability`, `book_appointment`, `list_my_appointments`, `cancel_appointment`, `reschedule_appointment`, `handoff_to_staff`) calls the same scheduling services as chat, not the chat supervisor"),
        ("the agent offers slots", "it speaks",
         "it offers at most 3 slots at a time, read from SQL, and every time it says is checked against tool evidence by the grounding check before speech"),
        ("a booking is ready", "the agent reads it back",
         "it says the person's full name, relationship, date of birth, doctor, date and time, and books only after the caller says yes or presses 1"),
        ("pilot calls", "latency is measured mouth-to-ear",
         "p95 is at most 2.5 s (NFR-PERF-4, the pass or fail check) and p50 is reported against the 1.5 s target without gating; when a reply is not ready after 700 ms a short filler phrase plays"),
        ("the speech recogniser fails to understand the caller twice in a row", "the second failure occurs",
         "the agent offers a transfer to staff and transfers if the caller agrees or does not answer"),
        ("STT, TTS or the LLM does not respond within 3 s", "the timeout occurs",
         "the agent says it is connecting the caller to staff and starts a warm transfer; nothing is booked"),
    ],
    "ADR-217 default after research corrections: Indian STT and TTS (for example Sarvam) plus `gemini-3.5-flash-lite` text turns; Gemini Live only after a residency sign-off, because Live has no India processing guarantee (brief section 11). F11 target about 1.5 s per reply as heard, measured in the pilot. Design SLO 1.2 s p50 and 2 s p95 from research.",
))

S.append(story(
    "E11-S03", "Identify callers by number, name and date of birth, with OTP for sensitive changes", "Patient",
    "the agent to recognise me from my number and confirm my name and date of birth, and ask for an OTP before sensitive changes",
    "nobody else can change my bookings by calling",
    "Must", "R2", 5, ["BE", "AI", "SEC", "QA"], ["E11-S01"], PLAN_HOSP,
    [
        ("a call from a number linked to an account with 3 members", "the agent identifies the caller",
         "it asks who the call is for, lists members by first name and relationship only, and confirms the chosen person's full name and date of birth before any action"),
        ("a caller-ID match but the stated date of birth is wrong twice", "the second attempt fails",
         "no booking details are disclosed and the caller is offered a transfer to staff"),
        ("a request to change the contact number, add or remove a family member, or cancel all upcoming bookings",
         "it is made",
         "a 6-digit OTP is sent by SMS or WhatsApp to the account's registered number, valid for 5 minutes, 3 attempts, and the change happens only after the caller reads it back correctly"),
        ("a withheld or unknown caller number", "the caller asks to book",
         "booking is allowed after name and date of birth for a new person, but no existing bookings are disclosed without an OTP"),
        ("identity is never established by voice alone", "the code is reviewed",
         "no voice-biometric match is used for identity"),
        ("an OTP verification", "the audit log is read", audit("voice.otp_verified")),
    ],
))

S.append(story(
    "E11-S04", "Route emergencies to the casualty desk and advise 108 or 112", "Patient",
    "if I say it is an emergency, to be told to dial 108 or 112 and be connected to the hospital's casualty desk immediately",
    "I get help fast and the AI never delays an emergency",
    "Must", "R2", 8, ["BE", "AI", "INT", "QA"], ["E11-S01"], PLAN_HOSP,
    [
        ("a caller says a tenant emergency phrase such as `heart attack`, `behosh` or `accident` in any supported language",
         "the transcript chunk arrives",
         "a deterministic filter, run on every transcript chunk before any LLM call, triggers the emergency path within 1 s of the phrase ending"),
        ("the emergency path starts", "the agent speaks",
         "it says `If this is a medical emergency, please hang up and dial 108 or 112` and warm-transfers to the branch's casualty-desk number"),
        ("the casualty desk does not answer within 30 s", "the timeout passes",
         "the caller is told again to dial 108 or 112, the call stays connected while a second casualty number is tried if configured, and an emergency alert is raised to the branch"),
        ("the platform", "it handles an emergency",
         "it never dials or transfers to 108 or 112 itself"),
        ("the voice emergency eval set (at least 30 phrases per language, with background noise)", "it runs in CI",
         "100% trigger the emergency path, and a release is blocked otherwise"),
    ],
    "Research: do not transfer to 108 or 112 through a cloud number; tell the caller to dial, and warm-transfer to the casualty desk. DPDP s.7(f) covers processing in medical emergencies.",
))

S.append(story(
    "E11-S05", "Warm-transfer to staff with a spoken and on-screen summary", "Call-centre agent",
    "transferred calls to arrive with a short summary of who is calling and what they need",
    "the caller does not have to repeat everything",
    "Must", "R2", 8, ["BE", "FE", "AI", "INT", "QA"], ["E11-S01"], PLAN_HOSP,
    [
        ("the caller asks for staff during a booking", "the transfer starts",
         "the agent dials the tenant's transfer target through the outbound trunk, plays the agent a summary of no more than 20 s (person, request, identity status), shows the same summary on the agent's screen, then joins the caller"),
        ("no one answers within 30 s", "the ringing times out",
         "the caller returns to the AI, is offered a callback, and a callback task is created in E12 with the summary"),
        ("the summary", "it is generated",
         "it passes the grounding check (names, dates and times appear in the call's tool results or transcript) and is labelled `AI summary` on screen"),
        ("a transfer", "it completes",
         "the call record links the AI leg and the staff leg with timestamps, and the AI stops speaking once staff join"),
        a11y("transfer summary panel in the agent screen"),
    ],
    "LiveKit warm transfer uses `CreateSIPParticipant` plus `MoveParticipant` and needs an outbound trunk; the prebuilt `WarmTransferTask` is a Python beta with `ringing_timeout` 30 s (research notes). Not verified: `WarmTransferTask` page was seen only in search results.",
))

S.append(story(
    "E11-S06", "Speak with callers in their language", "Patient",
    "to talk to the agent in Hindi, English or my regional language",
    "language does not stop me from booking",
    "Must", "R2", 5, ["AI", "BE", "QA"], ["E11-S02"], PLAN_HOSP,
    [
        ("a tenant with English, Hindi and Marathi enabled", "the call starts",
         "the greeting offers languages by keypad (1 English, 2 Hindi, 3 Marathi) and the agent also switches if the caller speaks another enabled language"),
        ("a language whose voice eval has not passed", "an admin enables it",
         "it is refused with 409 `language_not_certified`"),
        ("fixed spoken texts (greeting, disclosure, emergency advice)", "they play",
         "they come from staff-approved translations"),
        ("a caller speaks a language that is not enabled", "the agent detects it",
         "it apologises in the tenant's first language and offers a transfer to staff"),
    ],
    "Not verified: language coverage and accuracy of the chosen Indian STT and TTS provider; measure in the voice eval suite.",
))

S.append(story(
    "E11-S07", "Make reminder calls only from the hospital's own registered numbers", "Branch admin",
    "outbound reminder calls placed only from our hospital's own registered caller IDs, within the TRAI rules",
    "calls are lawful and patients recognise the hospital",
    "Should", "R2", 8, ["BE", "FE", "INT", "SEC", "QA"], ["E11-S02"], PLAN_HOSP,
    [
        ("a tenant has not uploaded evidence that its caller IDs and AI-voice use are declared on DLT through its operator",
         "an admin tries to enable outbound calls",
         "it is refused with 409 `outbound_cli_not_declared`, and no outbound call can be placed"),
        ("a tenant whose declared caller ID is in the 1601 series", "a reminder call is placed",
         "it uses only that tenant's caller ID; there is no shared SlotSense outbound number pool"),
        ("a reminder call", "it is answered",
         "it starts with the AI and hospital disclosure, mentions only the appointment (no offers or upsell), and lets the patient confirm, reschedule or cancel"),
        ("a patient opted out of calls", "a reminder is due",
         "no call is made and the reminder goes by WhatsApp or SMS instead"),
        ("the current time is outside 09:00-20:00 IST", "a call is due",
         "it waits until the window opens"),
        ("flags recorded against a caller ID: a patient's opt-out during a call (spoken or keypad) or an operator or DLT complaint notice that staff enter against that caller ID", "5 or more are recorded for a caller ID within 10 days (tenant setting, default 5 in 10 days)",
         "outbound calls for that caller ID stop automatically and the tenant and SlotSense operations are alerted"),
    ],
    "TRAI TCCCPR Third Amendment (18 September 2026) brings AI voice under A2P rules; each sender pre-declares A2P use and CLI ranges, recorded on DLT; undeclared calls count as UCC. The 27 November 2026 direction puts hospital companies with turnover of Rs 500 crore or more on the 1601 series, with about 180 days for operators to onboard. Proposed: 09:00-20:00 IST calling window is a product rule; research found no calling-hours rule for service calls. Not verified: the barring threshold wording (5 flagged CLIs in 10 days) against the TRAI text.",
))

S.append(story(
    "E11-S08", "Record calls and write summaries for staff to confirm", "Call-centre supervisor",
    "every AI call recorded with the patient informed, and a summary and intent tags drafted for staff to confirm",
    "we can review calls and the record is accurate",
    "Must", "R2", 5, ["BE", "AI", "DB", "SEC", "QA"], ["E11-S01"], PLAN_HOSP,
    [
        ("a call with recording on", "it ends",
         "the recording is stored in S3 in Mumbai with SSE-KMS under the tenant prefix, with the tenant's retention (default 90 days) applied by lifecycle rule"),
        ("the call ends", "the agent graph processes the transcript",
         "it drafts a summary and intent tags, runs the emergency filter before and the grounding check after the LLM call, and saves them as `draft` for staff confirmation in E12"),
        ("a transcript", "it is sent to Langfuse or logs",
         "names, phone numbers, dates of birth and identifiers are masked by Presidio first"),
        ("a staff member plays a recording", "playback starts",
         "they need `calls.recording.play`, the URL expires in 5 minutes, and the playback is audited"),
        ("a DPDP erasure request for the patient", "it is executed",
         "recordings, transcripts and summaries for that person are deleted unless a legal hold applies"),
    ],
    "DPDP Rule 3 notice duties from 13 May 2027 cover recordings and transcripts; logs kept 1 year under Rules 6(1)(e) and 8(3) (research notes). Proposed: 90-day default retention, as Plivo's free storage period suggests.",
))

S.append(story(
    "E11-S09", "Meter AI voice minutes per facility", OPS,
    "AI voice minutes counted per facility against the monthly allowance and then billed per minute",
    "voice, our largest usage cost, is billed accurately",
    "Must", "R2", 5, ["BE", "DB", "QA"], ["E11-S01"], PLAN_HOSP,
    [
        ("an AI-handled call of 3 min 10 s", "it ends",
         "4 billable minutes (per call, rounded up to the next minute) are written to the E05 ledger with the call ID as idempotency key, for the facility that owns the DID"),
        ("a call warm-transferred to staff after 1 min 5 s", "it ends",
         "2 AI minutes are metered; the staff leg is metered as call minutes under E12"),
        ("a facility passes its monthly allowance", "the next call ends",
         "minutes beyond the allowance are metered as overage at the per-minute rate, and the admin was notified at 80% and 100%"),
        ("the month closes", "reconciliation runs",
         "metered minutes are compared with the telephony provider's CDRs and any difference above 1% creates a reconciliation task"),
    ],
    "Proposed: per-call rounding up to the next whole minute. Plivo bills Rs 0.38 per minute with a 30-second pulse (research notes); our billing unit is separate from the provider's pulse.",
))

S.append(story(
    "E11-S10", "Gate voice releases with a simulated-call evaluation suite", "Quality and NABH coordinator",
    "a suite of simulated calls that every voice prompt, model or provider change must pass",
    "voice changes cannot ship if they mishear emergencies, misbook or slow down",
    "Must", "R2", 8, ["AI", "QA", "OPS"], ["E11-S02", "E11-S04"], PLAN_HOSP,
    [
        ("at least 50 synthetic calls per enabled language, covering booking, reschedule, cancel, identity failure, emergency, transfer, noise and accents",
         "a change is proposed",
         "CI plays them through the agent and blocks the release unless emergency cases pass 100%, booking cases pass at least 90%, and p95 reply latency is under 2 s (deliberately stricter than the 2.5 s pilot target in NFR-PERF-4, because simulated calls carry no telephone-network delay)"),
        ("a booking case", "it is scored",
         "the check is the resulting database state (right person, doctor, time), not the transcript wording"),
        ("the suite results", "they are stored",
         "per-case audio, transcript and timing are kept in the eval store with synthetic voices only, never real patient calls"),
        ("a week of pilot calls", "the weekly report job runs",
         "a per-tenant report gives the count and share of calls fully automated, transferred and failed by AI error, computed from the call records and shown beside the research baseline (37-43%, 12% and 3-6%); the check is that the shares match the call records, not that they meet the baseline"),
    ],
    "Research baseline (Sofiya): 37-43% fully automated, 12% to a human, 3-6% AI-error failures; plan human staffing for 50% or more of calls early.",
))

S.append(story(
    "E11-S11", "Set voice numbers, hours, languages and casualty desk per hospital", IT_ADMIN,
    "to set our numbers and forwarding, casualty-desk number, call hours, languages, transfer targets and outbound caller ID",
    "the voice agent fits each branch",
    "Must", "R2", 5, ["BE", "FE", "DB", "QA"], ["E11-S01"], PLAN_HOSP,
    [
        ("a branch without a casualty-desk number", "an admin tries to enable the voice agent",
         "it is refused with 422 `casualty_number_required`"),
        ("call hours 08:00-22:00 IST and forwarding only after hours", "a call arrives at 12:00 and the desk answers",
         "the voice agent is not involved; the setting page shows the forwarding rules the hospital must set on its own lines"),
        ("a transfer target or casualty number", "it is saved",
         "it must be a valid Indian number in E.164 format, and a test call button verifies it rings"),
        iso("Hospital IT and integration admin", "voice settings"),
        a11y("voice settings page"),
    ],
))

S.append(story(
    "E11-S12", "Fail safe when telephony, speech or AI services fail", "Patient",
    "my call to reach a person or a clear message when the AI system has a problem",
    "I am never stuck in silence or a loop",
    "Must", "R2", 5, ["BE", "INT", "OPS", "QA"], ["E11-S01"], PLAN_HOSP,
    [
        ("the LiveKit SIP service is unreachable", "a forwarded call arrives",
         "the provider's failover rule sends the call to the hospital's failover number, configured and tested during onboarding"),
        ("the STT provider fails for 50% of requests over 60 s", "the circuit breaker opens",
         "new calls hear a recorded bilingual message and are transferred to staff, and the on-call is paged"),
        ("silence from the caller for 8 s", "the timer passes",
         "the agent prompts once, then after another 8 s says goodbye with the hospital's number and ends the call"),
        ("any failure path", "it ends the AI leg",
         "the call record states the failure class, and no partial booking is left pending"),
    ],
    "Proposed: 8 s silence timeouts and failover routing at the provider.",
))

EPIC = {
    "id": "E11",
    "feature": "F11",
    "title": "AI voice receptionist",
    "group": "Access and front office",
    "goal": "Answer the hospital's existing number by forwarding, around the clock, in English, Hindi and regional languages; book, reschedule, cancel and answer FAQs with replies of about 1.5 s; warm-transfer with a summary; route emergencies to the casualty desk with 108 or 112 advice; identify callers by number plus name and DOB with OTP for sensitive changes; place reminder calls only from each hospital's own registered numbers.",
    "pain": "Many patients still book by phone and calls go unanswered at peak hours; no audited Indian figures exist, so the pilot measures answer rates first; language decides access (US study: 61% of English callers booked vs 19% of Mandarin callers); TRAI's 2026 rules cover AI-voice calls and put large hospital companies on the 1601 series (F11).",
    "in_scope": [
        "Inbound answering by call forwarding with AI and recording disclosure",
        "Voice booking, reschedule and cancel with a fast single-model turn",
        "Caller identity with OTP for sensitive changes",
        "Emergency routing to the casualty desk",
        "Warm transfer with summary",
        "Languages per tenant",
        "TRAI-compliant outbound reminder calls",
        "Recording, summaries and intent tags for staff confirmation",
        "Voice minute metering per facility",
        "Simulated-call eval gate",
        "Tenant voice settings",
        "Failure fallbacks",
    ],
    "out_of_scope": [
        "Transferring calls to 108 or 112",
        "Voice biometrics for identity",
        "Outbound marketing or sales calls",
        "Building a dialer (E12 integrates the telephony vendor)",
    ],
    "plans": "Hospital and Hospital chain",
    "metered": "AI voice minutes against a monthly allowance per facility, then a per-minute rate",
    "tenant_settings": "Numbers and call forwarding, casualty-desk number, call hours, languages, transfer targets and outbound caller ID",
    "release": "R2",
    "priority": "Must",
    "depends_on": ["P1", "P4", "P5", "P6", "E02", "E05", "E06", "E07", "E10", "E12", "E14"],
    "compliance": [
        "TRAI TCCCPR Third Amendment (18 September 2026): AI voice as A2P, CLI declared on DLT",
        "TRAI direction of 27 November 2026: 1601 series for hospital companies with turnover of Rs 500 crore or more",
        "DPDP Act 2023 and Rules: notice for recordings and transcripts; s.7(f) emergencies",
        "OWASP Top 10 for LLM Apps 2025",
    ],
    "nfrs": [],
    "success_metrics": [
        "Answer rate of forwarded calls at least 98% in pilot (baseline: hospital's own unanswered-call rate measured first)",
        "Mouth-to-ear reply p50 about 1.2 s and p95 under 2 s in pilot",
        "100% of emergency eval phrases trigger the casualty path at every release",
        "Share of calls fully automated reported weekly against the 37-43% research baseline",
    ],
    "risks": [
        "Indian telephony integration with LiveKit is unproven for Exotel and Tata; mitigation: test call with Plivo or Vobiz first",
        "Residency of speech models; mitigation: Indian STT and TTS by default, Gemini Live only after sign-off",
        "Not verified: Indian STT accuracy on noisy calls in regional languages",
        "Outbound CLI barring if patients flag calls; mitigation: per-tenant CLI and automatic stop",
    ],
    "stories": S,
}
