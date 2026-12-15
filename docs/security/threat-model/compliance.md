# Threat model: `compliance` context

Seeded on 2026-12-15 (P7-S04-T01) from the [Security Architecture](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html) as designed on 12 December 2026: threat rows from section 4, controls from section 5, standards from sections 6 to 9. Update this file at the design review of every epic that touches this context ([how](index.md#update-at-every-epic-design-review)).

Status of the controls: designed, not built. As of 15 December 2026 the task tracker shows no control task done; residual ratings are targets that hold only once the controls are built and tested (Security Architecture section 4). Where Phase 1 already does part of a control, the control's text in the Security Architecture cites the Phase 1 file and line.

| | |
|---|---|
| Owns (LLD 6.1) | Consent ledger and notices, rights requests and erasure orchestration, retention policies, breach console, audit hash chain and exports, sub-processor register |
| Tables (LLD 6.1) | consent_records, rights_requests, erasure_steps, retention_policies, breach_incidents, audit_log, sub_processors |
| Epics | E02 |
| Data classes (Security Architecture 2.1, 2.2) | Consent and rights records C2; audit evidence C1, integrity-critical |
| ASVS 5.0.0 level (Security Architecture 9.1) | L3 |
| Threat owner | Compliance product owner |
| Trust boundaries crossed (section 3.1) | TB-07 Tenant A to tenant B, TB-08 Application to data platforms |
| Baseline threats inherited | TH-14, TH-20, TH-21, TH-33 ([every context](index.md#baseline-threats-every-context-inherits)) |
| Phase 1 threats carried forward (`docs/security/threat-model.md`) | T-14 (audit log tampering) |

## STRIDE view

| Category | Threats |
|---|---|
| S Spoofing | none in the catalogue |
| T Tampering | none in the catalogue |
| R Repudiation | TH-14 |
| I Information disclosure | TH-26, TH-61, TH-78, TH-82, TH-91 |
| D Denial of service | none in the catalogue |
| E Elevation of privilege | none in the catalogue |
| LINDDUN and safety | Nr Non-repudiation (privacy): TH-94; DD Data disclosure: TH-96; U Unawareness: TH-61, TH-97; Nc Non-compliance: TH-78, TH-98 |

## Threats

| ID | Category | Threat (attacker and path) | Inherent | Controls | Residual | Also in |
|---|---|---|---|---|---|---|
| [TH-14](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-14) | R | A staff member denies cancelling a slot, exporting data or approving a refund, and the records cannot prove who did it because of shared logins or missing audit fields. | 3×3 = 9 Medium | CTL-07, CTL-57, CTL-58 | 1×3 = 3 Low | identity |
| [TH-26](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-26) | I | Logs, traces or support exports mix tenants: a tenant admin's activity export or a support query returns another tenant's records because the filter is applied client-side or the record has no tenant ID. | 3×4 = 12 High | CTL-14, CTL-18, CTL-58 | 1×4 = 4 Low | cross-cutting, shared |
| [TH-61](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-61) | I, U | Call recordings and transcripts hold health details; they are made without notice, kept longer than needed, open to every call-centre agent, or sent to a speech provider outside India. | 3×4 = 12 High | CTL-36, CTL-42, CTL-43, CTL-44 | 2×3 = 6 Medium | channels |
| [TH-78](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-78) | I, Nc | Supabase ingests and stores platform logs, including Postgres and pgaudit output, in EU data centres (Supabase), so any personal data in SQL text, error text, application_name or connection metadata leaves India. A read replica can also be created in another region (Supabase). | 4×4 = 16 High | CTL-23, CTL-42, CTL-58, CTL-71 | 3×3 = 9 Medium | cross-cutting |
| [TH-82](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-82) | I | Sub-processor staff (Supabase, AWS, Google) access data; Supabase states its support staff may access data when a customer asks for help (Supabase). | 2×4 = 8 Medium | CTL-39, CTL-72 | 1×4 = 4 Low | cross-cutting |
| [TH-91](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-91) | I | A hospital staff member snoops on a VIP patient's record or mass-exports patient lists for a competitor. | 4×4 = 16 High | CTL-10, CTL-15, CTL-57, CTL-59 | 3×3 = 9 Medium | patients, analytics |
| [TH-94](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-94) | Nr (Non-repudiation) | Consent and audit records keep more than proof needs (full chat text, recordings), so a sensitive visit can later be attributed to a patient from records that should hold only the consent facts. | 2×3 = 6 Medium | CTL-43, CTL-44 | 1×3 = 3 Low | - |
| [TH-96](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-96) | DD (Data disclosure) | Excess collection: the bot or forms collect Aadhaar numbers, symptoms or diagnoses as free text, or full addresses, when booking needs none of them. Aadhaar Act s.8A(4) bars offline verifiers from storing Aadhaar numbers (UIDAI). | 4×4 = 16 High | CTL-42, CTL-45, CTL-46 | 2×3 = 6 Medium | patients, assistant |
| [TH-97](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-97) | U (Unawareness and unintervenability) | Patients are not told about AI use, recording, processors or retention; withdrawing consent is harder than giving it (DPDP Rule 3); rights requests are not carried out in every store within the hospital's published period (at most 90 days, Rule 14(3)). | 3×4 = 12 High | CTL-43, CTL-44 | 1×4 = 4 Low | - |
| [TH-98](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-98) | Nc (Non-compliance) | Minors' data feeds marketing messages or the no-show model beyond the health-services exemption (DPDP Fourth Schedule); or logs and personal data are kept less than the one-year minimum (Rules 6(1)(e), 8(3)), or forever. | 3×4 = 12 High | CTL-43, CTL-44, CTL-58 | 2×3 = 6 Medium | engagement |

## Controls and the evidence that will prove them

| Control | Name | Type | How it is tested (evidence) | Built by |
|---|---|---|---|---|
| [CTL-07](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-07) | Cognito staff sign-in with enforced MFA and per-tenant SSO | Preventive | E2E login with and without MFA; MFA report shows 0 staff without MFA; negative test: a user of tenant B's domain on tenant A's provider is refused and logged. | P3-S01, P3-S02, P3-S04, NFR-SEC-2 |
| [CTL-10](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-10) | Step-up authentication for high-risk actions | Preventive | Authorization matrix (section 13) includes step-up cases; the CI route check; E2E for each listed action. | P3-S09, E15-S02, E21-S02 |
| [CTL-14](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-14) | Platform operator access model | Preventive, Detective | Authorization matrix includes operator roles; self-approval returns 403; test that operator access appears in the tenant's audit view; expired grant returns 401. | P3-S08, NFR-SEC-2 |
| [CTL-15](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-15) | Authorization on every endpoint, object and property | Preventive | Authorization matrix test (section 13); object-level tests in the isolation suite. | P3-S05, P2-S10, NFR-SEC-6, NFR-SEC-1 |
| [CTL-18](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-18) | Tenant-namespaced keys in every store | Preventive | Per-store cases in the isolation suite (section 13); static lint in CI. | P2-S10, NFR-SEC-6 |
| [CTL-23](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-23) | Parameterised SQL; no personal data in database metadata | Preventive | Phase 1 test_engine_hides_sql_parameters_in_errors; a test that captured SQL text contains no literal values; config check of log_statement. | P1-S08, P7-S10 |
| [CTL-36](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-36) | Voice channel controls | Preventive, Detective | Voice scripts in the red-team suite and the voice emergency eval set (section 13); SIP exposure scan. | E11-S01, E11-S03, E11-S04, E11-S07, E11-S08, E12-S03 |
| [CTL-39](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-39) | Field-level envelope encryption and per-tenant blind indexes | Preventive | Unit tests; database-dump inspection; cross-tenant index test. | E07-S03, NFR-SEC-3 |
| [CTL-42](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-42) | Residency and data minimisation | Preventive, Detective | Data-flow review per epic (section 11); quarterly register review. | E02-S10, NFR-PRIV-1 |
| [CTL-43](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-43) | Retention and erasure engine | Corrective, Preventive | Erasure E2E test asserting absence in each store; restore drill confirms backups age out. | E02-S05, E02-S06, E02-S07, NFR-PRIV-5 |
| [CTL-44](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-44) | Consent ledger, notices and children | Preventive | E02 acceptance tests; counsel review of notices. | E02-S01, E02-S02, E02-S03, E02-S04, E06-S07, NFR-PRIV-3 |
| [CTL-45](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-45) | Prohibited-data guard | Preventive, Detective | Unit tests with valid and invalid samples; staging database and log scans. | E07-S03, E08-S11, E20-S03, P6-S03, NFR-PRIV-7 |
| [CTL-46](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-46) | Presidio redaction before every LLM call and trace | Preventive | Redaction corpus in English, Hindi and regional formats; leakage metric in evals. | P6-S03, E02-S11, NFR-PRIV-6 |
| [CTL-57](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-57) | Tamper-evident audit log | Detective, Preventive | Daily chain-verification job; tamper test. | E02-S09, P5-S07, NFR-OBS-4, NFR-OBS-5 |
| [CTL-58](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-58) | Security logging, retention and time | Detective | Log-scan test in CI and staging; retention configuration check. | P5-S01, P5-S02, P5-S07, NFR-PRIV-2, NFR-PRIV-8, NFR-OBS-1 |
| [CTL-59](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-59) | Detection and alerting | Detective | Detection tests with synthetic events; monthly alert drill. | P5-S04, P1-S01 |
| [CTL-71](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-71) | Secure configuration baselines | Preventive, Detective | Configuration check jobs; Security Hub results. | P1-S05, P7-S07 |
| [CTL-72](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-72) | Vendor and sub-processor management | Preventive | Register review; contract checklist. | E02-S10 |

Evidence already in the repository: Phase 1 append-only `audit_log` (trigger plus revoked UPDATE and DELETE; `docs/security/threat-model.md` T-14); `platform_audit_log` is append-only too (P2-S01-T01, done 15 Dec 2026 per the task tracker).

## Standards mapping

- **OWASP Top 10:2025 (section 6):** A01:2025 Broken Access Control (TH-26); A08:2025 Software or Data Integrity Failures (TH-14); A09:2025 Security Logging and Alerting Failures (TH-14, TH-26, TH-78, TH-91)
- **OWASP API Security Top 10 2023 (section 7):** none mapped in the Security Architecture
- **OWASP LLM Top 10 2025 (section 8.2):** LLM02:2025 Sensitive Information Disclosure (TH-96)
- **OWASP Agentic Top 10 2026 (section 8.3):** none mapped in the Security Architecture
- **ASVS 5.0.0 chapters, through the controls below (section 9.2):** V1 Encoding and Sanitization (CTL-23); V6 Authentication (CTL-07, CTL-14); V8 Authorization (CTL-10, CTL-14, CTL-15); V10 OAuth and OIDC (CTL-07); V11 Cryptography (CTL-39); V13 Configuration (CTL-71); V14 Data Protection (CTL-39, CTL-42, CTL-43, CTL-44, CTL-45, CTL-46); V16 Security Logging and Error Handling (CTL-57, CTL-58, CTL-59); V17 WebRTC (CTL-36)

## Gaps and open items

- Candidate threat, not in the catalogue: Rights-request impostor (S, I): someone files an access or erasure request in another patient's name to obtain an export or erase their records. The rights desk has an identity check (E02-S04), but no TH row names the threat. Raise at the E02 design review.
- STRIDE categories with no catalogue threat in this context: S Spoofing, T Tampering, D Denial of service, E Elevation of privilege. Confirm at the next design review that none applies, or add a TH row.

## Review log

| Date | Epic or trigger | Reviewer (role) | Change | Design-review record |
|---|---|---|---|---|
| 2026-12-15 | Seed (P7-S04-T01) | Security engineer | Seeded from Security Architecture sections 3 to 9; gaps listed above | n/a |
