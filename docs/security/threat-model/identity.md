# Threat model: `identity` context

Seeded on 2026-12-15 (P7-S04-T01) from the [Security Architecture](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html) as designed on 12 December 2026: threat rows from section 4, controls from section 5, standards from sections 6 to 9. Update this file at the design review of every epic that touches this context ([how](index.md#update-at-every-epic-design-review)).

Status of the controls: designed, not built. As of 15 December 2026 the task tracker shows no control task done; residual ratings are targets that hold only once the controls are built and tested (Security Architecture section 4). Where Phase 1 already does part of a control, the control's text in the Security Architecture cites the Phase 1 file and line.

| | |
|---|---|
| Owns (LLD 6.1) | Staff sign-in through Cognito (backend as OIDC client), server-side sessions, memberships, roles and scopes, SSO connections, platform operators and access grants, patient OTP sessions |
| Tables (LLD 6.1) | staff_users, staff_sessions, memberships, roles, role_permissions, idp_connections, patient_sessions, otp_challenges, operator_access_grants |
| Epics | E01 (SSO), P3, P8 |
| Data classes (Security Architecture 2.1, 2.2) | Staff identities and access C2; session and CSRF secrets Secret; OTP codes never stored in clear |
| ASVS 5.0.0 level (Security Architecture 9.1) | L3 |
| Threat owner | Backend lead (identity) with the security lead |
| Trust boundaries crossed (section 3.1) | TB-05 Identity providers, TB-06 Anonymous to authenticated principal at our API, TB-07 Tenant A to tenant B, TB-13 SlotSense people to production |
| Baseline threats inherited | TH-14, TH-20, TH-21, TH-33 ([every context](index.md#baseline-threats-every-context-inherits)) |
| Phase 1 threats carried forward (`docs/security/threat-model.md`) | T-09 (password brute force), T-10 (session theft, CSRF), T-11 (receptionist reaches admin functions) |

## STRIDE view

| Category | Threats |
|---|---|
| S Spoofing | TH-05, TH-06, TH-07, TH-10, TH-12, TH-16, TH-17, TH-101, TH-102, TH-103 |
| T Tampering | TH-09, TH-11, TH-102 |
| R Repudiation | TH-14 |
| I Information disclosure | TH-16, TH-17, TH-18, TH-89, TH-103 |
| D Denial of service | TH-18 |
| E Elevation of privilege | TH-08, TH-09, TH-13, TH-32, TH-89 |

## Threats

| ID | Category | Threat (attacker and path) | Inherent | Controls | Residual | Also in |
|---|---|---|---|---|---|---|
| [TH-05](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-05) | S | Rate-limit evasion or mass lock-out. Phase 1 keys login limits on the last X-Forwarded-For entry only when the peer is loopback (clinic/api/deps.py:38-48) and keeps counters in one process's memory (clinic/agent/rate_limit.py:1, clinic/api/app.py:38,99). In Phase 2, /api/* reaches FastAPI through CloudFront and the ALB (LLD decision FE-01), so the peer is not loopback, so all users of a hospital share one bucket (one attacker locks everyone out), or a careless fix trusts a client-supplied header and the attacker rotates fake addresses. | 4×3 = 12 High | CTL-01, CTL-02 | 1×3 = 3 Low | shared |
| [TH-06](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-06) | S | Credential stuffing or password spraying against Cognito managed login for staff who use a local password (typically Clinic-plan tenants without single sign-on). | 4×4 = 16 High | CTL-01, CTL-07, CTL-08, CTL-59 | 2×3 = 6 Medium | - |
| [TH-07](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-07) | S | Phishing captures a chain admin's credentials at the hospital's own identity provider. Cognito Plus threat protection evaluates only local users, not SAML or OIDC sign-ins (AWS), so detection depends on the hospital IdP and on our own signals. | 3×4 = 12 High | CTL-07, CTL-10, CTL-11, CTL-59 | 3×3 = 9 Medium | - |
| [TH-08](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-08) | E | A user signed in through hospital A's IdP opens hospital B's console in the same browser and gets in, because the Cognito managed-login cookie (1 hour, fixed) gives single sign-on across every app client in a pool (AWS), or because an email-domain identifier routes the user to the wrong IdP. | 3×5 = 15 High | CTL-07, CTL-09, CTL-15, CTL-17 | 1×5 = 5 Medium | - |
| [TH-09](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-09) | T, E | A staff user calls Cognito UpdateUserAttributes with their own access token to change a custom attribute that some code trusts for tenant or role. App clients can write every attribute unless write permission is removed (AWS). | 3×5 = 15 High | CTL-08, CTL-15 | 1×5 = 5 Medium | - |
| [TH-10](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-10) | S | An access or ID token copied from a browser, log or proxy is replayed against the API after logout or deprovisioning. Revoked Cognito JWTs still pass offline signature and expiry checks (AWS). | 3×4 = 12 High | CTL-08, CTL-09, CTL-58 | 1×4 = 4 Low | - |
| [TH-11](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-11) | T | A page on another site makes a signed-in front-desk executive's browser post a cancellation, refund or settings change (cross-site request forgery). | 3×4 = 12 High | CTL-09, CTL-22 | 1×4 = 4 Low | - |
| [TH-12](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-12) | S | Someone uses a console left open on a shared front-desk PC, or malware or an XSS bug steals the session cookie, and acts as that staff member. | 4×4 = 16 High | CTL-09, CTL-10, CTL-22, CTL-59 | 3×3 = 9 Medium | - |
| [TH-13](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-13) | E | A leaver keeps access: removed from the hospital IdP but still holding a live SlotSense session (up to 12 hours), or holding a local Cognito account the hospital forgot to disable. | 4×3 = 12 High | CTL-07, CTL-09, CTL-11 | 2×3 = 6 Medium | - |
| [TH-14](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-14) | R | A staff member denies cancelling a slot, exporting data or approving a refund, and the records cannot prove who did it because of shared logins or missing audit fields. | 3×3 = 9 Medium | CTL-07, CTL-57, CTL-58 | 1×3 = 3 Low | compliance |
| [TH-16](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-16) | S, I | A new holder of a recycled mobile number, or a SIM-swap fraudster, inherits the previous owner's WhatsApp or SMS identity and sees their appointments, family profiles and report alerts. | 3×4 = 12 High | CTL-12, CTL-13, CTL-37, CTL-56 | 2×4 = 8 Medium | patients, channels |
| [TH-17](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-17) | S, I | Automated guessing of 6-digit OTPs on the patient web app or report page; or OTPs leaking into logs, analytics, Referer headers or LLM context. | 4×4 = 16 High | CTL-02, CTL-13, CTL-22, CTL-46, CTL-58 | 1×4 = 4 Low | - |
| [TH-18](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-18) | D, I | Bots trigger OTP SMS and ABHA verification OTPs in bulk (SMS pumping billed to the tenant), or use the bot to test whether a phone or ABHA number is registered at a hospital. | 4×3 = 12 High | CTL-02, CTL-03, CTL-13, CTL-34, CTL-60 | 2×2 = 4 Low | channels, patients |
| [TH-32](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-32) | E | Function-level authorization: a front-desk executive calls admin or finance endpoints directly (exports, settings, connector configuration, refunds), or a branch admin grants themselves chain-admin rights or another branch's scope. Phase 1 tests the admin guard on some routes only (docs/security/threat-model.md:40). | 3×4 = 12 High | CTL-10, CTL-15, CTL-57 | 1×4 = 4 Low | org |
| [TH-89](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-89) | I, E | A SlotSense platform operator browses patient data without a ticket, or uses a "log in as" feature to act as a hospital user. | 3×5 = 15 High | CTL-14, CTL-57, CTL-59, CTL-67 | 2×4 = 8 Medium | cross-cutting |
| [TH-101](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-101) | S | Login CSRF or code injection on the OIDC callback: an attacker makes a staff member's browser complete the attacker's sign-in, or replays a stolen authorisation code, so the victim works inside the attacker's session or the attacker gets the victim's. | 3×4 = 12 High | CTL-07, CTL-09 | 1×4 = 4 Low | - |
| [TH-102](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-102) | S, T | A look-alike site embeds a hospital's booking widget or frames the patient app to harvest OTPs, show fake prices around it, or trick patients into booking (clickjacking). | 3×3 = 9 Medium | CTL-13, CTL-22, CTL-75 | 1×3 = 3 Low | platform |
| [TH-103](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-103) | I, S | Tenant confusion on white-label patient domains: a forged Host header, an unverified custom domain or a cookie scoped to a shared parent domain makes tenant A's patient app render tenant B's branding or accept tenant B's patient session. | 3×4 = 12 High | CTL-13, CTL-17, CTL-75 | 1×4 = 4 Low | platform |

## Controls and the evidence that will prove them

| Control | Name | Type | How it is tested (evidence) | Built by |
|---|---|---|---|---|
| [CTL-01](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-01) | WAF and DDoS protection | Preventive, Detective | Replay a known-bad request set in staging; load test the rate rules; a direct-to-origin request fails; an ops-host request from an unlisted IP gets 403. | P1-S04, P3-S08, NFR-AVAIL-1 |
| [CTL-02](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-02) | Distributed rate limits per tenant and identity | Preventive | Rate-limit suite (section 13) including spoofed X-Forwarded-For and Valkey-down cases; noisy-neighbour test: tenant B's p95 stays within 10% while tenant A is throttled. | P2-S08 |
| [CTL-03](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-03) | Per-tenant quotas and plan entitlements | Preventive, Detective | Unit tests on the limiter; integration test that drives a tenant to its cap. | P2-S07, P2-S08, P6-S08, E05-S08 |
| [CTL-07](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-07) | Cognito staff sign-in with enforced MFA and per-tenant SSO | Preventive | E2E login with and without MFA; MFA report shows 0 staff without MFA; negative test: a user of tenant B's domain on tenant A's provider is refused and logged. | P3-S01, P3-S02, P3-S04, NFR-SEC-2 |
| [CTL-08](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-08) | Cognito hardening | Preventive, Detective | IaC policy test: no app client with default write-all; API test that UpdateUserAttributes on a protected attribute fails. | P3-S01 |
| [CTL-09](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-09) | Server-side staff sessions with cookie and CSRF | Preventive | Phase 1 tests carried forward (docs/security/threat-model.md:39); new tests for tenant binding and the Secure flag in staging. | P3-S01, P3-S06, P2-S02, NFR-SEC-2 |
| [CTL-10](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-10) | Step-up authentication for high-risk actions | Preventive | Authorization matrix (section 13) includes step-up cases; the CI route check; E2E for each listed action. | P3-S09, E15-S02, E21-S02 |
| [CTL-11](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-11) | Joiner, mover and leaver controls | Preventive, Detective, Corrective | Integration test that offboarding ends sessions within 60 s; dormant-account job test; review records kept as evidence. | P3-S05, P3-S07, E02-S12 |
| [CTL-12](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-12) | Patient identity: verified channel, two identifiers, picker | Preventive | E06, E07 and E11 acceptance tests; family mix-up scenarios in the red-team suite (section 13). | E06-S03, E07-S01, E11-S03, E15-S08 |
| [CTL-13](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-13) | OTP service controls | Preventive, Detective | Brute-force test asserts the invalidation and the 15-minute block; send-cap test; log scan for OTP values. | P8-S03, E11-S03, E15-S04, E03-S07, NFR-PRIV-8 |
| [CTL-14](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-14) | Platform operator access model | Preventive, Detective | Authorization matrix includes operator roles; self-approval returns 403; test that operator access appears in the tenant's audit view; expired grant returns 401. | P3-S08, NFR-SEC-2 |
| [CTL-15](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-15) | Authorization on every endpoint, object and property | Preventive | Authorization matrix test (section 13); object-level tests in the isolation suite. | P3-S05, P2-S10, NFR-SEC-6, NFR-SEC-1 |
| [CTL-17](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-17) | Tenant context fails closed | Preventive | Concurrency test with two tenants on one pool; job tests with a missing or mismatched tenant. | P2-S02, P2-S03, P2-S09, NFR-SEC-6 |
| [CTL-22](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-22) | Output encoding, CSP and security headers | Preventive | Header assertions in E2E; CSP reports in staging; DAST (section 11). | P8-S01, E03-S07, P7-S10 |
| [CTL-34](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-34) | ABDM integration controls | Preventive | Sandbox functional tests for M1; WASA (section 11). | E08-S02, E08-S04, E08-S08 |
| [CTL-37](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-37) | Patient message hygiene | Preventive | Template lint (no clinical fields in sensitive templates); E2E checks. | E15-S04, E15-S06 |
| [CTL-46](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-46) | Presidio redaction before every LLM call and trace | Preventive | Redaction corpus in English, Hindi and regional formats; leakage metric in evals. | P6-S03, E02-S11, NFR-PRIV-6 |
| [CTL-56](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-56) | Document access by authorization and OTP | Preventive, Detective | S3 cases in the isolation suite (section 13); OTP-bypass tests. | P8-S05, E15-S04, E15-S06, E15-S07, E15-S08 |
| [CTL-57](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-57) | Tamper-evident audit log | Detective, Preventive | Daily chain-verification job; tamper test. | E02-S09, P5-S07, NFR-OBS-4, NFR-OBS-5 |
| [CTL-58](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-58) | Security logging, retention and time | Detective | Log-scan test in CI and staging; retention configuration check. | P5-S01, P5-S02, P5-S07, NFR-PRIV-2, NFR-PRIV-8, NFR-OBS-1 |
| [CTL-59](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-59) | Detection and alerting | Detective | Detection tests with synthetic events; monthly alert drill. | P5-S04, P1-S01 |
| [CTL-60](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-60) | Cost and abuse anomaly monitoring | Detective, Corrective | Synthetic spike test. | E05-S07, E05-S08, P6-S07 |
| [CTL-67](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-67) | Break-glass with tenant-visible audit | Preventive, Detective, Corrective | Quarterly break-glass drill. | P3-S08 |
| [CTL-75](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-75) | Tenant domains, embeds and patient-session binding | Preventive, Detective | Cross-domain cookie test; widget embedded on an unregistered origin refuses to load and logs the attempt; unknown-host test. | P8-S02, P8-S04, E03-S07 |

## Standards mapping

- **OWASP Top 10:2025 (section 6):** A01:2025 Broken Access Control (TH-11, TH-32, TH-89, TH-103); A02:2025 Security Misconfiguration (TH-09); A04:2025 Cryptographic Failures (TH-10, TH-17); A05:2025 Injection (TH-12); A07:2025 Authentication Failures (TH-06, TH-07, TH-08, TH-10, TH-12, TH-13, TH-16, TH-17, TH-101, TH-102); A08:2025 Software or Data Integrity Failures (TH-14); A09:2025 Security Logging and Alerting Failures (TH-14, TH-89)
- **OWASP API Security Top 10 2023 (section 7):** API2:2023 Broken Authentication (TH-06, TH-10, TH-17); API4:2023 Unrestricted Resource Consumption (TH-18); API5:2023 Broken Function Level Authorization (TH-32, TH-89); API6:2023 Unrestricted Access to Sensitive Business Flows (TH-18)
- **OWASP LLM Top 10 2025 (section 8.2):** none mapped in the Security Architecture
- **OWASP Agentic Top 10 2026 (section 8.3):** none mapped in the Security Architecture
- **ASVS 5.0.0 chapters, through the controls below (section 9.2):** V1 Encoding and Sanitization (CTL-22); V3 Web Frontend Security (CTL-22, CTL-75); V5 File Handling (CTL-56); V6 Authentication (CTL-07, CTL-08, CTL-11, CTL-13, CTL-14); V7 Session Management (CTL-09, CTL-11, CTL-75); V8 Authorization (CTL-10, CTL-14, CTL-15, CTL-17, CTL-67); V9 Self-contained Tokens (CTL-08, CTL-09, CTL-34); V10 OAuth and OIDC (CTL-07, CTL-09); V11 Cryptography (CTL-13, CTL-34); V14 Data Protection (CTL-46); V15 Secure Coding and Architecture (CTL-17); V16 Security Logging and Error Handling (CTL-57, CTL-58, CTL-59)

## Gaps and open items

- None found while seeding.

## Review log

| Date | Epic or trigger | Reviewer (role) | Change | Design-review record |
|---|---|---|---|---|
| 2026-12-15 | Seed (P7-S04-T01) | Security engineer | Seeded from Security Architecture sections 3 to 9; gaps listed above | n/a |
