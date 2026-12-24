# Threat model: `payments` context

Seeded on 2026-12-15 (P7-S04-T01) from the [Security Architecture](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html) as designed on 12 December 2026: threat rows from section 4, controls from section 5, standards from sections 6 to 9. Update this file at the design review of every epic that touches this context ([how](index.md#update-at-every-epic-design-review)).

Status of the controls: designed, not built. As of 15 December 2026 the task tracker shows no control task done; residual ratings are targets that hold only once the controls are built and tested (Security Architecture section 4). Where Phase 1 already does part of a control, the control's text in the Security Architecture cites the Phase 1 file and line.

| | |
|---|---|
| Owns (LLD 6.1) | Gateway adapters (each hospital's own account), payment intents and links, refunds with approval, settlements, daily reconciliation |
| Tables (LLD 6.1) | payment_intents, payments, refunds, settlements, reconciliation_items |
| Epics | E19 |
| Data classes (Security Architecture 2.1, 2.2) | Patient payments C2; Razorpay OAuth tokens and webhook secrets Secret; card data never reaches SlotSense (Security Architecture 2.4) |
| ASVS 5.0.0 level (Security Architecture 9.1) | L3 |
| Threat owner | Backend lead (payments) |
| Trust boundaries crossed (section 3.1) | TB-01 Internet to AWS edge, TB-03 Messaging providers to our gateway and workers, TB-11 SlotSense to hospital systems, TB-12 SlotSense to national and financial networks |
| Baseline threats inherited | TH-14, TH-20, TH-21, TH-33 ([every context](index.md#baseline-threats-every-context-inherits)) |
| Phase 1 threats carried forward (`docs/security/threat-model.md`) | none |

## STRIDE view

| Category | Threats |
|---|---|
| S Spoofing | TH-40, TH-42, TH-67 |
| T Tampering | TH-35, TH-37, TH-39, TH-67, TH-68, TH-70, TH-104 |
| R Repudiation | none in the catalogue |
| I Information disclosure | TH-71 |
| D Denial of service | TH-02, TH-35 |
| E Elevation of privilege | TH-69, TH-71, TH-104 |
| LINDDUN and safety | Nc Non-compliance: TH-72 |

## Threats

| ID | Category | Threat (attacker and path) | Inherent | Controls | Residual | Also in |
|---|---|---|---|---|---|---|
| [TH-02](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-02) | D | An attacker posts junk or unsigned requests to the webhook gateway in volume, so signature checks and inbox writes queue up and genuine Razorpay webhooks miss their 5-second window; Razorpay retries for 24 hours and then disables the webhook (Razorpay). | 3×4 = 12 High | CTL-01, CTL-02, CTL-27, CTL-28, CTL-29 | 2×3 = 6 Medium | cross-cutting, shared, channels |
| [TH-35](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-35) | D, T | Sensitive business flows are automated: bots or a competitor hold many slots (holds, pending pay-to-confirm, waitlist claims), create fake bookings that become no-shows, or post fake doctor ratings (NMC bans fake or manipulated ratings). | 3×3 = 9 Medium | CTL-02, CTL-12, CTL-26 | 2×2 = 4 Low | scheduling, engagement |
| [TH-37](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-37) | T | Unsafe consumption: responses from the HIS, ABDM, payment gateways or Meta are trusted without validation, so a compromised or faulty HIS injects malformed slots, tariffs or markup, or an oversized or redirected response stalls a worker. | 3×4 = 12 High | CTL-06, CTL-21, CTL-27, CTL-33 | 2×3 = 6 Medium | integration, patients, estimates |
| [TH-39](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-39) | T | A captured genuine webhook (a WhatsApp button reply, a Razorpay payment.captured) is replayed to repeat a booking, cancellation or confirmation. Meta retries for up to 7 days and warns that retries can duplicate notifications (Meta). | 3×4 = 12 High | CTL-24, CTL-29 | 1×4 = 4 Low | channels, shared |
| [TH-40](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-40) | S | Signature checks are bypassed through implementation errors: the HMAC is computed over re-serialised JSON instead of the raw bytes, compared in non-constant time, skipped when the header is missing, or disabled by a development flag left on in production. | 3×5 = 15 High | CTL-28, CTL-65, CTL-71 | 1×5 = 5 Medium | channels, integration |
| [TH-42](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-42) | S | Criminals message patients as the hospital (look-alike WhatsApp numbers, spoofed SMS headers or email) with fake payment or report links. | 4×3 = 12 High | CTL-35, CTL-37 | 3×3 = 9 Medium | channels |
| [TH-67](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-67) | S, T | A forged Razorpay webhook without a valid X-Razorpay-Signature marks an unpaid pay-to-confirm appointment as paid. | 3×4 = 12 High | CTL-28, CTL-29, CTL-35 | 1×4 = 4 Low | - |
| [TH-68](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-68) | T | The amount on a payment link or order comes from the browser, a URL or the LLM, so a patient pays 1 rupee for a 1,000-rupee consultation. | 3×4 = 12 High | CTL-35, CTL-48 | 1×4 = 4 Low | org |
| [TH-69](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-69) | E | A cashier or a compromised staff account issues refunds to a different account, repeatedly, or above policy. | 3×4 = 12 High | CTL-10, CTL-35, CTL-57, CTL-59 | 2×3 = 6 Medium | - |
| [TH-70](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-70) | T | Concurrent pay-to-confirm on one slot books it twice or charges twice; a retried link creation charges twice; or webhooks stop after 24 hours of failures and paid patients lose their slot. | 3×3 = 9 Medium | CTL-24, CTL-29, CTL-35, CTL-59 | 1×3 = 3 Low | scheduling |
| [TH-71](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-71) | I, E | A hospital's Razorpay OAuth tokens (access token about 90 days, refresh token 180 days) leak and give read and write access to its merchant account: refunds, payment links and settlement data. | 2×5 = 10 High | CTL-32, CTL-40, CTL-41 | 1×5 = 5 Medium | - |
| [TH-72](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-72) | Nc | The product drifts into collecting and settling patient money, which would make SlotSense a payment aggregator that needs RBI authorisation (net worth of 15 crore rupees at application) (RBI). | 2×5 = 10 High | CTL-35, CTL-65 | 1×5 = 5 Medium | platform |
| [TH-104](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-104) | T, E | A forged or replayed Razorpay connect callback, or a finance user tricked into authorising the wrong account, links an attacker's merchant account to a hospital, so patients' payments settle to the attacker. | 2×5 = 10 High | CTL-10, CTL-30, CTL-32, CTL-35 | 1×5 = 5 Medium | - |

## Controls and the evidence that will prove them

| Control | Name | Type | How it is tested (evidence) | Built by |
|---|---|---|---|---|
| [CTL-01](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-01) | WAF and DDoS protection | Preventive, Detective | Replay a known-bad request set in staging; load test the rate rules; a direct-to-origin request fails; an ops-host request from an unlisted IP gets 403. | P1-S04, P3-S08, NFR-AVAIL-1 |
| [CTL-02](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-02) | Distributed rate limits per tenant and identity | Preventive | Rate-limit suite (section 13) including spoofed X-Forwarded-For and Valkey-down cases; noisy-neighbour test: tenant B's p95 stays within 10% while tenant A is throttled. | P2-S08 |
| [CTL-06](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-06) | TLS everywhere | Preventive | TLS scan of public endpoints; Phase 1 tests/unit/test_db_tls.py; config check of Supabase SSL enforcement. | P1-S02, P1-S08 |
| [CTL-10](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-10) | Step-up authentication for high-risk actions | Preventive | Authorization matrix (section 13) includes step-up cases; the CI route check; E2E for each listed action. | P3-S09, E15-S02, E21-S02 |
| [CTL-12](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-12) | Patient identity: verified channel, two identifiers, picker | Preventive | E06, E07 and E11 acceptance tests; family mix-up scenarios in the red-team suite (section 13). | E06-S03, E07-S01, E11-S03, E15-S08 |
| [CTL-21](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-21) | Input validation on every boundary | Preventive | Schema unit tests; fuzzing (section 13); the P7-S10 build checks. | P7-S10 |
| [CTL-24](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-24) | Idempotency, concurrency and integrity constraints | Preventive | Phase 1 parallel-booking tests; idempotency replay tests. | E19-S02, P4-S04 |
| [CTL-26](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-26) | Limits on sensitive business flows | Preventive, Detective | Abuse scenarios (section 13). | E14-S04, E18-S08, E19-S02, E03-S07 |
| [CTL-27](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-27) | Error handling and dependency resilience | Preventive, Corrective | Handler unit tests; fault-injection tests in staging (section 13). | P4-S05, NFR-AVAIL-4 |
| [CTL-28](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-28) | Inbound webhook signature verification | Preventive | Webhook signature tests (section 13). | P4-S04, E19-S03, NFR-PERF-5 |
| [CTL-29](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-29) | Replay window and idempotent webhook inbox | Preventive | Replay and duplicate cases (section 13). | P4-S04, E19-S03, NFR-PERF-5 |
| [CTL-30](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-30) | Channel and facility binding to a tenant | Preventive, Detective | Binding cases in section 13; onboarding checklist evidence. | P2-S03, E03-S01, E08-S01 |
| [CTL-32](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-32) | Integration and gateway credentials | Preventive | Encryption round-trip tests; database-dump inspection shows ciphertext; log scan. | E04-S02, E19-S01 |
| [CTL-33](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-33) | HL7 v2, FHIR and Open Integration Engine hardening | Preventive | HL7 injection vectors; FHIR contract tests; image scan. | E04-S06, E04-S03 |
| [CTL-35](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-35) | Payment integrity | Preventive, Detective, Corrective | E19 acceptance tests; amount-tamper tests; reconciliation report review. | E19-S01, E19-S02, E19-S03, E19-S07, E19-S08 |
| [CTL-37](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-37) | Patient message hygiene | Preventive | Template lint (no clinical fields in sensitive templates); E2E checks. | E15-S04, E15-S06 |
| [CTL-40](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-40) | Secrets management | Preventive, Corrective | Secret scanning (CTL-61); configuration tests. | P1-S07, P6-S01 |
| [CTL-41](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-41) | Key management | Preventive, Detective | IaC review; alert test. | P1-S09, P2-S11, NFR-SEC-3 |
| [CTL-48](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-48) | Tool allowlists and code-injected identity | Preventive | Injection evals PI-01 to PI-04 and the red-team suite; tool-contract unit tests. | E10-S01 |
| [CTL-57](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-57) | Tamper-evident audit log | Detective, Preventive | Daily chain-verification job; tamper test. | E02-S09, P5-S07, NFR-OBS-4, NFR-OBS-5 |
| [CTL-59](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-59) | Detection and alerting | Detective | Detection tests with synthetic events; monthly alert drill. | P5-S04, P1-S01 |
| [CTL-65](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-65) | Review gates and threat-model upkeep | Preventive | Branch-protection export; review records. | P7-S04 |
| [CTL-71](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-71) | Secure configuration baselines | Preventive, Detective | Configuration check jobs; Security Hub results. | P1-S05, P7-S07 |

## Standards mapping

- **OWASP Top 10:2025 (section 6):** A04:2025 Cryptographic Failures (TH-71); A06:2025 Insecure Design (TH-35, TH-68, TH-70, TH-72); A08:2025 Software or Data Integrity Failures (TH-39, TH-40, TH-67, TH-104); A10:2025 Mishandling of Exceptional Conditions (TH-02, TH-37)
- **OWASP API Security Top 10 2023 (section 7):** API2:2023 Broken Authentication (TH-71); API6:2023 Unrestricted Access to Sensitive Business Flows (TH-35, TH-69); API10:2023 Unsafe Consumption of APIs (TH-37)
- **OWASP LLM Top 10 2025 (section 8.2):** LLM06:2025 Excessive Agency (TH-68)
- **OWASP Agentic Top 10 2026 (section 8.3):** ASI02:2026 Tool Misuse and Exploitation (TH-68)
- **ASVS 5.0.0 chapters, through the controls below (section 9.2):** V1 Encoding and Sanitization (CTL-21, CTL-33); V2 Validation and Business Logic (CTL-21, CTL-24, CTL-26, CTL-35); V4 API and Web Service (CTL-27, CTL-28, CTL-29); V8 Authorization (CTL-10); V9 Self-contained Tokens (CTL-32); V10 OAuth and OIDC (CTL-32, CTL-40); V11 Cryptography (CTL-28, CTL-41); V12 Secure Communication (CTL-06); V13 Configuration (CTL-40, CTL-71); V15 Secure Coding and Architecture (CTL-24, CTL-65); V16 Security Logging and Error Handling (CTL-27, CTL-57, CTL-59); V17 WebRTC (CTL-06)

## Gaps and open items

- STRIDE categories with no catalogue threat in this context: R Repudiation. Confirm at the next design review that none applies, or add a TH row.

## Review log

| Date | Epic or trigger | Reviewer (role) | Change | Design-review record |
|---|---|---|---|---|
| 2026-12-15 | Seed (P7-S04-T01) | Security engineer | Seeded from Security Architecture sections 3 to 9; gaps listed above | n/a |
| 2026-12-24 | E19-S01-T06 partner OAuth and tokens (ASVS 5.0.0 L3) | Security engineer | Verified CTL-32, CTL-40, CTL-41, CTL-10, CTL-16 for AC1, AC3, AC5, AC7: the OAuth state is HMAC-signed, bound to tenant and sign-in session, expires and is claimed once (`payments.oauth_state`); the code is exchanged server to server; tokens are sealed with AES-GCM whose associated data binds tenant, field and account id, so tenant A's ciphertext never opens in tenant B's context; views carry no token; connect and disconnect need a fresh sign-in. Finding (fixed, raised in review on 24 Dec): `refresh_due` committed every rotated token with the job and mailed inside it, so a failing mail could roll back tokens the provider had already rotated; each rotation now commits on its own and notices go after, within 30 s. No open high finding. | `payments/app/gateway_accounts.py`; `tests/integration/payments/test_reconcile.py`, `test_payment_safety.py` |
| 2026-12-24 | E19-S05-T05 counter QR | Security engineer | Verified CTL-15, CTL-35, CTL-24 for AC3, AC5: another branch's or tenant's intent is 404 (`_intent_within`); a counter intent turns paid only from a verified capture or a HIS receipt number recorded as `external`; no path sets paid by itself; QR and HIS records take an Idempotency-Key. No open finding. | `payments/app/intents.py`; `tests/integration/payments/test_counter_qr.py` |
| 2026-12-24 | E19-S07-T05 refunds (ASVS 5.0.0 L3) | Security engineer | Verified CTL-35, CTL-24, CTL-10, CTL-49 for AC1-AC3 in the module: a request names only the payment, so money goes back the way it came; exceptions wait for a second person (`ck_refunds_two_person`) who signs in again and approves the version read; live refunds never pass the capture (`refunds_total_guard`); Idempotency-Key per request and the refund id at the gateway; no assistant or voice code imports payments. The gateway refund call itself waits for E19-S07-T02 (Razorpay sandbox). No open high finding. | `payments/app/refunds.py` |
| 2026-12-24 | E19-S09-T05 payment rules | Security engineer | Verified CTL-57, CTL-03, CTL-35 for AC1-AC3: a rule change is audited with before and after; reads and changes require the F19 entitlement and the rules permissions; pay-to-confirm on an emergency department is refused in code (EMERGENCY_NOT_GATED) and by the trigger `branch_departments_emergency_guard`. No open finding. | `payments/app/rules.py` |
| 2026-12-24 | E19-S10-T03 gateway fallback | Security engineer | Verified CTL-35, CTL-27, CTL-57 for AC2-AC4: with the breaker open no intent or hold is made and no paid state is assumed; breakers are keyed by tenant and account; each fallback booking writes `payments.fallback_used`. No open finding. | `payments/contracts.py`, `payments/app/common.py`; `tests/integration/payments/test_gateway_fallback.py` |
