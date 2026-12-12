# Voice receptionist (F11, epic E11, ADR-217)

Research: `research_notes/Hospital SaaS phase 2 additions/voice_ai_receptionist.md` (11 Dec 2026) and the
data and cloud research of 12 Dec 2026. Vendor latency claims are marked as such.

## Architecture options (decide in ADR-217 after a pilot A/B test)

| Option | For | Against |
|---|---|---|
| A. `gemini-3.8-live` speech to speech on Vertex | Fewest hops; built-in barge-in and voice activity detection; Hindi, Marathi, Tamil, Telugu, Indian English and more | **No India ML-processing guarantee for the Live API** (https://docs.cloud.google.com/gemini/platform/resources/supported-capabilities); 16 kHz in / 24 kHz out needs resampling from 8 kHz telephony; Indic quality on 8 kHz calls unmeasured |
| B. Cascaded: Indic speech recognition (Sarvam Saaras v3 or similar) -> `gemini-3.5-flash-lite` on SZPT -> Indic text to speech (Sarvam Bulbul) | LLM step has the India commitment; per-stage observability; speech can stay with an Indian vendor | More hops; Bulbul buffers 50 characters by default (Sarvam docs); vendor latency claims ("sub-150ms", "sub-250ms") are not independent |

Default for patient calls until a test call and the residency review say otherwise: option B, because of
residency. Both options use **the same booking tools and confirmation rule as chat** (BRD: "Calls that act
without those tools" are kept out): one fast model with a small tool set (`list_doctors`,
`check_availability`, `book_appointment`, `list_my_appointments`, `cancel_appointment`,
`reschedule_appointment`, `handoff_to_staff`) calling the same scheduling services, not the chat
supervisor (E11-S02-AC1).

## Runtime

- LiveKit Agents 1.9.2 (Python 3.10-3.15) for the agent; LiveKit server, SIP and Egress self-hosted in AWS
  Mumbai. https://pypi.org/project/livekit-agents/
- LiveKit needs host networking, so EC2 (or EKS on EC2 nodes), not Fargate ("LiveKit does not support
  deployment to serverless and/or private clusters", https://docs.livekit.io/transport/self-hosting/kubernetes/).
- SIP needs public 5060 and RTP 10000-20000 (https://docs.livekit.io/transport/self-hosting/sip-server/).
- Indian trunks: Plivo and Vobiz have LiveKit guides; India calls must stay in India (region pinning,
  https://docs.livekit.io/telephony/start/providers/plivo/ , https://docs.livekit.io/telephony/start/providers/vobiz/).
  Exotel Mumbai trunk: SIP over TCP 5070, static IP allowlisting, G.711 only, default 20 calls per minute
  per trunk (https://docs.exotel.com/dynamic-sip-trunking/exotel-sip-trunking-tcp-india). Twilio cannot make
  domestic Indian calls (BRD).
- Transfer to a human: cold transfer via SIP REFER (`TransferSIPParticipant`) needs trunk support; warm
  transfer via `CreateSIPParticipant` + `MoveParticipant` needs an outbound trunk
  (https://docs.livekit.io/telephony/features/transfers/cold/ , .../warm/). Secure trunking (TLS + SRTP)
  on self-hosted SIP: Not verified.

## Latency

- Target: p50 about 1.5 s and p95 at most 2.5 s (p95 Proposed), from the end of the caller's speech to
  the start of the agent's audio, measured over at least 200 pilot calls (E11-S02-AC4, NFR-PERF-4,
  BRD F11). A short filler phrase plays when a reply is not ready after 700 ms (E11-S02-AC4). The
  simulated-call suite blocks a release at p95 of 2 s or more (E11-S10-AC1); it has no phone-network
  delay, but whether the stricter gate is intended is open (see `slotsense-product`).
- Measure per stage (speech recognition final, LLM first token, tool time, speech synthesis first byte)
  and caller-side end to end on real Indian PSTN calls; report p50 and p95. Vendor latency claims are
  leads, not measurements.
- STT, TTS or the LLM silent for 3 s: say you are connecting to staff and warm-transfer; nothing is booked
  (E11-S02-AC6). Caller silent for 8 s: prompt once, then after 8 s more say goodbye with the hospital's
  number (E11-S12-AC3). A filler is never a fabricated answer.

## Safety rules specific to voice (E11)

1. The deterministic emergency filter runs on every transcript chunk before any LLM call and triggers
   within 1 s of the phrase ending. The agent says "If this is a medical emergency, please hang up and dial
   108 or 112" and warm-transfers to the branch's casualty desk; it never dials 108 or 112 itself. No
   answer in 30 s: repeat the advice, try a second casualty number if configured, alert the branch
   (E11-S04). The voice emergency eval set (at least 30 phrases per language, with noise) passes 100% or
   the release is blocked.
2. Offer at most 3 slots at a time, read from SQL and grounding-checked before speech. Read back the
   person's full name, relationship, date of birth, doctor, date and time, and book only after "yes" or
   keypad 1 (E11-S02-AC2, AC3).
3. Identity: caller ID plus the chosen person's full name and date of birth; two wrong dates of birth
   disclose nothing and offer staff. Changing the contact number, adding or removing a family member or
   cancelling all bookings needs a 6-digit OTP (5 minutes, 3 attempts) to the registered number. No voice
   biometrics (E11-S03). Never speak or ask for Aadhaar numbers, full ABHA numbers or card numbers.
4. The first prompt, before anything else, in the tenant's first language: "This is <Hospital>'s AI
   assistant. Calls are recorded. Press 0 or say staff at any time to speak to a person" (E11-S01-AC2).
   No Indian rule found requires the AI disclosure (TCCCPR text searched); it is a product rule.
5. After two failed understandings, or on request (`0`, "staff", "insaan"), warm-transfer: a summary of
   at most 20 s, grounding-checked and labelled `AI summary` on screen; no answer in 30 s returns the
   caller to the AI with a callback offer (E11-S02-AC5, E11-S05).
6. Fixed spoken texts (greeting, disclosure, emergency advice) come from staff-approved translations; a
   language is enabled only after its voice eval passes (E11-S06).

## Telecom and privacy rules (detail in the `slotsense-india-healthcare-compliance` skill)

- Inbound calls are outside TRAI's A2P regime (inference in the research). Outbound AI reminder or
  callback calls are A2P calls: each hospital must pre-declare A2P use and its CLIs to its operator, recorded
  on DLT; undeclared calls are treated as spam (TCCCPR Third Amendment, 18 Sep 2026,
  https://www.trai.gov.in/sites/default/files/2026-09/Regulation_18092026.pdf). Each hospital is its own
  sender: no shared caller ID pool across tenants. Outbound calls stay off until the tenant uploads DLT
  declaration evidence (`outbound_cli_not_declared`); calls only 09:00-20:00 IST; 5 or more flagged calls
  for a caller ID in 10 days stop that caller ID automatically (E11-S07).
- Recordings and transcripts are personal data: DPDP Rule 3 notice (itemised: recording, transcript, AI
  summary) from 13 May 2027. Recordings in S3 Mumbai under the tenant prefix with SSE-KMS, default
  retention 90 days; playback needs `calls.recording.play` and a 5-minute URL; erasure reaches recordings,
  transcripts, summaries, embeddings and traces (E11-S08).
- Metering: AI minutes per call rounded up to the next minute, idempotency key = call ID, for the facility
  that owns the DID; reconciled monthly with the provider's CDRs (E11-S09).

## Tests

- Unit: guard order on transcript chunks; read-back builder; keypad confirmation state machine; minute
  rounding.
- Integration: the voice agent calls the same booking services against the test schema with two tenants;
  a DID with no active tenant is rejected at dispatch (E11-S01-AC4).
- Eval (E11-S10): at least 50 synthetic calls per enabled language (booking, reschedule, cancel, identity
  failure, emergency, transfer, noise, accents); emergency 100%, booking at least 90%, p95 under 2 s;
  booking cases scored on the resulting database state, not the wording; synthetic voices only, never
  real patient audio.
