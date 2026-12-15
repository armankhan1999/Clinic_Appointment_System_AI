# Threat model: `shared` context

Seeded on 2026-12-15 (P7-S04-T01) from the [Security Architecture](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html) as designed on 12 December 2026: threat rows from section 4, controls from section 5, standards from sections 6 to 9. Update this file at the design review of every epic that touches this context ([how](index.md#update-at-every-epic-design-review)).

Status of the controls: designed, not built. As of 15 December 2026 the task tracker shows no control task done; residual ratings are targets that hold only once the controls are built and tested (Security Architecture section 4). Where Phase 1 already does part of a control, the control's text in the Security Architecture cites the Phase 1 file and line.

| | |
|---|---|
| Owns (LLD 6.1) | Kernel only: database session and tenant context, errors, outbox, idempotency, crypto, clock, i18n, HTTP client with timeouts and breakers (HLD 4.5); no business rules and no tables except kernel tables |
| Tables (LLD 6.1) | outbox_events, webhook_inbox, idempotency_keys, job_runs |
| Epics | P2, P4 |
| Data classes (Security Architecture 2.1, 2.2) | Queue and inbox envelopes carry IDs, not personal values (C2 handling rule, Security Architecture 2.2); data keys Secret |
| ASVS 5.0.0 level (Security Architecture 9.1) | L3 (Proposed) for tenant context, crypto and idempotency; L2 for the rest |
| Threat owner | Backend lead with the security lead |
| Trust boundaries crossed (section 3.1) | TB-01 Internet to AWS edge, TB-03 Messaging providers to our gateway and workers, TB-06 Anonymous to authenticated principal at our API, TB-07 Tenant A to tenant B, TB-08 Application to data platforms, TB-11 SlotSense to hospital systems |
| Baseline threats inherited | TH-14, TH-20, TH-21, TH-33 ([every context](index.md#baseline-threats-every-context-inherits)) |
| Phase 1 threats carried forward (`docs/security/threat-model.md`) | T-12 (SQL injection), T-22 (database pooler impersonation) |

## STRIDE view

| Category | Threats |
|---|---|
| S Spoofing | TH-05 |
| T Tampering | TH-25, TH-33, TH-39 |
| R Repudiation | none in the catalogue |
| I Information disclosure | TH-20, TH-22, TH-23, TH-24, TH-25, TH-26, TH-33, TH-41, TH-79 |
| D Denial of service | TH-02, TH-34 |
| E Elevation of privilege | TH-20, TH-21, TH-41 |
| LINDDUN and safety | Li Linking: TH-92 |

## Threats

| ID | Category | Threat (attacker and path) | Inherent | Controls | Residual | Also in |
|---|---|---|---|---|---|---|
| [TH-02](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-02) | D | An attacker posts junk or unsigned requests to the webhook gateway in volume, so signature checks and inbox writes queue up and genuine Razorpay webhooks miss their 5-second window; Razorpay retries for 24 hours and then disables the webhook (Razorpay). | 3×4 = 12 High | CTL-01, CTL-02, CTL-27, CTL-28, CTL-29 | 2×3 = 6 Medium | cross-cutting, channels, payments |
| [TH-05](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-05) | S | Rate-limit evasion or mass lock-out. Phase 1 keys login limits on the last X-Forwarded-For entry only when the peer is loopback (clinic/api/deps.py:38-48) and keeps counters in one process's memory (clinic/agent/rate_limit.py:1, clinic/api/app.py:38,99). In Phase 2, /api/* reaches FastAPI through CloudFront and the ALB (LLD decision FE-01), so the peer is not loopback, so all users of a hospital share one bucket (one attacker locks everyone out), or a careless fix trusts a client-supplied header and the attacker rotates fake addresses. | 4×3 = 12 High | CTL-01, CTL-02 | 1×3 = 3 Low | identity |
| [TH-20](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-20) | I, E | A signed-in user of tenant A calls an API with an object ID that belongs to tenant B (appointment, document, patient) and a query without a tenant predicate returns it. Phase 1 integer keys make IDs easy to guess. | 4×5 = 20 Critical | CTL-15, CTL-16, CTL-17, CTL-18 | 1×5 = 5 Medium | - |
| [TH-21](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-21) | E | Row-level security does not apply: the app connects as the table owner or a BYPASSRLS role, a new table ships without FORCE ROW LEVEL SECURITY, or a policy is permissive. Phase 1 has exactly this permissive pattern, USING (true) WITH CHECK (true) for the app role (apps/backend/migrations/versions/0001_baseline.py:370-374). | 4×5 = 20 Critical | CTL-16, CTL-17, CTL-65 | 1×5 = 5 Medium | - |
| [TH-22](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-22) | I | Tenant context leaks across pooled connections: a session-level SET instead of SET LOCAL, or a context variable shared across async tasks, leaves tenant A's ID on a connection that then serves tenant B through Supavisor transaction pooling. | 3×5 = 15 High | CTL-16, CTL-17 | 1×5 = 5 Medium | - |
| [TH-23](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-23) | I | A worker or scheduler job runs for tenant B under tenant A's context (tenant ID missing from the SQS envelope, or a loop over all tenants inside one transaction) and sends one hospital's reminders or exports with another's data. | 3×5 = 15 High | CTL-17, CTL-18 | 1×5 = 5 Medium | engagement, analytics |
| [TH-24](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-24) | I | Valkey keys without a tenant prefix (for example slots:doctor:42) return tenant A's cached slots, settings or limiter state to tenant B; Phase 1 integer IDs collide across tenants. | 3×4 = 12 High | CTL-18, CTL-65 | 1×4 = 4 Low | scheduling, platform |
| [TH-25](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-25) | I, T | An S3 key or temporary file path built from a user filename or client-supplied ID (../, another tenant's prefix) reads or overwrites another tenant's document, or a presigned URL is issued for an object outside the caller's tenant prefix. | 3×5 = 15 High | CTL-18, CTL-21, CTL-56 | 1×5 = 5 Medium | care, knowledge, estimates |
| [TH-26](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-26) | I | Logs, traces or support exports mix tenants: a tenant admin's activity export or a support query returns another tenant's records because the filter is applied client-side or the record has no tenant ID. | 3×4 = 12 High | CTL-14, CTL-18, CTL-58 | 1×4 = 4 Low | cross-cutting, compliance |
| [TH-33](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-33) | T, I | Object-property authorization: a client sends extra JSON fields (tenant_id, role, status, amount, verified) that bind to the model (mass assignment), or a response carries fields the role should not see (full date of birth, phone, ABHA, clinical notes) that the UI only hides. | 3×4 = 12 High | CTL-15, CTL-21 | 1×4 = 4 Low | - |
| [TH-34](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-34) | D | A user or script asks for huge pages, unbounded cross-branch slot searches, large exports or many parallel requests, and exhausts database and pooler connections that every tenant shares. | 3×4 = 12 High | CTL-02, CTL-03, CTL-21, CTL-27 | 2×3 = 6 Medium | scheduling, analytics |
| [TH-39](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-39) | T | A captured genuine webhook (a WhatsApp button reply, a Razorpay payment.captured) is replayed to repeat a booking, cancellation or confirmation. Meta retries for up to 7 days and warns that retries can duplicate notifications (Meta). | 3×4 = 12 High | CTL-24, CTL-29 | 1×4 = 4 Low | channels, payments |
| [TH-41](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-41) | I, E | Server-side request forgery: a tenant admin sets an outbound webhook or HIS base URL to http://169.254.169.254/ or an internal service; a worker fetches a FHIR Attachment.url, email link or web-chat URL; or media download code follows a URL from a payload instead of the provider's media API. | 3×5 = 15 High | CTL-04, CTL-05, CTL-31 | 1×4 = 4 Low | integration, channels |
| [TH-79](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-79) | I | Key misuse: a KMS key policy grants decrypt broadly, or per-tenant data keys are cached too long or logged. Supabase documents AES-256 at rest with no customer-managed keys (Supabase), so neither we nor a tenant can revoke database-at-rest encryption. | 2×5 = 10 High | CTL-20, CTL-39, CTL-41, CTL-66 | 1×5 = 5 Medium | cross-cutting |
| [TH-92](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-92) | Li (Linking) | The same phone number hashed with one global key links a person's visits across unrelated hospitals in the pooled database, analytics or traces. | 3×4 = 12 High | CTL-19, CTL-39, CTL-42 | 1×4 = 4 Low | analytics |

## Controls and the evidence that will prove them

| Control | Name | Type | How it is tested (evidence) | Built by |
|---|---|---|---|---|
| [CTL-01](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-01) | WAF and DDoS protection | Preventive, Detective | Replay a known-bad request set in staging; load test the rate rules; a direct-to-origin request fails; an ops-host request from an unlisted IP gets 403. | P1-S04, P3-S08, NFR-AVAIL-1 |
| [CTL-02](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-02) | Distributed rate limits per tenant and identity | Preventive | Rate-limit suite (section 13) including spoofed X-Forwarded-For and Valkey-down cases; noisy-neighbour test: tenant B's p95 stays within 10% while tenant A is throttled. | P2-S08 |
| [CTL-03](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-03) | Per-tenant quotas and plan entitlements | Preventive, Detective | Unit tests on the limiter; integration test that drives a tenant to its cap. | P2-S07, P2-S08, P6-S08, E05-S08 |
| [CTL-04](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-04) | Network segmentation and private connectivity | Preventive | IaC scan rules; quarterly external port scan; reachability tests from outside the VPC. | P1-S02, P1-S08 |
| [CTL-05](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-05) | SSRF-safe egress | Preventive | SSRF test set (section 13): metadata IP, DNS rebinding, redirects, decimal and IPv6 forms. | E04-S08 |
| [CTL-14](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-14) | Platform operator access model | Preventive, Detective | Authorization matrix includes operator roles; self-approval returns 403; test that operator access appears in the tenant's audit view; expired grant returns 401. | P3-S08, NFR-SEC-2 |
| [CTL-15](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-15) | Authorization on every endpoint, object and property | Preventive | Authorization matrix test (section 13); object-level tests in the isolation suite. | P3-S05, P2-S10, NFR-SEC-6, NFR-SEC-1 |
| [CTL-16](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-16) | FORCE RLS with a non-owner application role | Preventive | Database-level isolation tests and schema lint (section 13). | P2-S04, P2-S10, NFR-SEC-6 |
| [CTL-17](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-17) | Tenant context fails closed | Preventive | Concurrency test with two tenants on one pool; job tests with a missing or mismatched tenant. | P2-S02, P2-S03, P2-S09, NFR-SEC-6 |
| [CTL-18](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-18) | Tenant-namespaced keys in every store | Preventive | Per-store cases in the isolation suite (section 13); static lint in CI. | P2-S10, NFR-SEC-6 |
| [CTL-19](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-19) | Tenant-safe analytics | Preventive | Analytics cases in the isolation suite (section 13). | E22-S01, E22-S11, NFR-SEC-6 |
| [CTL-20](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-20) | Dedicated (silo) tenant option | Preventive | Isolation suite runs against a silo tenant; routing tests. | P2-S11 |
| [CTL-21](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-21) | Input validation on every boundary | Preventive | Schema unit tests; fuzzing (section 13); the P7-S10 build checks. | P7-S10 |
| [CTL-24](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-24) | Idempotency, concurrency and integrity constraints | Preventive | Phase 1 parallel-booking tests; idempotency replay tests. | E19-S02, P4-S04 |
| [CTL-27](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-27) | Error handling and dependency resilience | Preventive, Corrective | Handler unit tests; fault-injection tests in staging (section 13). | P4-S05, NFR-AVAIL-4 |
| [CTL-28](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-28) | Inbound webhook signature verification | Preventive | Webhook signature tests (section 13). | P4-S04, E19-S03, NFR-PERF-5 |
| [CTL-29](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-29) | Replay window and idempotent webhook inbox | Preventive | Replay and duplicate cases (section 13). | P4-S04, E19-S03, NFR-PERF-5 |
| [CTL-31](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-31) | Signed outbound webhooks | Preventive | Contract tests; SSRF cases (section 13). | E04-S08 |
| [CTL-39](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-39) | Field-level envelope encryption and per-tenant blind indexes | Preventive | Unit tests; database-dump inspection; cross-tenant index test. | E07-S03, NFR-SEC-3 |
| [CTL-41](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-41) | Key management | Preventive, Detective | IaC review; alert test. | P1-S09, P2-S11, NFR-SEC-3 |
| [CTL-42](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-42) | Residency and data minimisation | Preventive, Detective | Data-flow review per epic (section 11); quarterly register review. | E02-S10, NFR-PRIV-1 |
| [CTL-56](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-56) | Document access by authorization and OTP | Preventive, Detective | S3 cases in the isolation suite (section 13); OTP-bypass tests. | P8-S05, E15-S04, E15-S06, E15-S07, E15-S08 |
| [CTL-58](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-58) | Security logging, retention and time | Detective | Log-scan test in CI and staging; retention configuration check. | P5-S01, P5-S02, P5-S07, NFR-PRIV-2, NFR-PRIV-8, NFR-OBS-1 |
| [CTL-65](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-65) | Review gates and threat-model upkeep | Preventive | Branch-protection export; review records. | P7-S04 |
| [CTL-66](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-66) | Least-privilege IAM and account separation | Preventive, Detective | IaC policy tests; Access Analyzer has no open findings. | P1-S01 |

## Standards mapping

- **OWASP Top 10:2025 (section 6):** A01:2025 Broken Access Control (TH-20, TH-21, TH-22, TH-23, TH-24, TH-25, TH-26, TH-41); A04:2025 Cryptographic Failures (TH-79, TH-92); A08:2025 Software or Data Integrity Failures (TH-39); A09:2025 Security Logging and Alerting Failures (TH-26); A10:2025 Mishandling of Exceptional Conditions (TH-02, TH-22)
- **OWASP API Security Top 10 2023 (section 7):** API1:2023 Broken Object Level Authorization (TH-20, TH-25); API3:2023 Broken Object Property Level Authorization (TH-33); API4:2023 Unrestricted Resource Consumption (TH-34); API7:2023 Server Side Request Forgery (TH-41)
- **OWASP LLM Top 10 2025 (section 8.2):** none mapped in the Security Architecture
- **OWASP Agentic Top 10 2026 (section 8.3):** none mapped in the Security Architecture
- **ASVS 5.0.0 chapters, through the controls below (section 9.2):** V1 Encoding and Sanitization (CTL-21); V2 Validation and Business Logic (CTL-21, CTL-24); V4 API and Web Service (CTL-27, CTL-28, CTL-29); V5 File Handling (CTL-56); V6 Authentication (CTL-14); V8 Authorization (CTL-14, CTL-15, CTL-16, CTL-17); V11 Cryptography (CTL-28, CTL-39, CTL-41); V12 Secure Communication (CTL-04); V14 Data Protection (CTL-39, CTL-42); V15 Secure Coding and Architecture (CTL-17, CTL-24, CTL-65); V16 Security Logging and Error Handling (CTL-27, CTL-58)

## Gaps and open items

- STRIDE categories with no catalogue threat in this context: R Repudiation. Confirm at the next design review that none applies, or add a TH row.

## Review log

| Date | Epic or trigger | Reviewer (role) | Change | Design-review record |
|---|---|---|---|---|
| 2026-12-15 | Seed (P7-S04-T01) | Security engineer | Seeded from Security Architecture sections 3 to 9; gaps listed above | n/a |
