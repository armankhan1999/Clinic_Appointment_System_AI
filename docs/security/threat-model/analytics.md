# Threat model: `analytics` context

Seeded on 2026-12-15 (P7-S04-T01) from the [Security Architecture](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html) as designed on 12 December 2026: threat rows from section 4, controls from section 5, standards from sections 6 to 9. Update this file at the design review of every epic that touches this context ([how](index.md#update-at-every-epic-design-review)).

Status of the controls: designed, not built. As of 15 December 2026 the task tracker shows no control task done; residual ratings are targets that hold only once the controls are built and tested (Security Architecture section 4). Where Phase 1 already does part of a control, the control's text in the Security Architecture cites the Phase 1 file and line.

| | |
|---|---|
| Owns (LLD 6.1) | KPI queries over materialized views, exports and schedules, business metrics for the operations console |
| Tables (LLD 6.1) | views defined in data LLD section 3; export_jobs |
| Epics | E22, E05 |
| Data classes (Security Architecture 2.1, 2.2) | Aggregates over C2 and C3 data; exports carry the class of their richest column |
| ASVS 5.0.0 level (Security Architecture 9.1) | L2 |
| Threat owner | Backend lead (analytics) |
| Trust boundaries crossed (section 3.1) | TB-07 Tenant A to tenant B, TB-09 Raw to redacted data, and AWS to Google |
| Baseline threats inherited | TH-14, TH-20, TH-21, TH-33 ([every context](index.md#baseline-threats-every-context-inherits)) |
| Phase 1 threats carried forward (`docs/security/threat-model.md`) | none |

## STRIDE view

| Category | Threats |
|---|---|
| S Spoofing | none in the catalogue |
| T Tampering | none in the catalogue |
| R Repudiation | none in the catalogue |
| I Information disclosure | TH-23, TH-29, TH-91 |
| D Denial of service | TH-34 |
| E Elevation of privilege | none in the catalogue |
| LINDDUN and safety | Li Linking: TH-92; Id Identifying: TH-93 |

## Threats

| ID | Category | Threat (attacker and path) | Inherent | Controls | Residual | Also in |
|---|---|---|---|---|---|---|
| [TH-23](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-23) | I | A worker or scheduler job runs for tenant B under tenant A's context (tenant ID missing from the SQS envelope, or a loop over all tenants inside one transaction) and sends one hospital's reminders or exports with another's data. | 3×5 = 15 High | CTL-17, CTL-18 | 1×5 = 5 Medium | shared, engagement |
| [TH-29](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-29) | I | A materialized view built across all tenants is granted to the app role or to embedded BI and queried directly, so one chain's leadership sees another chain's KPIs. | 3×5 = 15 High | CTL-15, CTL-19 | 1×5 = 5 Medium | - |
| [TH-34](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-34) | D | A user or script asks for huge pages, unbounded cross-branch slot searches, large exports or many parallel requests, and exhausts database and pooler connections that every tenant shares. | 3×4 = 12 High | CTL-02, CTL-03, CTL-21, CTL-27 | 2×3 = 6 Medium | shared, scheduling |
| [TH-91](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-91) | I | A hospital staff member snoops on a VIP patient's record or mass-exports patient lists for a competitor. | 4×4 = 16 High | CTL-10, CTL-15, CTL-57, CTL-59 | 3×3 = 9 Medium | patients, compliance |
| [TH-92](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-92) | Li (Linking) | The same phone number hashed with one global key links a person's visits across unrelated hospitals in the pooled database, analytics or traces. | 3×4 = 12 High | CTL-19, CTL-39, CTL-42 | 1×4 = 4 Low | shared |
| [TH-93](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-93) | Id (Identifying) | Redacted traces or evaluation sets re-identify patients from rare departments, small branches and timestamps; small cells in chain analytics reveal individuals. | 3×4 = 12 High | CTL-19, CTL-46, CTL-54 | 2×3 = 6 Medium | assistant |

## Controls and the evidence that will prove them

| Control | Name | Type | How it is tested (evidence) | Built by |
|---|---|---|---|---|
| [CTL-02](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-02) | Distributed rate limits per tenant and identity | Preventive | Rate-limit suite (section 13) including spoofed X-Forwarded-For and Valkey-down cases; noisy-neighbour test: tenant B's p95 stays within 10% while tenant A is throttled. | P2-S08 |
| [CTL-03](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-03) | Per-tenant quotas and plan entitlements | Preventive, Detective | Unit tests on the limiter; integration test that drives a tenant to its cap. | P2-S07, P2-S08, P6-S08, E05-S08 |
| [CTL-10](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-10) | Step-up authentication for high-risk actions | Preventive | Authorization matrix (section 13) includes step-up cases; the CI route check; E2E for each listed action. | P3-S09, E15-S02, E21-S02 |
| [CTL-15](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-15) | Authorization on every endpoint, object and property | Preventive | Authorization matrix test (section 13); object-level tests in the isolation suite. | P3-S05, P2-S10, NFR-SEC-6, NFR-SEC-1 |
| [CTL-17](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-17) | Tenant context fails closed | Preventive | Concurrency test with two tenants on one pool; job tests with a missing or mismatched tenant. | P2-S02, P2-S03, P2-S09, NFR-SEC-6 |
| [CTL-18](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-18) | Tenant-namespaced keys in every store | Preventive | Per-store cases in the isolation suite (section 13); static lint in CI. | P2-S10, NFR-SEC-6 |
| [CTL-19](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-19) | Tenant-safe analytics | Preventive | Analytics cases in the isolation suite (section 13). | E22-S01, E22-S11, NFR-SEC-6 |
| [CTL-21](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-21) | Input validation on every boundary | Preventive | Schema unit tests; fuzzing (section 13); the P7-S10 build checks. | P7-S10 |
| [CTL-27](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-27) | Error handling and dependency resilience | Preventive, Corrective | Handler unit tests; fault-injection tests in staging (section 13). | P4-S05, NFR-AVAIL-4 |
| [CTL-39](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-39) | Field-level envelope encryption and per-tenant blind indexes | Preventive | Unit tests; database-dump inspection; cross-tenant index test. | E07-S03, NFR-SEC-3 |
| [CTL-42](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-42) | Residency and data minimisation | Preventive, Detective | Data-flow review per epic (section 11); quarterly register review. | E02-S10, NFR-PRIV-1 |
| [CTL-46](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-46) | Presidio redaction before every LLM call and trace | Preventive | Redaction corpus in English, Hindi and regional formats; leakage metric in evals. | P6-S03, E02-S11, NFR-PRIV-6 |
| [CTL-54](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-54) | Langfuse hardening and client-side masking | Preventive, Detective | Trace scan for personal data; erasure test. | P6-S04 |
| [CTL-57](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-57) | Tamper-evident audit log | Detective, Preventive | Daily chain-verification job; tamper test. | E02-S09, P5-S07, NFR-OBS-4, NFR-OBS-5 |
| [CTL-59](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-59) | Detection and alerting | Detective | Detection tests with synthetic events; monthly alert drill. | P5-S04, P1-S01 |

## Standards mapping

- **OWASP Top 10:2025 (section 6):** A01:2025 Broken Access Control (TH-23, TH-29); A04:2025 Cryptographic Failures (TH-92); A09:2025 Security Logging and Alerting Failures (TH-91)
- **OWASP API Security Top 10 2023 (section 7):** API3:2023 Broken Object Property Level Authorization (TH-29); API4:2023 Unrestricted Resource Consumption (TH-34)
- **OWASP LLM Top 10 2025 (section 8.2):** LLM02:2025 Sensitive Information Disclosure (TH-93)
- **OWASP Agentic Top 10 2026 (section 8.3):** none mapped in the Security Architecture
- **ASVS 5.0.0 chapters, through the controls below (section 9.2):** V1 Encoding and Sanitization (CTL-21); V2 Validation and Business Logic (CTL-21); V4 API and Web Service (CTL-27); V8 Authorization (CTL-10, CTL-15, CTL-17); V11 Cryptography (CTL-39); V14 Data Protection (CTL-39, CTL-42, CTL-46); V15 Secure Coding and Architecture (CTL-17); V16 Security Logging and Error Handling (CTL-27, CTL-57, CTL-59)

## Gaps and open items

- Candidate threat, not in the catalogue: Formula injection in CSV exports (T): patient-entered text such as `=HYPERLINK(...)` executes when staff open an export in a spreadsheet. Security Architecture 6.1 (A05) and 9.2 (V1) name CSV formula escaping, but no TH row exists. Raise at the E22 design review.
- STRIDE categories with no catalogue threat in this context: S Spoofing, T Tampering, R Repudiation, E Elevation of privilege. Confirm at the next design review that none applies, or add a TH row.

## Review log

| Date | Epic or trigger | Reviewer (role) | Change | Design-review record |
|---|---|---|---|---|
| 2026-12-15 | Seed (P7-S04-T01) | Security engineer | Seeded from Security Architecture sections 3 to 9; gaps listed above | n/a |
