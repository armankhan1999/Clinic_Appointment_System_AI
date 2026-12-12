# Voice and telephony with LiveKit (ADR-217)

Facts from `data-ai-infra.md` section 3 and `cloud-aws-vertex.md` Q3 (verified 12 December 2026).
The voice agent itself (STT, LLM turns, TTS, guards) belongs to `slotsense-ai-engineering`; this file
covers the transport and telephony integration.

## Hosting

- LiveKit server v1.14.0, SIP v1.28.0, Egress v1.15.0 were the latest releases seen
  (https://github.com/livekit/livekit/releases, https://github.com/livekit/sip/tags,
  https://github.com/livekit/egress/tags).
- "host networking should be used" in Docker; compute-optimised instances with 10 Gbps or faster
  networking recommended (https://docs.livekit.io/transport/self-hosting/deployment/). LiveKit "does not
  support deployment to serverless and/or private clusters" (https://docs.livekit.io/transport/self-hosting/kubernetes/).
- ECS on Fargate requires `awsvpc` mode (no host networking)
  (https://docs.aws.amazon.com/AmazonECS/latest/developerguide/task_definition_parameters.html), so
  LiveKit server, SIP and Egress run on **EC2** in `ap-south-1` (ECS on EC2 with host networking or an
  Auto Scaling group).
- Distributed mode needs Redis as shared store and message bus; a room lives on one node
  (https://docs.livekit.io/transport/self-hosting/distributed/).

## Ports (https://docs.livekit.io/transport/self-hosting/ports-firewall/)

| Port | Purpose |
|---|---|
| 7880 | API and WebSocket, behind a TLS-terminating load balancer |
| 7881/TCP | ICE over TCP fallback |
| 7882/UDP | optional ICE UDP mux (replaces the range below) |
| 50000-60000/UDP | ICE host candidates |
| 3478/UDP | embedded TURN/STUN |
| 5349 (443 without a load balancer) | TURN/TLS |
| 5060 and 10000-20000 (SIP service) | SIP signalling and RTP media, reachable from the Internet (https://docs.livekit.io/transport/self-hosting/sip-server/) |

Security groups open these only as needed; SIP ingress restricted to the carrier's IP ranges where the
carrier publishes them.

## SIP features

- Inbound and outbound trunks, dispatch rules, DTMF, SRTP, transport over UDP, TCP or TLS
  (https://docs.livekit.io/telephony/). Secure trunking (TLS + SRTP) is off by default; Not verified on
  self-hosted SIP.
- **Cold transfer:** `TransferSIPParticipant` makes LiveKit send a SIP REFER; the trunk must allow it; the
  call must be answered; `ringing_timeout` defaults to 30 s
  (https://docs.livekit.io/telephony/features/transfers/cold/).
- **Warm transfer:** `CreateSIPParticipant` to dial the human, then `MoveParticipant`; needs an outbound
  trunk, not REFER (https://docs.livekit.io/telephony/features/transfers/warm/). The prebuilt
  `WarmTransferTask` is beta for Python.
- Phone Numbers (buying numbers from LiveKit) is LiveKit Cloud only.

## Indian carriers (decision Proposed pending a test call)

| Carrier | Facts |
|---|---|
| Plivo | Official LiveKit quickstart; India numbers need region pinning ("a regulatory requirement") and KYC; written for LiveKit Cloud (https://docs.livekit.io/telephony/start/providers/plivo/) |
| Vobiz | Official LiveKit quickstart; "Calls to and from Indian phone numbers must stay in India" (https://docs.livekit.io/telephony/start/providers/vobiz/) |
| Exotel | No LiveKit guide; Mumbai SIP trunk: SIP over TCP port 5070, RTP UDP 10000-40000, G.711 only, static public IP allowlisted, no SIP REGISTER, default 20 calls per minute per trunk (https://docs.exotel.com/dynamic-sip-trunking/exotel-sip-trunking-tcp-india) |
| Tata Tele Business Services | No official LiveKit or integration doc found; Not verified |

Self-hosting in `ap-south-1` keeps signalling and media in India. Before committing to a carrier, run a
test call that proves: REFER or warm transfer, codecs, TLS/SRTP, static-IP allowlisting of our Elastic
IPs, calls-per-minute limits, and latency to the voice agent.

## Agents runtime

- `livekit-agents` 1.9.2 supports Python 3.10-3.15 (https://pypi.org/project/livekit-agents/). A Gemini
  Live plugin exists, but Gemini Live has no India processing guarantee: the default pipeline is Indian
  STT/TTS plus `gemini-3.5-flash-lite` text turns (brief section 11).
- Voice turns call the same booking tools through the `api` process's private internal API
  (`/internal/v1`, LLD 7.7: a short-lived service token plus a signed per-call context token), with the
  tenant resolved from the dialled number in `channel_routes` and the same Confirm gate; the media tier
  holds no database credentials. Latency target `NFR-PERF-4`: p50 about 1.5 s, p95 at most 2.5 s.
- TRAI rules on AI voice calls and 1600-series numbers apply (brief section 7): check with the compliance
  analyst before outbound calling.
