# Threat model: `care` context

Seeded on 2026-12-15 (P7-S04-T01) from the [Security Architecture](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html) as designed on 12 December 2026: threat rows from section 4, controls from section 5, standards from sections 6 to 9. Update this file at the design review of every epic that touches this context ([how](index.md#update-at-every-epic-design-review)).

Status of the controls: designed, not built. As of 15 December 2026 the task tracker shows no control task done; residual ratings are targets that hold only once the controls are built and tested (Security Architecture section 4). Where Phase 1 already does part of a control, the control's text in the Security Architecture cites the Phase 1 file and line.

| | |
|---|---|
| Owns (LLD 6.1) | Prescriptions and templates, reports and release holds, document delivery, teleconsults, follow-up and discharge journeys, warning-sign flags |
| Tables (LLD 6.1) | prescriptions, reports, document_deliveries, teleconsults, journeys, journey_steps |
| Epics | E15, E16, E17 |
| Data classes (Security Architecture 2.1, 2.2) | Sensitive health data C3 (prescriptions, reports, consult notes) |
| ASVS 5.0.0 level (Security Architecture 9.1) | L2 |
| Threat owner | Backend lead (care) |
| Trust boundaries crossed (section 3.1) | TB-04 Public telephony and WebRTC to LiveKit, TB-06 Anonymous to authenticated principal at our API, TB-07 Tenant A to tenant B, TB-10 Model output to code |
| Baseline threats inherited | TH-14, TH-20, TH-21, TH-33 ([every context](index.md#baseline-threats-every-context-inherits)) |
| Phase 1 threats carried forward (`docs/security/threat-model.md`) | none |

## STRIDE view

| Category | Threats |
|---|---|
| S Spoofing | TH-106 |
| T Tampering | TH-25, TH-73 |
| R Repudiation | none in the catalogue |
| I Information disclosure | TH-25, TH-31, TH-74, TH-75, TH-106 |
| D Denial of service | none in the catalogue |
| E Elevation of privilege | TH-31, TH-73 |
| LINDDUN and safety | De Detecting: TH-95; Nc Non-compliance: TH-53; Safety Patient safety: TH-53, TH-75 |

## Threats

| ID | Category | Threat (attacker and path) | Inherent | Controls | Residual | Also in |
|---|---|---|---|---|---|---|
| [TH-25](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-25) | I, T | An S3 key or temporary file path built from a user filename or client-supplied ID (../, another tenant's prefix) reads or overwrites another tenant's document, or a presigned URL is issued for an object outside the caller's tenant prefix. | 3×5 = 15 High | CTL-18, CTL-21, CTL-56 | 1×5 = 5 Medium | shared, knowledge, estimates |
| [TH-31](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-31) | E, I | Object-level authorization within a tenant: a patient changes a document or appointment ID in a patient-app request and reads a stranger's record, or a family member's record without that person's approval. | 4×4 = 16 High | CTL-15, CTL-17, CTL-56 | 1×4 = 4 Low | scheduling, patients |
| [TH-53](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-53) | Safety, Nc · LLM09 | The assistant gives diagnosis or dosage advice, or an AI-drafted prescription or discharge instruction reaches a patient without a doctor's or nurse's sign-off. Telemedicine Practice Guidelines 5.4 bar AI platforms from counselling or prescribing (TPG 2020). | 3×5 = 15 High | CTL-47, CTL-49, CTL-51 | 1×5 = 5 Medium | assistant |
| [TH-73](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-73) | T, E | A patient uploads an infected or crafted PDF or image (policy card, outside report), or staff upload an SOP with a malicious macro; a staff PC is infected on download, or a parser bug in the document worker gives code execution. | 3×4 = 12 High | CTL-55, CTL-61, CTL-62 | 2×3 = 6 Medium | estimates, knowledge |
| [TH-74](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-74) | I | A report or prescription link is forwarded to a family WhatsApp group or recorded in a proxy log and stays valid for days. | 4×4 = 16 High | CTL-13, CTL-37, CTL-56 | 2×3 = 6 Medium | - |
| [TH-75](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-75) | I, Safety | Report access without the OTP: the S3 object URL is guessable, the API returns the file without checking the OTP session, the OTP is checked only in the browser, or a sensitive result (for example HIV or malignancy) is sent before the doctor releases it. | 3×5 = 15 High | CTL-13, CTL-15, CTL-56 | 1×5 = 5 Medium | - |
| [TH-95](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-95) | De (Detecting) | A reminder, survey or SMS on a shared family phone reveals that a person has an appointment in a sensitive department (psychiatry, IVF, HIV clinic). | 4×4 = 16 High | CTL-12, CTL-37 | 2×3 = 6 Medium | engagement |
| [TH-106](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-106) | I, S | A video-consult join link is forwarded or seen on a shared phone, and a stranger joins the consultation or sees the waiting room; or a consult is recorded without the patient's agreement. | 3×4 = 12 High | CTL-13, CTL-37, CTL-74 | 1×4 = 4 Low | - |

## Controls and the evidence that will prove them

| Control | Name | Type | How it is tested (evidence) | Built by |
|---|---|---|---|---|
| [CTL-12](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-12) | Patient identity: verified channel, two identifiers, picker | Preventive | E06, E07 and E11 acceptance tests; family mix-up scenarios in the red-team suite (section 13). | E06-S03, E07-S01, E11-S03, E15-S08 |
| [CTL-13](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-13) | OTP service controls | Preventive, Detective | Brute-force test asserts the invalidation and the 15-minute block; send-cap test; log scan for OTP values. | P8-S03, E11-S03, E15-S04, E03-S07, NFR-PRIV-8 |
| [CTL-15](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-15) | Authorization on every endpoint, object and property | Preventive | Authorization matrix test (section 13); object-level tests in the isolation suite. | P3-S05, P2-S10, NFR-SEC-6, NFR-SEC-1 |
| [CTL-17](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-17) | Tenant context fails closed | Preventive | Concurrency test with two tenants on one pool; job tests with a missing or mismatched tenant. | P2-S02, P2-S03, P2-S09, NFR-SEC-6 |
| [CTL-18](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-18) | Tenant-namespaced keys in every store | Preventive | Per-store cases in the isolation suite (section 13); static lint in CI. | P2-S10, NFR-SEC-6 |
| [CTL-21](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-21) | Input validation on every boundary | Preventive | Schema unit tests; fuzzing (section 13); the P7-S10 build checks. | P7-S10 |
| [CTL-37](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-37) | Patient message hygiene | Preventive | Template lint (no clinical fields in sensitive templates); E2E checks. | E15-S04, E15-S06 |
| [CTL-47](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-47) | Deterministic guard nodes around every LLM call | Preventive, Detective | Unit tests; 38-scenario suite plus the red-team suite (section 13). | E10-S02, E11-S04, NFR-AI-2 |
| [CTL-49](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-49) | Human approval and the Confirm gate | Preventive | Flow tests; audit shows the approver for every AI-originated write. | E10-S09, E15-S09, E20-S04, E09-S05, NFR-AI-3 |
| [CTL-51](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-51) | Prompt and model governance with evaluation gates | Preventive, Detective | Gate results stored per release. | P6-S05, P6-S06, E10-S10, NFR-AI-1 |
| [CTL-55](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-55) | Upload pipeline with malware scanning and isolated parsing | Preventive, Detective | EICAR test file blocked; parser-isolation test. | E05-S02, E08-S05, E20-S03, E21-S01 |
| [CTL-56](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-56) | Document access by authorization and OTP | Preventive, Detective | S3 cases in the isolation suite (section 13); OTP-bypass tests. | P8-S05, E15-S04, E15-S06, E15-S07, E15-S08 |
| [CTL-61](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-61) | Security scanners in CI (tools Proposed) | Preventive, Detective | Pipeline evidence per build. | P7-S01, P7-S03, NFR-SEC-4 |
| [CTL-62](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-62) | SBOM, signed images and deploy by digest | Preventive, Detective | Staging test: an unsigned image is refused. | P7-S02, NFR-SEC-4 |
| [CTL-74](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-74) | Video consultation access | Preventive, Detective | E16 acceptance tests; a forwarded link without the OTP cannot join; a token for room A fails in room B. | P8-S06, E16-S03, E16-S04, E16-S06 |

## Standards mapping

- **OWASP Top 10:2025 (section 6):** A01:2025 Broken Access Control (TH-25, TH-31, TH-75)
- **OWASP API Security Top 10 2023 (section 7):** API1:2023 Broken Object Level Authorization (TH-25, TH-31, TH-75)
- **OWASP LLM Top 10 2025 (section 8.2):** LLM09:2025 Misinformation (TH-53)
- **OWASP Agentic Top 10 2026 (section 8.3):** none mapped in the Security Architecture
- **ASVS 5.0.0 chapters, through the controls below (section 9.2):** V1 Encoding and Sanitization (CTL-21); V2 Validation and Business Logic (CTL-21); V5 File Handling (CTL-55, CTL-56); V6 Authentication (CTL-13); V8 Authorization (CTL-15, CTL-17); V9 Self-contained Tokens (CTL-74); V11 Cryptography (CTL-13); V13 Configuration (CTL-61); V15 Secure Coding and Architecture (CTL-17); V17 WebRTC (CTL-74)

## Gaps and open items

- Candidate threat, not in the catalogue: Prescription signed by someone other than the doctor (S, R) at an unattended session. CTL-10 step-up (E15-S02-AC2) answers it, but the only TH row is the generic TH-12. Raise at the E15 design review.
- STRIDE categories with no catalogue threat in this context: R Repudiation, D Denial of service. Confirm at the next design review that none applies, or add a TH row.

## Review log

| Date | Epic or trigger | Reviewer (role) | Change | Design-review record |
|---|---|---|---|---|
| 2026-12-15 | Seed (P7-S04-T01) | Security engineer | Seeded from Security Architecture sections 3 to 9; gaps listed above | n/a |
