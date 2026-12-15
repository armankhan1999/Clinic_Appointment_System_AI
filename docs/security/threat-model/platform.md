# Threat model: `platform` context

Seeded on 2026-12-15 (P7-S04-T01) from the [Security Architecture](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html) as designed on 12 December 2026: threat rows from section 4, controls from section 5, standards from sections 6 to 9. Update this file at the design review of every epic that touches this context ([how](index.md#update-at-every-epic-design-review)).

Status of the controls: designed, not built. As of 15 December 2026 the task tracker shows no control task done; residual ratings are targets that hold only once the controls are built and tested (Security Architecture section 4). Where Phase 1 already does part of a control, the control's text in the Security Architecture cites the Phase 1 file and line.

| | |
|---|---|
| Owns (LLD 6.1) | Tenant catalog, plans, entitlements and feature switches, quotas, usage metering, subscriptions, invoices, tenant settings and branch overrides, domains, branding, status page data |
| Tables (LLD 6.1) | tenants, tenant_domains, plans, tenant_entitlements, clinic_settings, branch_settings, feature_switches, usage_events, invoices |
| Epics | E05, P2 |
| Data classes (Security Architecture 2.1, 2.2) | Tenant configuration C1, integrity-critical; SaaS billing data: usage C1, billing contacts C2 (SlotSense is the fiduciary) |
| ASVS 5.0.0 level (Security Architecture 9.1) | L2 |
| Threat owner | Backend lead (platform) |
| Trust boundaries crossed (section 3.1) | TB-07 Tenant A to tenant B, TB-09 Raw to redacted data, and AWS to Google, TB-10 Model output to code, TB-13 SlotSense people to production |
| Baseline threats inherited | TH-14, TH-20, TH-21, TH-33 ([every context](index.md#baseline-threats-every-context-inherits)) |
| Phase 1 threats carried forward (`docs/security/threat-model.md`) | none (single-row `clinic_settings` becomes per-tenant settings) |

## STRIDE view

| Category | Threats |
|---|---|
| S Spoofing | TH-102, TH-103 |
| T Tampering | TH-30, TH-102 |
| R Repudiation | none in the catalogue |
| I Information disclosure | TH-24, TH-30, TH-90, TH-103 |
| D Denial of service | TH-49 |
| E Elevation of privilege | none in the catalogue |
| LINDDUN and safety | Nc Non-compliance: TH-72, TH-99 |

## Threats

| ID | Category | Threat (attacker and path) | Inherent | Controls | Residual | Also in |
|---|---|---|---|---|---|---|
| [TH-24](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-24) | I | Valkey keys without a tenant prefix (for example slots:doctor:42) return tenant A's cached slots, settings or limiter state to tenant B; Phase 1 integer IDs collide across tenants. | 3×4 = 12 High | CTL-18, CTL-65 | 1×4 = 4 Low | shared, scheduling |
| [TH-30](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-30) | I, T | A channel or connector is bound to the wrong tenant at onboarding: hospital A's WhatsApp phone_number_id, Telegram bot, phone number or HIS connector is registered under hospital B, so patients' messages or HIS events land in the wrong hospital; or an outbound webhook subscription points at another tenant's endpoint. | 2×5 = 10 High | CTL-10, CTL-30, CTL-31, CTL-32 | 1×4 = 4 Low | channels, integration |
| [TH-49](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-49) | D · LLM10 | Denial of wallet: a script or a looping conversation burns tokens, WhatsApp replies or voice minutes against one tenant's allowance and our margin. | 4×3 = 12 High | CTL-02, CTL-03, CTL-50, CTL-60 | 2×2 = 4 Low | assistant |
| [TH-72](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-72) | Nc | The product drifts into collecting and settling patient money, which would make SlotSense a payment aggregator that needs RBI authorisation (net worth of 15 crore rupees at application) (RBI). | 2×5 = 10 High | CTL-35, CTL-65 | 1×5 = 5 Medium | payments |
| [TH-90](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-90) | I | A SlotSense implementation engineer downloads a hospital's patient or doctor list during onboarding and keeps it on a laptop. | 3×4 = 12 High | CTL-14, CTL-56, CTL-73 | 2×3 = 6 Medium | cross-cutting |
| [TH-99](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-99) | Nc (Non-compliance) | Patient data reaches a processor outside India: Vertex pay-as-you-go without single-zone provisioned throughput, Gemini Live, gemini-embedding-001, a billing tool hosted abroad, or Supabase EU logs; ADR-228 promises India-only processing. | 4×4 = 16 High | CTL-42, CTL-53, CTL-72 | 3×3 = 9 Medium | assistant, cross-cutting |
| [TH-102](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-102) | S, T | A look-alike site embeds a hospital's booking widget or frames the patient app to harvest OTPs, show fake prices around it, or trick patients into booking (clickjacking). | 3×3 = 9 Medium | CTL-13, CTL-22, CTL-75 | 1×3 = 3 Low | identity |
| [TH-103](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-103) | I, S | Tenant confusion on white-label patient domains: a forged Host header, an unverified custom domain or a cookie scoped to a shared parent domain makes tenant A's patient app render tenant B's branding or accept tenant B's patient session. | 3×4 = 12 High | CTL-13, CTL-17, CTL-75 | 1×4 = 4 Low | identity |

## Controls and the evidence that will prove them

| Control | Name | Type | How it is tested (evidence) | Built by |
|---|---|---|---|---|
| [CTL-02](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-02) | Distributed rate limits per tenant and identity | Preventive | Rate-limit suite (section 13) including spoofed X-Forwarded-For and Valkey-down cases; noisy-neighbour test: tenant B's p95 stays within 10% while tenant A is throttled. | P2-S08 |
| [CTL-03](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-03) | Per-tenant quotas and plan entitlements | Preventive, Detective | Unit tests on the limiter; integration test that drives a tenant to its cap. | P2-S07, P2-S08, P6-S08, E05-S08 |
| [CTL-10](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-10) | Step-up authentication for high-risk actions | Preventive | Authorization matrix (section 13) includes step-up cases; the CI route check; E2E for each listed action. | P3-S09, E15-S02, E21-S02 |
| [CTL-13](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-13) | OTP service controls | Preventive, Detective | Brute-force test asserts the invalidation and the 15-minute block; send-cap test; log scan for OTP values. | P8-S03, E11-S03, E15-S04, E03-S07, NFR-PRIV-8 |
| [CTL-14](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-14) | Platform operator access model | Preventive, Detective | Authorization matrix includes operator roles; self-approval returns 403; test that operator access appears in the tenant's audit view; expired grant returns 401. | P3-S08, NFR-SEC-2 |
| [CTL-17](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-17) | Tenant context fails closed | Preventive | Concurrency test with two tenants on one pool; job tests with a missing or mismatched tenant. | P2-S02, P2-S03, P2-S09, NFR-SEC-6 |
| [CTL-18](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-18) | Tenant-namespaced keys in every store | Preventive | Per-store cases in the isolation suite (section 13); static lint in CI. | P2-S10, NFR-SEC-6 |
| [CTL-22](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-22) | Output encoding, CSP and security headers | Preventive | Header assertions in E2E; CSP reports in staging; DAST (section 11). | P8-S01, E03-S07, P7-S10 |
| [CTL-30](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-30) | Channel and facility binding to a tenant | Preventive, Detective | Binding cases in section 13; onboarding checklist evidence. | P2-S03, E03-S01, E08-S01 |
| [CTL-31](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-31) | Signed outbound webhooks | Preventive | Contract tests; SSRF cases (section 13). | E04-S08 |
| [CTL-32](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-32) | Integration and gateway credentials | Preventive | Encryption round-trip tests; database-dump inspection shows ciphertext; log scan. | E04-S02, E19-S01 |
| [CTL-35](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-35) | Payment integrity | Preventive, Detective, Corrective | E19 acceptance tests; amount-tamper tests; reconciliation report review. | E19-S01, E19-S02, E19-S03, E19-S07, E19-S08 |
| [CTL-42](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-42) | Residency and data minimisation | Preventive, Detective | Data-flow review per epic (section 11); quarterly register review. | E02-S10, NFR-PRIV-1 |
| [CTL-50](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-50) | Token, time and cost budgets; kill switch | Preventive, Corrective | Budget tests; kill-switch drill. | P6-S07, P6-S08, NFR-AI-4 |
| [CTL-53](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-53) | Vertex AI residency and retention settings | Preventive | Daily job reads cacheConfig and endpoint settings and alerts on drift. | P6-S01, NFR-AI-5, NFR-PRIV-1 |
| [CTL-56](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-56) | Document access by authorization and OTP | Preventive, Detective | S3 cases in the isolation suite (section 13); OTP-bypass tests. | P8-S05, E15-S04, E15-S06, E15-S07, E15-S08 |
| [CTL-60](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-60) | Cost and abuse anomaly monitoring | Detective, Corrective | Synthetic spike test. | E05-S07, E05-S08, P6-S07 |
| [CTL-65](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-65) | Review gates and threat-model upkeep | Preventive | Branch-protection export; review records. | P7-S04 |
| [CTL-72](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-72) | Vendor and sub-processor management | Preventive | Register review; contract checklist. | E02-S10 |
| [CTL-73](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-73) | Personnel security and training | Preventive, Corrective | Training, device and access-review records. | P7-S11 |
| [CTL-75](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-75) | Tenant domains, embeds and patient-session binding | Preventive, Detective | Cross-domain cookie test; widget embedded on an unregistered origin refuses to load and logs the attempt; unknown-host test. | P8-S02, P8-S04, E03-S07 |

Evidence already in the repository: `apps/backend/scripts/lint_platform_schema.py` keeps patient data out of the `platform` schema (P2-S01-T04, done 15 Dec 2026, commit ff8af3b per the task tracker).

## Standards mapping

- **OWASP Top 10:2025 (section 6):** A01:2025 Broken Access Control (TH-24, TH-103); A06:2025 Insecure Design (TH-72); A07:2025 Authentication Failures (TH-102)
- **OWASP API Security Top 10 2023 (section 7):** API4:2023 Unrestricted Resource Consumption (TH-49); API9:2023 Improper Inventory Management (TH-99)
- **OWASP LLM Top 10 2025 (section 8.2):** LLM02:2025 Sensitive Information Disclosure (TH-99); LLM10:2025 Unbounded Consumption (TH-49)
- **OWASP Agentic Top 10 2026 (section 8.3):** none mapped in the Security Architecture
- **ASVS 5.0.0 chapters, through the controls below (section 9.2):** V1 Encoding and Sanitization (CTL-22); V2 Validation and Business Logic (CTL-35); V3 Web Frontend Security (CTL-22, CTL-75); V5 File Handling (CTL-56); V6 Authentication (CTL-13, CTL-14); V7 Session Management (CTL-75); V8 Authorization (CTL-10, CTL-14, CTL-17); V9 Self-contained Tokens (CTL-32); V10 OAuth and OIDC (CTL-32); V11 Cryptography (CTL-13); V14 Data Protection (CTL-42); V15 Secure Coding and Architecture (CTL-17, CTL-65)

## Gaps and open items

- Candidate threat, not in the catalogue: Plan-entitlement bypass (E): a tenant calls an endpoint of a feature outside its plan. CTL-03 enforces entitlements and E01-S02-AC5 sets the `feature_not_in_plan` behaviour, but no TH row names the threat (CTL-03 mitigates TH-04, TH-18, TH-34, TH-49 only). Raise at the E05 design review.
- Candidate threat, not in the catalogue: Usage-ledger integrity (T, R): usage events double-counted, lost or altered produce a wrong invoice that neither side can prove. No TH row; CTL-60 watches cost anomalies, not ledger integrity. Raise at the E05 design review.
- Candidate threat, not in the catalogue: Public status page content (I): a tenant name or personal data in an incident note on the public page. P5-S08-AC2 scans for it, but no TH row names it. Raise at the P5 design review.
- STRIDE categories with no catalogue threat in this context: R Repudiation, E Elevation of privilege. Confirm at the next design review that none applies, or add a TH row.

## Review log

| Date | Epic or trigger | Reviewer (role) | Change | Design-review record |
|---|---|---|---|---|
| 2026-12-15 | Seed (P7-S04-T01) | Security engineer | Seeded from Security Architecture sections 3 to 9; gaps listed above | n/a |
