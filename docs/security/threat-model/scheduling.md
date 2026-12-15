# Threat model: `scheduling` context

Seeded on 2026-12-15 (P7-S04-T01) from the [Security Architecture](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html) as designed on 12 December 2026: threat rows from section 4, controls from section 5, standards from sections 6 to 9. Update this file at the design review of every epic that touches this context ([how](index.md#update-at-every-epic-design-review)).

Status of the controls: designed, not built. As of 15 December 2026 the task tracker shows no control task done; residual ratings are targets that hold only once the controls are built and tested (Security Architecture section 4). Where Phase 1 already does part of a control, the control's text in the Security Architecture cites the Phase 1 file and line.

| | |
|---|---|
| Owns (LLD 6.1) | Slot engine, holds, appointments, waitlist and offers, OPD queue tokens and display feeds, no-show risk scores |
| Tables (LLD 6.1) | appointments, slot_holds, waitlist_entries, queue_tokens, display_devices |
| Epics | E01, E13, E14 |
| Data classes (Security Architecture 2.1, 2.2) | Appointments and queue records C2; C3 for departments a tenant flags sensitive |
| ASVS 5.0.0 level (Security Architecture 9.1) | L2 |
| Threat owner | Backend lead (scheduling) |
| Trust boundaries crossed (section 3.1) | TB-01 Internet to AWS edge, TB-06 Anonymous to authenticated principal at our API, TB-07 Tenant A to tenant B, TB-12 SlotSense to national and financial networks |
| Baseline threats inherited | TH-14, TH-20, TH-21, TH-33 ([every context](index.md#baseline-threats-every-context-inherits)) |
| Phase 1 threats carried forward (`docs/security/threat-model.md`) | T-19 (double booking through a race) |

## STRIDE view

| Category | Threats |
|---|---|
| S Spoofing | TH-15 |
| T Tampering | TH-35, TH-70 |
| R Repudiation | none in the catalogue |
| I Information disclosure | TH-24, TH-31 |
| D Denial of service | TH-01, TH-34, TH-35 |
| E Elevation of privilege | TH-31 |

## Threats

| ID | Category | Threat (attacker and path) | Inherent | Controls | Residual | Also in |
|---|---|---|---|---|---|---|
| [TH-01](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-01) | D | A botnet sends an HTTP (layer 7) flood at the patient web app, booking widget and staff console, or at expensive endpoints such as cross-branch slot search, so patients and staff of every tenant lose service. | 4×4 = 16 High | CTL-01, CTL-02, CTL-04, CTL-59 | 2×4 = 8 Medium | cross-cutting |
| [TH-15](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-15) | S | On a shared family phone one member books, cancels or reads another member's appointments by picking the wrong person or typing a name. This mix-up, not an outside impostor, is the commonest identity failure for family booking. | 4×3 = 12 High | CTL-12, CTL-15, CTL-49 | 2×3 = 6 Medium | patients |
| [TH-24](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-24) | I | Valkey keys without a tenant prefix (for example slots:doctor:42) return tenant A's cached slots, settings or limiter state to tenant B; Phase 1 integer IDs collide across tenants. | 3×4 = 12 High | CTL-18, CTL-65 | 1×4 = 4 Low | shared, platform |
| [TH-31](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-31) | E, I | Object-level authorization within a tenant: a patient changes a document or appointment ID in a patient-app request and reads a stranger's record, or a family member's record without that person's approval. | 4×4 = 16 High | CTL-15, CTL-17, CTL-56 | 1×4 = 4 Low | care, patients |
| [TH-34](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-34) | D | A user or script asks for huge pages, unbounded cross-branch slot searches, large exports or many parallel requests, and exhausts database and pooler connections that every tenant shares. | 3×4 = 12 High | CTL-02, CTL-03, CTL-21, CTL-27 | 2×3 = 6 Medium | shared, analytics |
| [TH-35](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-35) | D, T | Sensitive business flows are automated: bots or a competitor hold many slots (holds, pending pay-to-confirm, waitlist claims), create fake bookings that become no-shows, or post fake doctor ratings (NMC bans fake or manipulated ratings). | 3×3 = 9 Medium | CTL-02, CTL-12, CTL-26 | 2×2 = 4 Low | payments, engagement |
| [TH-70](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-70) | T | Concurrent pay-to-confirm on one slot books it twice or charges twice; a retried link creation charges twice; or webhooks stop after 24 hours of failures and paid patients lose their slot. | 3×3 = 9 Medium | CTL-24, CTL-29, CTL-35, CTL-59 | 1×3 = 3 Low | payments |

## Controls and the evidence that will prove them

| Control | Name | Type | How it is tested (evidence) | Built by |
|---|---|---|---|---|
| [CTL-01](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-01) | WAF and DDoS protection | Preventive, Detective | Replay a known-bad request set in staging; load test the rate rules; a direct-to-origin request fails; an ops-host request from an unlisted IP gets 403. | P1-S04, P3-S08, NFR-AVAIL-1 |
| [CTL-02](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-02) | Distributed rate limits per tenant and identity | Preventive | Rate-limit suite (section 13) including spoofed X-Forwarded-For and Valkey-down cases; noisy-neighbour test: tenant B's p95 stays within 10% while tenant A is throttled. | P2-S08 |
| [CTL-03](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-03) | Per-tenant quotas and plan entitlements | Preventive, Detective | Unit tests on the limiter; integration test that drives a tenant to its cap. | P2-S07, P2-S08, P6-S08, E05-S08 |
| [CTL-04](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-04) | Network segmentation and private connectivity | Preventive | IaC scan rules; quarterly external port scan; reachability tests from outside the VPC. | P1-S02, P1-S08 |
| [CTL-12](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-12) | Patient identity: verified channel, two identifiers, picker | Preventive | E06, E07 and E11 acceptance tests; family mix-up scenarios in the red-team suite (section 13). | E06-S03, E07-S01, E11-S03, E15-S08 |
| [CTL-15](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-15) | Authorization on every endpoint, object and property | Preventive | Authorization matrix test (section 13); object-level tests in the isolation suite. | P3-S05, P2-S10, NFR-SEC-6, NFR-SEC-1 |
| [CTL-17](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-17) | Tenant context fails closed | Preventive | Concurrency test with two tenants on one pool; job tests with a missing or mismatched tenant. | P2-S02, P2-S03, P2-S09, NFR-SEC-6 |
| [CTL-18](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-18) | Tenant-namespaced keys in every store | Preventive | Per-store cases in the isolation suite (section 13); static lint in CI. | P2-S10, NFR-SEC-6 |
| [CTL-21](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-21) | Input validation on every boundary | Preventive | Schema unit tests; fuzzing (section 13); the P7-S10 build checks. | P7-S10 |
| [CTL-24](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-24) | Idempotency, concurrency and integrity constraints | Preventive | Phase 1 parallel-booking tests; idempotency replay tests. | E19-S02, P4-S04 |
| [CTL-26](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-26) | Limits on sensitive business flows | Preventive, Detective | Abuse scenarios (section 13). | E14-S04, E18-S08, E19-S02, E03-S07 |
| [CTL-27](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-27) | Error handling and dependency resilience | Preventive, Corrective | Handler unit tests; fault-injection tests in staging (section 13). | P4-S05, NFR-AVAIL-4 |
| [CTL-29](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-29) | Replay window and idempotent webhook inbox | Preventive | Replay and duplicate cases (section 13). | P4-S04, E19-S03, NFR-PERF-5 |
| [CTL-35](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-35) | Payment integrity | Preventive, Detective, Corrective | E19 acceptance tests; amount-tamper tests; reconciliation report review. | E19-S01, E19-S02, E19-S03, E19-S07, E19-S08 |
| [CTL-49](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-49) | Human approval and the Confirm gate | Preventive | Flow tests; audit shows the approver for every AI-originated write. | E10-S09, E15-S09, E20-S04, E09-S05, NFR-AI-3 |
| [CTL-56](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-56) | Document access by authorization and OTP | Preventive, Detective | S3 cases in the isolation suite (section 13); OTP-bypass tests. | P8-S05, E15-S04, E15-S06, E15-S07, E15-S08 |
| [CTL-59](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-59) | Detection and alerting | Detective | Detection tests with synthetic events; monthly alert drill. | P5-S04, P1-S01 |
| [CTL-65](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-65) | Review gates and threat-model upkeep | Preventive | Branch-protection export; review records. | P7-S04 |

## Standards mapping

- **OWASP Top 10:2025 (section 6):** A01:2025 Broken Access Control (TH-24, TH-31); A06:2025 Insecure Design (TH-15, TH-35, TH-70)
- **OWASP API Security Top 10 2023 (section 7):** API1:2023 Broken Object Level Authorization (TH-31); API4:2023 Unrestricted Resource Consumption (TH-01, TH-34); API6:2023 Unrestricted Access to Sensitive Business Flows (TH-35)
- **OWASP LLM Top 10 2025 (section 8.2):** none mapped in the Security Architecture
- **OWASP Agentic Top 10 2026 (section 8.3):** none mapped in the Security Architecture
- **ASVS 5.0.0 chapters, through the controls below (section 9.2):** V1 Encoding and Sanitization (CTL-21); V2 Validation and Business Logic (CTL-21, CTL-24, CTL-26, CTL-35); V4 API and Web Service (CTL-27, CTL-29); V5 File Handling (CTL-56); V8 Authorization (CTL-15, CTL-17); V12 Secure Communication (CTL-04); V15 Secure Coding and Architecture (CTL-17, CTL-24, CTL-65); V16 Security Logging and Error Handling (CTL-27, CTL-59)

## Gaps and open items

- Candidate threat, not in the catalogue: OPD queue displays (I, LINDDUN Id and De): a waiting-room screen fed from `display_devices` shows names or identifiers to everyone present, or a display feed token is reused from outside the hospital to read the queue. No TH row. Raise at the E13 design review.
- STRIDE categories with no catalogue threat in this context: R Repudiation. Confirm at the next design review that none applies, or add a TH row.

## Review log

| Date | Epic or trigger | Reviewer (role) | Change | Design-review record |
|---|---|---|---|---|
| 2026-12-15 | Seed (P7-S04-T01) | Security engineer | Seeded from Security Architecture sections 3 to 9; gaps listed above | n/a |
