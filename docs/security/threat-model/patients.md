# Threat model: `patients` context

Seeded on 2026-12-15 (P7-S04-T01) from the [Security Architecture](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html) as designed on 12 December 2026: threat rows from section 4, controls from section 5, standards from sections 6 to 9. Update this file at the design review of every epic that touches this context ([how](index.md#update-at-every-epic-design-review)).

Status of the controls: designed, not built. As of 15 December 2026 the task tracker shows no control task done; residual ratings are targets that hold only once the controls are built and tested (Security Architecture section 4). Where Phase 1 already does part of a control, the control's text in the Security Architecture cites the Phase 1 file and line.

| | |
|---|---|
| Owns (LLD 6.1) | Account holders (contact phone), persons, family links, identifiers (UHID, ABHA), duplicate matching and merge, ABHA verification and Scan & Share intake |
| Tables (LLD 6.1) | account_holders, patients, family_links, person_identifiers, merge_candidates |
| Epics | E06, E07, E08 |
| Data classes (Security Architecture 2.1, 2.2) | Patient identity and contact C2; health identifiers (ABHA, UHID) C2 field-encrypted with a per-tenant blind index; Aadhaar Prohibited (never stored) |
| ASVS 5.0.0 level (Security Architecture 9.1) | L2 |
| Threat owner | Backend lead (patients) |
| Trust boundaries crossed (section 3.1) | TB-06 Anonymous to authenticated principal at our API, TB-11 SlotSense to hospital systems, TB-12 SlotSense to national and financial networks |
| Baseline threats inherited | TH-14, TH-20, TH-21, TH-33 ([every context](index.md#baseline-threats-every-context-inherits)) |
| Phase 1 threats carried forward (`docs/security/threat-model.md`) | T-07 (someone registers another person's phone), T-21 (phone numbers in URLs) |

## STRIDE view

| Category | Threats |
|---|---|
| S Spoofing | TH-15, TH-16, TH-66, TH-100 |
| T Tampering | TH-19, TH-37, TH-100 |
| R Repudiation | none in the catalogue |
| I Information disclosure | TH-16, TH-18, TH-19, TH-31, TH-66, TH-91 |
| D Denial of service | TH-18 |
| E Elevation of privilege | TH-31 |
| LINDDUN and safety | DD Data disclosure: TH-96 |

## Threats

| ID | Category | Threat (attacker and path) | Inherent | Controls | Residual | Also in |
|---|---|---|---|---|---|---|
| [TH-15](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-15) | S | On a shared family phone one member books, cancels or reads another member's appointments by picking the wrong person or typing a name. This mix-up, not an outside impostor, is the commonest identity failure for family booking. | 4×3 = 12 High | CTL-12, CTL-15, CTL-49 | 2×3 = 6 Medium | scheduling |
| [TH-16](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-16) | S, I | A new holder of a recycled mobile number, or a SIM-swap fraudster, inherits the previous owner's WhatsApp or SMS identity and sees their appointments, family profiles and report alerts. | 3×4 = 12 High | CTL-12, CTL-13, CTL-37, CTL-56 | 2×4 = 8 Medium | identity, channels |
| [TH-18](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-18) | D, I | Bots trigger OTP SMS and ABHA verification OTPs in bulk (SMS pumping billed to the tenant), or use the bot to test whether a phone or ABHA number is registered at a hospital. | 4×3 = 12 High | CTL-02, CTL-03, CTL-13, CTL-34, CTL-60 | 2×2 = 4 Low | identity, channels |
| [TH-19](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-19) | T, I | The duplicate-record matcher merges two different people (same name, shared phone), so one person's history, reports and reminders reach the other. | 3×5 = 15 High | CTL-12, CTL-49, CTL-57 | 2×4 = 8 Medium | - |
| [TH-31](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-31) | E, I | Object-level authorization within a tenant: a patient changes a document or appointment ID in a patient-app request and reads a stranger's record, or a family member's record without that person's approval. | 4×4 = 16 High | CTL-15, CTL-17, CTL-56 | 1×4 = 4 Low | scheduling, care |
| [TH-37](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-37) | T | Unsafe consumption: responses from the HIS, ABDM, payment gateways or Meta are trusted without validation, so a compromised or faulty HIS injects malformed slots, tariffs or markup, or an oversized or redirected response stalls a worker. | 3×4 = 12 High | CTL-06, CTL-21, CTL-27, CTL-33 | 2×3 = 6 Medium | integration, payments, estimates |
| [TH-66](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-66) | S, I | ABDM misuse: the gateway client secret or a session token leaks and is used to call ABDM as SlotSense for any linked facility; a callback's X-HIP-ID is not checked against our facility table and data attaches to the wrong tenant; or Fidelius keys or nonces are reused across transfers. | 2×5 = 10 High | CTL-30, CTL-34, CTL-40 | 1×5 = 5 Medium | integration |
| [TH-91](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-91) | I | A hospital staff member snoops on a VIP patient's record or mass-exports patient lists for a competitor. | 4×4 = 16 High | CTL-10, CTL-15, CTL-57, CTL-59 | 3×3 = 9 Medium | analytics, compliance |
| [TH-96](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-96) | DD (Data disclosure) | Excess collection: the bot or forms collect Aadhaar numbers, symptoms or diagnoses as free text, or full addresses, when booking needs none of them. Aadhaar Act s.8A(4) bars offline verifiers from storing Aadhaar numbers (UIDAI). | 4×4 = 16 High | CTL-42, CTL-45, CTL-46 | 2×3 = 6 Medium | assistant, compliance |
| [TH-100](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-100) | S, T | An attacker who learns our ABDM bridge (callback) URL posts a forged profile-share or consent callback, so a fake person or a fake Scan & Share token appears at a facility's counter, or real data attaches to the wrong facility. How ABDM authenticates callbacks to the bridge is Not verified (the official V3 docs were unreachable). | 3×4 = 12 High | CTL-28, CTL-29, CTL-30, CTL-34 | 2×4 = 8 Medium | integration |

## Controls and the evidence that will prove them

| Control | Name | Type | How it is tested (evidence) | Built by |
|---|---|---|---|---|
| [CTL-02](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-02) | Distributed rate limits per tenant and identity | Preventive | Rate-limit suite (section 13) including spoofed X-Forwarded-For and Valkey-down cases; noisy-neighbour test: tenant B's p95 stays within 10% while tenant A is throttled. | P2-S08 |
| [CTL-03](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-03) | Per-tenant quotas and plan entitlements | Preventive, Detective | Unit tests on the limiter; integration test that drives a tenant to its cap. | P2-S07, P2-S08, P6-S08, E05-S08 |
| [CTL-06](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-06) | TLS everywhere | Preventive | TLS scan of public endpoints; Phase 1 tests/unit/test_db_tls.py; config check of Supabase SSL enforcement. | P1-S02, P1-S08 |
| [CTL-10](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-10) | Step-up authentication for high-risk actions | Preventive | Authorization matrix (section 13) includes step-up cases; the CI route check; E2E for each listed action. | P3-S09, E15-S02, E21-S02 |
| [CTL-12](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-12) | Patient identity: verified channel, two identifiers, picker | Preventive | E06, E07 and E11 acceptance tests; family mix-up scenarios in the red-team suite (section 13). | E06-S03, E07-S01, E11-S03, E15-S08 |
| [CTL-13](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-13) | OTP service controls | Preventive, Detective | Brute-force test asserts the invalidation and the 15-minute block; send-cap test; log scan for OTP values. | P8-S03, E11-S03, E15-S04, E03-S07, NFR-PRIV-8 |
| [CTL-15](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-15) | Authorization on every endpoint, object and property | Preventive | Authorization matrix test (section 13); object-level tests in the isolation suite. | P3-S05, P2-S10, NFR-SEC-6, NFR-SEC-1 |
| [CTL-17](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-17) | Tenant context fails closed | Preventive | Concurrency test with two tenants on one pool; job tests with a missing or mismatched tenant. | P2-S02, P2-S03, P2-S09, NFR-SEC-6 |
| [CTL-21](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-21) | Input validation on every boundary | Preventive | Schema unit tests; fuzzing (section 13); the P7-S10 build checks. | P7-S10 |
| [CTL-27](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-27) | Error handling and dependency resilience | Preventive, Corrective | Handler unit tests; fault-injection tests in staging (section 13). | P4-S05, NFR-AVAIL-4 |
| [CTL-28](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-28) | Inbound webhook signature verification | Preventive | Webhook signature tests (section 13). | P4-S04, E19-S03, NFR-PERF-5 |
| [CTL-29](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-29) | Replay window and idempotent webhook inbox | Preventive | Replay and duplicate cases (section 13). | P4-S04, E19-S03, NFR-PERF-5 |
| [CTL-30](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-30) | Channel and facility binding to a tenant | Preventive, Detective | Binding cases in section 13; onboarding checklist evidence. | P2-S03, E03-S01, E08-S01 |
| [CTL-33](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-33) | HL7 v2, FHIR and Open Integration Engine hardening | Preventive | HL7 injection vectors; FHIR contract tests; image scan. | E04-S06, E04-S03 |
| [CTL-34](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-34) | ABDM integration controls | Preventive | Sandbox functional tests for M1; WASA (section 11). | E08-S02, E08-S04, E08-S08 |
| [CTL-37](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-37) | Patient message hygiene | Preventive | Template lint (no clinical fields in sensitive templates); E2E checks. | E15-S04, E15-S06 |
| [CTL-40](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-40) | Secrets management | Preventive, Corrective | Secret scanning (CTL-61); configuration tests. | P1-S07, P6-S01 |
| [CTL-42](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-42) | Residency and data minimisation | Preventive, Detective | Data-flow review per epic (section 11); quarterly register review. | E02-S10, NFR-PRIV-1 |
| [CTL-45](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-45) | Prohibited-data guard | Preventive, Detective | Unit tests with valid and invalid samples; staging database and log scans. | E07-S03, E08-S11, E20-S03, P6-S03, NFR-PRIV-7 |
| [CTL-46](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-46) | Presidio redaction before every LLM call and trace | Preventive | Redaction corpus in English, Hindi and regional formats; leakage metric in evals. | P6-S03, E02-S11, NFR-PRIV-6 |
| [CTL-49](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-49) | Human approval and the Confirm gate | Preventive | Flow tests; audit shows the approver for every AI-originated write. | E10-S09, E15-S09, E20-S04, E09-S05, NFR-AI-3 |
| [CTL-56](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-56) | Document access by authorization and OTP | Preventive, Detective | S3 cases in the isolation suite (section 13); OTP-bypass tests. | P8-S05, E15-S04, E15-S06, E15-S07, E15-S08 |
| [CTL-57](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-57) | Tamper-evident audit log | Detective, Preventive | Daily chain-verification job; tamper test. | E02-S09, P5-S07, NFR-OBS-4, NFR-OBS-5 |
| [CTL-59](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-59) | Detection and alerting | Detective | Detection tests with synthetic events; monthly alert drill. | P5-S04, P1-S01 |
| [CTL-60](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-60) | Cost and abuse anomaly monitoring | Detective, Corrective | Synthetic spike test. | E05-S07, E05-S08, P6-S07 |

## Standards mapping

- **OWASP Top 10:2025 (section 6):** A01:2025 Broken Access Control (TH-31); A06:2025 Insecure Design (TH-15, TH-19); A07:2025 Authentication Failures (TH-16); A08:2025 Software or Data Integrity Failures (TH-100); A09:2025 Security Logging and Alerting Failures (TH-91); A10:2025 Mishandling of Exceptional Conditions (TH-37)
- **OWASP API Security Top 10 2023 (section 7):** API1:2023 Broken Object Level Authorization (TH-31); API2:2023 Broken Authentication (TH-66); API4:2023 Unrestricted Resource Consumption (TH-18); API6:2023 Unrestricted Access to Sensitive Business Flows (TH-18); API10:2023 Unsafe Consumption of APIs (TH-37)
- **OWASP LLM Top 10 2025 (section 8.2):** LLM02:2025 Sensitive Information Disclosure (TH-96)
- **OWASP Agentic Top 10 2026 (section 8.3):** none mapped in the Security Architecture
- **ASVS 5.0.0 chapters, through the controls below (section 9.2):** V1 Encoding and Sanitization (CTL-21, CTL-33); V2 Validation and Business Logic (CTL-21); V4 API and Web Service (CTL-27, CTL-28, CTL-29); V5 File Handling (CTL-56); V6 Authentication (CTL-13); V8 Authorization (CTL-10, CTL-15, CTL-17); V9 Self-contained Tokens (CTL-34); V10 OAuth and OIDC (CTL-40); V11 Cryptography (CTL-13, CTL-28, CTL-34); V12 Secure Communication (CTL-06); V13 Configuration (CTL-40); V14 Data Protection (CTL-42, CTL-45, CTL-46); V15 Secure Coding and Architecture (CTL-17); V16 Security Logging and Error Handling (CTL-27, CTL-57, CTL-59); V17 WebRTC (CTL-06)

## Gaps and open items

- STRIDE categories with no catalogue threat in this context: R Repudiation. Confirm at the next design review that none applies, or add a TH row.

## Review log

| Date | Epic or trigger | Reviewer (role) | Change | Design-review record |
|---|---|---|---|---|
| 2026-12-15 | Seed (P7-S04-T01) | Security engineer | Seeded from Security Architecture sections 3 to 9; gaps listed above | n/a |
