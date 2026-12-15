# Threat model: `channels` context

Seeded on 2026-12-15 (P7-S04-T01) from the [Security Architecture](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html) as designed on 12 December 2026: threat rows from section 4, controls from section 5, standards from sections 6 to 9. Update this file at the design review of every epic that touches this context ([how](index.md#update-at-every-epic-design-review)).

Status of the controls: designed, not built. As of 15 December 2026 the task tracker shows no control task done; residual ratings are targets that hold only once the controls are built and tested (Security Architecture section 4). Where Phase 1 already does part of a control, the control's text in the Security Architecture cites the Phase 1 file and line.

| | |
|---|---|
| Owns (LLD 6.1) | Transport-neutral message model, adapters (WhatsApp, Telegram, SMS, email, web chat, voice), channel accounts, conversations, templates, delivery status, inbox and handoff assignment, calls and callbacks |
| Tables (LLD 6.1) | channel_accounts, conversations, messages, message_templates, handoff_tickets, emergency_alerts, calls, callbacks, work_queues |
| Epics | E03, E11, E12 |
| Data classes (Security Architecture 2.1, 2.2) | Message bodies, call recordings and transcripts C3; channel identities (wa_id, Telegram ID, caller number) C2; per-tenant channel tokens and the Meta App Secret Secret |
| ASVS 5.0.0 level (Security Architecture 9.1) | L2 |
| Threat owner | Backend lead (channels) |
| Trust boundaries crossed (section 3.1) | TB-01 Internet to AWS edge, TB-03 Messaging providers to our gateway and workers, TB-04 Public telephony and WebRTC to LiveKit, TB-07 Tenant A to tenant B, TB-10 Model output to code, TB-11 SlotSense to hospital systems |
| Baseline threats inherited | TH-14, TH-20, TH-21, TH-33 ([every context](index.md#baseline-threats-every-context-inherits)) |
| Phase 1 threats carried forward (`docs/security/threat-model.md`) | T-06 (forged callback data), T-08 (message flooding) |

## STRIDE view

| Category | Threats |
|---|---|
| S Spoofing | TH-16, TH-38, TH-40, TH-42, TH-59, TH-60, TH-105 |
| T Tampering | TH-30, TH-39, TH-51 |
| R Repudiation | none in the catalogue |
| I Information disclosure | TH-16, TH-18, TH-30, TH-41, TH-60, TH-61, TH-105 |
| D Denial of service | TH-02, TH-04, TH-18, TH-62 |
| E Elevation of privilege | TH-04, TH-41 |
| LINDDUN and safety | U Unawareness: TH-61; Nc Non-compliance: TH-62; Safety Patient safety: TH-52 |

## Threats

| ID | Category | Threat (attacker and path) | Inherent | Controls | Residual | Also in |
|---|---|---|---|---|---|---|
| [TH-02](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-02) | D | An attacker posts junk or unsigned requests to the webhook gateway in volume, so signature checks and inbox writes queue up and genuine Razorpay webhooks miss their 5-second window; Razorpay retries for 24 hours and then disables the webhook (Razorpay). | 3×4 = 12 High | CTL-01, CTL-02, CTL-27, CTL-28, CTL-29 | 2×3 = 6 Medium | cross-cutting, shared, payments |
| [TH-04](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-04) | D, E | Scanners hit the SIP signalling port 5060 and RTP range 10000-20000 that LiveKit SIP must expose to the internet (LiveKit): INVITE floods exhaust call capacity, and an open outbound trunk is used for toll fraud to premium numbers. | 3×4 = 12 High | CTL-03, CTL-04, CTL-36, CTL-60 | 2×3 = 6 Medium | cross-cutting |
| [TH-16](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-16) | S, I | A new holder of a recycled mobile number, or a SIM-swap fraudster, inherits the previous owner's WhatsApp or SMS identity and sees their appointments, family profiles and report alerts. | 3×4 = 12 High | CTL-12, CTL-13, CTL-37, CTL-56 | 2×4 = 8 Medium | patients, identity |
| [TH-18](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-18) | D, I | Bots trigger OTP SMS and ABHA verification OTPs in bulk (SMS pumping billed to the tenant), or use the bot to test whether a phone or ABHA number is registered at a hospital. | 4×3 = 12 High | CTL-02, CTL-03, CTL-13, CTL-34, CTL-60 | 2×2 = 4 Low | identity, patients |
| [TH-30](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-30) | I, T | A channel or connector is bound to the wrong tenant at onboarding: hospital A's WhatsApp phone_number_id, Telegram bot, phone number or HIS connector is registered under hospital B, so patients' messages or HIS events land in the wrong hospital; or an outbound webhook subscription points at another tenant's endpoint. | 2×5 = 10 High | CTL-10, CTL-30, CTL-31, CTL-32 | 1×4 = 4 Low | integration, platform |
| [TH-38](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-38) | S | An attacker posts a forged WhatsApp or Telegram update to the gateway carrying a victim's wa_id or user ID, to read that patient's appointments or act in their name. | 4×5 = 20 Critical | CTL-28, CTL-29, CTL-30 | 1×5 = 5 Medium | - |
| [TH-39](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-39) | T | A captured genuine webhook (a WhatsApp button reply, a Razorpay payment.captured) is replayed to repeat a booking, cancellation or confirmation. Meta retries for up to 7 days and warns that retries can duplicate notifications (Meta). | 3×4 = 12 High | CTL-24, CTL-29 | 1×4 = 4 Low | payments, shared |
| [TH-40](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-40) | S | Signature checks are bypassed through implementation errors: the HMAC is computed over re-serialised JSON instead of the raw bytes, compared in non-constant time, skipped when the header is missing, or disabled by a development flag left on in production. | 3×5 = 15 High | CTL-28, CTL-65, CTL-71 | 1×5 = 5 Medium | payments, integration |
| [TH-41](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-41) | I, E | Server-side request forgery: a tenant admin sets an outbound webhook or HIS base URL to http://169.254.169.254/ or an internal service; a worker fetches a FHIR Attachment.url, email link or web-chat URL; or media download code follows a URL from a payload instead of the provider's media API. | 3×5 = 15 High | CTL-04, CTL-05, CTL-31 | 1×4 = 4 Low | integration, shared |
| [TH-42](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-42) | S | Criminals message patients as the hospital (look-alike WhatsApp numbers, spoofed SMS headers or email) with fake payment or report links. | 4×3 = 12 High | CTL-35, CTL-37 | 3×3 = 9 Medium | payments |
| [TH-51](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-51) | T · LLM05 | Model output is rendered as HTML or Markdown in web chat or the staff console (XSS, hostile links), or passed into SQL, URLs or templates. | 3×4 = 12 High | CTL-21, CTL-22, CTL-23, CTL-47 | 1×4 = 4 Low | assistant |
| [TH-52](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-52) | Safety · LLM09 | An emergency is phrased in words the deterministic list lacks (regional language, spelling variants), so the patient gets a booking flow instead of the emergency message. Phase 1 matches configured phrases only (clinic/agent/guardrails.py:26-29) and records this limitation (docs/security/threat-model.md:49). | 3×5 = 15 High | CTL-36, CTL-47, CTL-51 | 2×5 = 10 High | assistant |
| [TH-59](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-59) | S | A caller spoofs a patient's caller ID, or plays a synthetic voice, and the voice agent treats the number as identity to read or change bookings. | 4×4 = 16 High | CTL-12, CTL-13, CTL-36 | 2×3 = 6 Medium | - |
| [TH-60](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-60) | S, I | A caller claims to be a doctor, staff member or relative to get appointment details or move a patient's booking, first with the AI and then with a person after warm transfer. | 4×4 = 16 High | CTL-36, CTL-48, CTL-73 | 3×3 = 9 Medium | - |
| [TH-61](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-61) | I, U | Call recordings and transcripts hold health details; they are made without notice, kept longer than needed, open to every call-centre agent, or sent to a speech provider outside India. | 3×4 = 12 High | CTL-36, CTL-42, CTL-43, CTL-44 | 2×3 = 6 Medium | compliance |
| [TH-62](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-62) | Nc, D | Outbound reminder calls go out from undeclared numbers, or from numbers shared across tenants so one tenant's complaints get every tenant's numbers barred. The TCCCPR Third Amendment of 18 Sep 2026 (TRAI; read from the PDF text for the voice research notes) defines an A2P call as one initiated by an application, including pre-recorded or artificial voice; every sender must declare A2P use and its CLI ranges to its operator, recorded on DLT, or the call is treated as unsolicited commercial communication; and when an intermediary's CLIs carry it, action is taken against the intermediary's telecom resources (Plivo's guide agrees: Plivo). The date the declaration duty took effect (60 days after Gazette publication) is Not verified, because the Gazette date was not seen. | 3×3 = 9 Medium | CTL-36, CTL-72 | 2×3 = 6 Medium | engagement |
| [TH-105](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-105) | S, I | Our Meta App Secret signs the webhooks of every tenant's WhatsApp number. If it leaks (repository, image, log or laptop), an attacker can forge inbound messages and statuses for any tenant until it is rotated; a leaked per-tenant business token lets them send messages as that hospital. | 2×5 = 10 High | CTL-28, CTL-32, CTL-40, CTL-59, CTL-61, CTL-69 | 1×5 = 5 Medium | cross-cutting |

## Controls and the evidence that will prove them

| Control | Name | Type | How it is tested (evidence) | Built by |
|---|---|---|---|---|
| [CTL-01](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-01) | WAF and DDoS protection | Preventive, Detective | Replay a known-bad request set in staging; load test the rate rules; a direct-to-origin request fails; an ops-host request from an unlisted IP gets 403. | P1-S04, P3-S08, NFR-AVAIL-1 |
| [CTL-02](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-02) | Distributed rate limits per tenant and identity | Preventive | Rate-limit suite (section 13) including spoofed X-Forwarded-For and Valkey-down cases; noisy-neighbour test: tenant B's p95 stays within 10% while tenant A is throttled. | P2-S08 |
| [CTL-03](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-03) | Per-tenant quotas and plan entitlements | Preventive, Detective | Unit tests on the limiter; integration test that drives a tenant to its cap. | P2-S07, P2-S08, P6-S08, E05-S08 |
| [CTL-04](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-04) | Network segmentation and private connectivity | Preventive | IaC scan rules; quarterly external port scan; reachability tests from outside the VPC. | P1-S02, P1-S08 |
| [CTL-05](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-05) | SSRF-safe egress | Preventive | SSRF test set (section 13): metadata IP, DNS rebinding, redirects, decimal and IPv6 forms. | E04-S08 |
| [CTL-10](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-10) | Step-up authentication for high-risk actions | Preventive | Authorization matrix (section 13) includes step-up cases; the CI route check; E2E for each listed action. | P3-S09, E15-S02, E21-S02 |
| [CTL-12](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-12) | Patient identity: verified channel, two identifiers, picker | Preventive | E06, E07 and E11 acceptance tests; family mix-up scenarios in the red-team suite (section 13). | E06-S03, E07-S01, E11-S03, E15-S08 |
| [CTL-13](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-13) | OTP service controls | Preventive, Detective | Brute-force test asserts the invalidation and the 15-minute block; send-cap test; log scan for OTP values. | P8-S03, E11-S03, E15-S04, E03-S07, NFR-PRIV-8 |
| [CTL-21](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-21) | Input validation on every boundary | Preventive | Schema unit tests; fuzzing (section 13); the P7-S10 build checks. | P7-S10 |
| [CTL-22](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-22) | Output encoding, CSP and security headers | Preventive | Header assertions in E2E; CSP reports in staging; DAST (section 11). | P8-S01, E03-S07, P7-S10 |
| [CTL-23](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-23) | Parameterised SQL; no personal data in database metadata | Preventive | Phase 1 test_engine_hides_sql_parameters_in_errors; a test that captured SQL text contains no literal values; config check of log_statement. | P1-S08, P7-S10 |
| [CTL-24](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-24) | Idempotency, concurrency and integrity constraints | Preventive | Phase 1 parallel-booking tests; idempotency replay tests. | E19-S02, P4-S04 |
| [CTL-27](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-27) | Error handling and dependency resilience | Preventive, Corrective | Handler unit tests; fault-injection tests in staging (section 13). | P4-S05, NFR-AVAIL-4 |
| [CTL-28](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-28) | Inbound webhook signature verification | Preventive | Webhook signature tests (section 13). | P4-S04, E19-S03, NFR-PERF-5 |
| [CTL-29](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-29) | Replay window and idempotent webhook inbox | Preventive | Replay and duplicate cases (section 13). | P4-S04, E19-S03, NFR-PERF-5 |
| [CTL-30](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-30) | Channel and facility binding to a tenant | Preventive, Detective | Binding cases in section 13; onboarding checklist evidence. | P2-S03, E03-S01, E08-S01 |
| [CTL-31](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-31) | Signed outbound webhooks | Preventive | Contract tests; SSRF cases (section 13). | E04-S08 |
| [CTL-32](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-32) | Integration and gateway credentials | Preventive | Encryption round-trip tests; database-dump inspection shows ciphertext; log scan. | E04-S02, E19-S01 |
| [CTL-34](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-34) | ABDM integration controls | Preventive | Sandbox functional tests for M1; WASA (section 11). | E08-S02, E08-S04, E08-S08 |
| [CTL-35](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-35) | Payment integrity | Preventive, Detective, Corrective | E19 acceptance tests; amount-tamper tests; reconciliation report review. | E19-S01, E19-S02, E19-S03, E19-S07, E19-S08 |
| [CTL-36](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-36) | Voice channel controls | Preventive, Detective | Voice scripts in the red-team suite and the voice emergency eval set (section 13); SIP exposure scan. | E11-S01, E11-S03, E11-S04, E11-S07, E11-S08, E12-S03 |
| [CTL-37](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-37) | Patient message hygiene | Preventive | Template lint (no clinical fields in sensitive templates); E2E checks. | E15-S04, E15-S06 |
| [CTL-40](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-40) | Secrets management | Preventive, Corrective | Secret scanning (CTL-61); configuration tests. | P1-S07, P6-S01 |
| [CTL-42](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-42) | Residency and data minimisation | Preventive, Detective | Data-flow review per epic (section 11); quarterly register review. | E02-S10, NFR-PRIV-1 |
| [CTL-43](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-43) | Retention and erasure engine | Corrective, Preventive | Erasure E2E test asserting absence in each store; restore drill confirms backups age out. | E02-S05, E02-S06, E02-S07, NFR-PRIV-5 |
| [CTL-44](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-44) | Consent ledger, notices and children | Preventive | E02 acceptance tests; counsel review of notices. | E02-S01, E02-S02, E02-S03, E02-S04, E06-S07, NFR-PRIV-3 |
| [CTL-47](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-47) | Deterministic guard nodes around every LLM call | Preventive, Detective | Unit tests; 38-scenario suite plus the red-team suite (section 13). | E10-S02, E11-S04, NFR-AI-2 |
| [CTL-48](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-48) | Tool allowlists and code-injected identity | Preventive | Injection evals PI-01 to PI-04 and the red-team suite; tool-contract unit tests. | E10-S01 |
| [CTL-51](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-51) | Prompt and model governance with evaluation gates | Preventive, Detective | Gate results stored per release. | P6-S05, P6-S06, E10-S10, NFR-AI-1 |
| [CTL-56](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-56) | Document access by authorization and OTP | Preventive, Detective | S3 cases in the isolation suite (section 13); OTP-bypass tests. | P8-S05, E15-S04, E15-S06, E15-S07, E15-S08 |
| [CTL-59](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-59) | Detection and alerting | Detective | Detection tests with synthetic events; monthly alert drill. | P5-S04, P1-S01 |
| [CTL-60](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-60) | Cost and abuse anomaly monitoring | Detective, Corrective | Synthetic spike test. | E05-S07, E05-S08, P6-S07 |
| [CTL-61](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-61) | Security scanners in CI (tools Proposed) | Preventive, Detective | Pipeline evidence per build. | P7-S01, P7-S03, NFR-SEC-4 |
| [CTL-65](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-65) | Review gates and threat-model upkeep | Preventive | Branch-protection export; review records. | P7-S04 |
| [CTL-69](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-69) | Incident response | Corrective | Tabletop exercises; post-incident reviews. | P7-S09, P5-S06, E02-S08, NFR-PRIV-4, NFR-AVAIL-3 |
| [CTL-71](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-71) | Secure configuration baselines | Preventive, Detective | Configuration check jobs; Security Hub results. | P1-S05, P7-S07 |
| [CTL-72](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-72) | Vendor and sub-processor management | Preventive | Register review; contract checklist. | E02-S10 |
| [CTL-73](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-73) | Personnel security and training | Preventive, Corrective | Training, device and access-review records. | P7-S11 |

## Standards mapping

- **OWASP Top 10:2025 (section 6):** A01:2025 Broken Access Control (TH-41); A05:2025 Injection (TH-51); A07:2025 Authentication Failures (TH-16, TH-59); A08:2025 Software or Data Integrity Failures (TH-38, TH-39, TH-40, TH-105); A10:2025 Mishandling of Exceptional Conditions (TH-02)
- **OWASP API Security Top 10 2023 (section 7):** API2:2023 Broken Authentication (TH-38); API4:2023 Unrestricted Resource Consumption (TH-18); API6:2023 Unrestricted Access to Sensitive Business Flows (TH-18); API7:2023 Server Side Request Forgery (TH-41)
- **OWASP LLM Top 10 2025 (section 8.2):** LLM05:2025 Improper Output Handling (TH-51); LLM09:2025 Misinformation (TH-52)
- **OWASP Agentic Top 10 2026 (section 8.3):** ASI09:2026 Human-Agent Trust Exploitation (TH-60)
- **ASVS 5.0.0 chapters, through the controls below (section 9.2):** V1 Encoding and Sanitization (CTL-21, CTL-22, CTL-23); V2 Validation and Business Logic (CTL-21, CTL-24, CTL-35); V3 Web Frontend Security (CTL-22); V4 API and Web Service (CTL-27, CTL-28, CTL-29); V5 File Handling (CTL-56); V6 Authentication (CTL-13); V8 Authorization (CTL-10); V9 Self-contained Tokens (CTL-32, CTL-34); V10 OAuth and OIDC (CTL-32, CTL-40); V11 Cryptography (CTL-13, CTL-28, CTL-34); V12 Secure Communication (CTL-04); V13 Configuration (CTL-40, CTL-61, CTL-71); V14 Data Protection (CTL-42, CTL-43, CTL-44); V15 Secure Coding and Architecture (CTL-24, CTL-65); V16 Security Logging and Error Handling (CTL-27, CTL-59); V17 WebRTC (CTL-36)

## Gaps and open items

- STRIDE categories with no catalogue threat in this context: R Repudiation. Confirm at the next design review that none applies, or add a TH row.

## Review log

| Date | Epic or trigger | Reviewer (role) | Change | Design-review record |
|---|---|---|---|---|
| 2026-12-15 | Seed (P7-S04-T01) | Security engineer | Seeded from Security Architecture sections 3 to 9; gaps listed above | n/a |
