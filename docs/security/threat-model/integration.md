# Threat model: `integration` context

Seeded on 2026-12-15 (P7-S04-T01) from the [Security Architecture](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html) as designed on 12 December 2026: threat rows from section 4, controls from section 5, standards from sections 6 to 9. Update this file at the design review of every epic that touches this context ([how](index.md#update-at-every-epic-design-review)).

Status of the controls: designed, not built. As of 15 December 2026 the task tracker shows no control task done; residual ratings are targets that hold only once the controls are built and tested (Security Architecture section 4). Where Phase 1 already does part of a control, the control's text in the Security Architecture cites the Phase 1 file and line.

| | |
|---|---|
| Owns (LLD 6.1) | Connector framework, per-tenant connector config and mappings, FHIR R4 (NRCeS), HL7 v2 through Open Integration Engine, batch import, signed outbound webhooks, dead letters and replay |
| Tables (LLD 6.1) | connectors, connector_mappings, sync_runs, outbound_webhook_subscriptions, outbound_webhook_deliveries |
| Epics | E04 |
| Data classes (Security Architecture 2.1, 2.2) | HIS credentials Secret; connector configuration C1; patient and clinical data in transit C2 and C3 |
| ASVS 5.0.0 level (Security Architecture 9.1) | L2 |
| Threat owner | Backend lead (integration) |
| Trust boundaries crossed (section 3.1) | TB-03 Messaging providers to our gateway and workers, TB-07 Tenant A to tenant B, TB-11 SlotSense to hospital systems, TB-12 SlotSense to national and financial networks, TB-14 Delivery pipeline |
| Baseline threats inherited | TH-14, TH-20, TH-21, TH-33 ([every context](index.md#baseline-threats-every-context-inherits)) |
| Phase 1 threats carried forward (`docs/security/threat-model.md`) | none |

## STRIDE view

| Category | Threats |
|---|---|
| S Spoofing | TH-40, TH-66, TH-100 |
| T Tampering | TH-30, TH-37, TH-64, TH-100 |
| R Repudiation | none in the catalogue |
| I Information disclosure | TH-30, TH-41, TH-63, TH-65, TH-66 |
| D Denial of service | none in the catalogue |
| E Elevation of privilege | TH-41, TH-63, TH-86 |
| LINDDUN and safety | DD Data disclosure: TH-65 |

## Threats

| ID | Category | Threat (attacker and path) | Inherent | Controls | Residual | Also in |
|---|---|---|---|---|---|---|
| [TH-30](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-30) | I, T | A channel or connector is bound to the wrong tenant at onboarding: hospital A's WhatsApp phone_number_id, Telegram bot, phone number or HIS connector is registered under hospital B, so patients' messages or HIS events land in the wrong hospital; or an outbound webhook subscription points at another tenant's endpoint. | 2×5 = 10 High | CTL-10, CTL-30, CTL-31, CTL-32 | 1×4 = 4 Low | channels, platform |
| [TH-37](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-37) | T | Unsafe consumption: responses from the HIS, ABDM, payment gateways or Meta are trusted without validation, so a compromised or faulty HIS injects malformed slots, tariffs or markup, or an oversized or redirected response stalls a worker. | 3×4 = 12 High | CTL-06, CTL-21, CTL-27, CTL-33 | 2×3 = 6 Medium | payments, patients, estimates |
| [TH-40](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-40) | S | Signature checks are bypassed through implementation errors: the HMAC is computed over re-serialised JSON instead of the raw bytes, compared in non-constant time, skipped when the header is missing, or disabled by a development flag left on in production. | 3×5 = 15 High | CTL-28, CTL-65, CTL-71 | 1×5 = 5 Medium | channels, payments |
| [TH-41](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-41) | I, E | Server-side request forgery: a tenant admin sets an outbound webhook or HIS base URL to http://169.254.169.254/ or an internal service; a worker fetches a FHIR Attachment.url, email link or web-chat URL; or media download code follows a URL from a payload instead of the provider's media API. | 3×5 = 15 High | CTL-04, CTL-05, CTL-31 | 1×4 = 4 Low | channels, shared |
| [TH-63](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-63) | I, E | Connector credentials (HIS database passwords, API keys, VPN keys) leak from configuration, logs or a laptop, and an attacker uses them to reach the hospital's HIS: lateral movement into the hospital network. | 3×5 = 15 High | CTL-04, CTL-32, CTL-40, CTL-66 | 1×5 = 5 Medium | - |
| [TH-64](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-64) | T | HL7 v2 injection: a name or note containing delimiter characters (\|, ^, ~, \\, &, carriage return) flows from chat into an ADT or SIU message and creates phantom fields or patients in the HIS. | 3×4 = 12 High | CTL-21, CTL-33 | 1×4 = 4 Low | - |
| [TH-65](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-65) | DD, I | FHIR over-fetch: a connector pulls whole Patient, Encounter or DiagnosticReport bundles when the feature needs only demographics and slots, and stores the excess. | 3×3 = 9 Medium | CTL-33, CTL-42 | 1×3 = 3 Low | - |
| [TH-66](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-66) | S, I | ABDM misuse: the gateway client secret or a session token leaks and is used to call ABDM as SlotSense for any linked facility; a callback's X-HIP-ID is not checked against our facility table and data attaches to the wrong tenant; or Fidelius keys or nonces are reused across transfers. | 2×5 = 10 High | CTL-30, CTL-34, CTL-40 | 1×5 = 5 Medium | patients |
| [TH-86](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-86) | E | A known-vulnerable dependency or base image reaches production. Example: the Open Integration Engine images on Docker Hub stop at 4.5.2 and miss the engine CVEs fixed in 4.7.0 (OIE release notes). | 4×4 = 16 High | CTL-33, CTL-61, CTL-62, CTL-70 | 2×3 = 6 Medium | cross-cutting |
| [TH-100](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-100) | S, T | An attacker who learns our ABDM bridge (callback) URL posts a forged profile-share or consent callback, so a fake person or a fake Scan & Share token appears at a facility's counter, or real data attaches to the wrong facility. How ABDM authenticates callbacks to the bridge is Not verified (the official V3 docs were unreachable). | 3×4 = 12 High | CTL-28, CTL-29, CTL-30, CTL-34 | 2×4 = 8 Medium | patients |

## Controls and the evidence that will prove them

| Control | Name | Type | How it is tested (evidence) | Built by |
|---|---|---|---|---|
| [CTL-04](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-04) | Network segmentation and private connectivity | Preventive | IaC scan rules; quarterly external port scan; reachability tests from outside the VPC. | P1-S02, P1-S08 |
| [CTL-05](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-05) | SSRF-safe egress | Preventive | SSRF test set (section 13): metadata IP, DNS rebinding, redirects, decimal and IPv6 forms. | E04-S08 |
| [CTL-06](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-06) | TLS everywhere | Preventive | TLS scan of public endpoints; Phase 1 tests/unit/test_db_tls.py; config check of Supabase SSL enforcement. | P1-S02, P1-S08 |
| [CTL-10](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-10) | Step-up authentication for high-risk actions | Preventive | Authorization matrix (section 13) includes step-up cases; the CI route check; E2E for each listed action. | P3-S09, E15-S02, E21-S02 |
| [CTL-21](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-21) | Input validation on every boundary | Preventive | Schema unit tests; fuzzing (section 13); the P7-S10 build checks. | P7-S10 |
| [CTL-27](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-27) | Error handling and dependency resilience | Preventive, Corrective | Handler unit tests; fault-injection tests in staging (section 13). | P4-S05, NFR-AVAIL-4 |
| [CTL-28](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-28) | Inbound webhook signature verification | Preventive | Webhook signature tests (section 13). | P4-S04, E19-S03, NFR-PERF-5 |
| [CTL-29](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-29) | Replay window and idempotent webhook inbox | Preventive | Replay and duplicate cases (section 13). | P4-S04, E19-S03, NFR-PERF-5 |
| [CTL-30](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-30) | Channel and facility binding to a tenant | Preventive, Detective | Binding cases in section 13; onboarding checklist evidence. | P2-S03, E03-S01, E08-S01 |
| [CTL-31](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-31) | Signed outbound webhooks | Preventive | Contract tests; SSRF cases (section 13). | E04-S08 |
| [CTL-32](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-32) | Integration and gateway credentials | Preventive | Encryption round-trip tests; database-dump inspection shows ciphertext; log scan. | E04-S02, E19-S01 |
| [CTL-33](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-33) | HL7 v2, FHIR and Open Integration Engine hardening | Preventive | HL7 injection vectors; FHIR contract tests; image scan. | E04-S06, E04-S03 |
| [CTL-34](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-34) | ABDM integration controls | Preventive | Sandbox functional tests for M1; WASA (section 11). | E08-S02, E08-S04, E08-S08 |
| [CTL-40](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-40) | Secrets management | Preventive, Corrective | Secret scanning (CTL-61); configuration tests. | P1-S07, P6-S01 |
| [CTL-42](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-42) | Residency and data minimisation | Preventive, Detective | Data-flow review per epic (section 11); quarterly register review. | E02-S10, NFR-PRIV-1 |
| [CTL-61](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-61) | Security scanners in CI (tools Proposed) | Preventive, Detective | Pipeline evidence per build. | P7-S01, P7-S03, NFR-SEC-4 |
| [CTL-62](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-62) | SBOM, signed images and deploy by digest | Preventive, Detective | Staging test: an unsigned image is refused. | P7-S02, NFR-SEC-4 |
| [CTL-65](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-65) | Review gates and threat-model upkeep | Preventive | Branch-protection export; review records. | P7-S04 |
| [CTL-66](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-66) | Least-privilege IAM and account separation | Preventive, Detective | IaC policy tests; Access Analyzer has no open findings. | P1-S01 |
| [CTL-70](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-70) | Vulnerability management and external testing | Detective, Corrective | Findings tracked to closure against the deadlines. | P7-S05, P7-S06, P7-S08, E08-S08, NFR-SEC-5, NFR-SEC-4 |
| [CTL-71](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-71) | Secure configuration baselines | Preventive, Detective | Configuration check jobs; Security Hub results. | P1-S05, P7-S07 |

## Standards mapping

- **OWASP Top 10:2025 (section 6):** A01:2025 Broken Access Control (TH-41); A03:2025 Software Supply Chain Failures (TH-86); A05:2025 Injection (TH-64); A08:2025 Software or Data Integrity Failures (TH-40, TH-100); A10:2025 Mishandling of Exceptional Conditions (TH-37)
- **OWASP API Security Top 10 2023 (section 7):** API2:2023 Broken Authentication (TH-66); API7:2023 Server Side Request Forgery (TH-41); API10:2023 Unsafe Consumption of APIs (TH-37, TH-65)
- **OWASP LLM Top 10 2025 (section 8.2):** none mapped in the Security Architecture
- **OWASP Agentic Top 10 2026 (section 8.3):** none mapped in the Security Architecture
- **ASVS 5.0.0 chapters, through the controls below (section 9.2):** V1 Encoding and Sanitization (CTL-21, CTL-33); V2 Validation and Business Logic (CTL-21); V4 API and Web Service (CTL-27, CTL-28, CTL-29); V8 Authorization (CTL-10); V9 Self-contained Tokens (CTL-32, CTL-34); V10 OAuth and OIDC (CTL-32, CTL-40); V11 Cryptography (CTL-28, CTL-34); V12 Secure Communication (CTL-04, CTL-06); V13 Configuration (CTL-40, CTL-61, CTL-71); V14 Data Protection (CTL-42); V15 Secure Coding and Architecture (CTL-65); V16 Security Logging and Error Handling (CTL-27); V17 WebRTC (CTL-06)

## Gaps and open items

- STRIDE categories with no catalogue threat in this context: R Repudiation, D Denial of service. Confirm at the next design review that none applies, or add a TH row.

## Review log

| Date | Epic or trigger | Reviewer (role) | Change | Design-review record |
|---|---|---|---|---|
| 2026-12-15 | Seed (P7-S04-T01) | Security engineer | Seeded from Security Architecture sections 3 to 9; gaps listed above | n/a |
