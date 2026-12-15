# Threat model: `engagement` context

Seeded on 2026-12-15 (P7-S04-T01) from the [Security Architecture](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html) as designed on 12 December 2026: threat rows from section 4, controls from section 5, standards from sections 6 to 9. Update this file at the design review of every epic that touches this context ([how](index.md#update-at-every-epic-design-review)).

Status of the controls: designed, not built. As of 15 December 2026 the task tracker shows no control task done; residual ratings are targets that hold only once the controls are built and tested (Security Architecture section 4). Where Phase 1 already does part of a control, the control's text in the Security Architecture cites the Phase 1 file and line.

| | |
|---|---|
| Owns (LLD 6.1) | Reminder policies and sends, surveys, complaints and CAPA, enquiries, referrals and referral partners |
| Tables (LLD 6.1) | reminders, surveys, survey_responses, complaints, capa_actions, enquiries, referrals, referral_partners |
| Epics | E12, E14, E18 |
| Data classes (Security Architecture 2.1, 2.2) | Contact and appointment data C2; referral letters C3 (Security Architecture 2.1); complaint text Not classified in 2.1 |
| ASVS 5.0.0 level (Security Architecture 9.1) | L2 |
| Threat owner | Backend lead (engagement) |
| Trust boundaries crossed (section 3.1) | TB-07 Tenant A to tenant B, TB-10 Model output to code |
| Baseline threats inherited | TH-14, TH-20, TH-21, TH-33 ([every context](index.md#baseline-threats-every-context-inherits)) |
| Phase 1 threats carried forward (`docs/security/threat-model.md`) | none |

## STRIDE view

| Category | Threats |
|---|---|
| S Spoofing | none in the catalogue |
| T Tampering | TH-35, TH-57 |
| R Repudiation | TH-57 |
| I Information disclosure | TH-23 |
| D Denial of service | TH-35, TH-62 |
| E Elevation of privilege | none in the catalogue |
| LINDDUN and safety | De Detecting: TH-95; Nc Non-compliance: TH-62, TH-98 |

## Threats

| ID | Category | Threat (attacker and path) | Inherent | Controls | Residual | Also in |
|---|---|---|---|---|---|---|
| [TH-23](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-23) | I | A worker or scheduler job runs for tenant B under tenant A's context (tenant ID missing from the SQS envelope, or a loop over all tenants inside one transaction) and sends one hospital's reminders or exports with another's data. | 3×5 = 15 High | CTL-17, CTL-18 | 1×5 = 5 Medium | shared, analytics |
| [TH-35](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-35) | D, T | Sensitive business flows are automated: bots or a competitor hold many slots (holds, pending pay-to-confirm, waitlist claims), create fake bookings that become no-shows, or post fake doctor ratings (NMC bans fake or manipulated ratings). | 3×3 = 9 Medium | CTL-02, CTL-12, CTL-26 | 2×2 = 4 Low | scheduling, payments |
| [TH-57](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-57) | R, T · ASI09 | Staff approve AI drafts (call summaries, complaint tags, policy-card fields, doctor bios) without reading them, or AI content reaches the public unlabelled, against NMC's rule that permitted AI content be labelled (Medical Dialogues report of the NMC guidelines). | 4×3 = 12 High | CTL-49, CTL-57 | 3×3 = 9 Medium | assistant, estimates, org |
| [TH-62](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-62) | Nc, D | Outbound reminder calls go out from undeclared numbers, or from numbers shared across tenants so one tenant's complaints get every tenant's numbers barred. The TCCCPR Third Amendment of 18 Sep 2026 (TRAI; read from the PDF text for the voice research notes) defines an A2P call as one initiated by an application, including pre-recorded or artificial voice; every sender must declare A2P use and its CLI ranges to its operator, recorded on DLT, or the call is treated as unsolicited commercial communication; and when an intermediary's CLIs carry it, action is taken against the intermediary's telecom resources (Plivo's guide agrees: Plivo). The date the declaration duty took effect (60 days after Gazette publication) is Not verified, because the Gazette date was not seen. | 3×3 = 9 Medium | CTL-36, CTL-72 | 2×3 = 6 Medium | channels |
| [TH-95](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-95) | De (Detecting) | A reminder, survey or SMS on a shared family phone reveals that a person has an appointment in a sensitive department (psychiatry, IVF, HIV clinic). | 4×4 = 16 High | CTL-12, CTL-37 | 2×3 = 6 Medium | care |
| [TH-98](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-98) | Nc (Non-compliance) | Minors' data feeds marketing messages or the no-show model beyond the health-services exemption (DPDP Fourth Schedule); or logs and personal data are kept less than the one-year minimum (Rules 6(1)(e), 8(3)), or forever. | 3×4 = 12 High | CTL-43, CTL-44, CTL-58 | 2×3 = 6 Medium | compliance |

## Controls and the evidence that will prove them

| Control | Name | Type | How it is tested (evidence) | Built by |
|---|---|---|---|---|
| [CTL-02](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-02) | Distributed rate limits per tenant and identity | Preventive | Rate-limit suite (section 13) including spoofed X-Forwarded-For and Valkey-down cases; noisy-neighbour test: tenant B's p95 stays within 10% while tenant A is throttled. | P2-S08 |
| [CTL-12](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-12) | Patient identity: verified channel, two identifiers, picker | Preventive | E06, E07 and E11 acceptance tests; family mix-up scenarios in the red-team suite (section 13). | E06-S03, E07-S01, E11-S03, E15-S08 |
| [CTL-17](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-17) | Tenant context fails closed | Preventive | Concurrency test with two tenants on one pool; job tests with a missing or mismatched tenant. | P2-S02, P2-S03, P2-S09, NFR-SEC-6 |
| [CTL-18](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-18) | Tenant-namespaced keys in every store | Preventive | Per-store cases in the isolation suite (section 13); static lint in CI. | P2-S10, NFR-SEC-6 |
| [CTL-26](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-26) | Limits on sensitive business flows | Preventive, Detective | Abuse scenarios (section 13). | E14-S04, E18-S08, E19-S02, E03-S07 |
| [CTL-36](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-36) | Voice channel controls | Preventive, Detective | Voice scripts in the red-team suite and the voice emergency eval set (section 13); SIP exposure scan. | E11-S01, E11-S03, E11-S04, E11-S07, E11-S08, E12-S03 |
| [CTL-37](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-37) | Patient message hygiene | Preventive | Template lint (no clinical fields in sensitive templates); E2E checks. | E15-S04, E15-S06 |
| [CTL-43](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-43) | Retention and erasure engine | Corrective, Preventive | Erasure E2E test asserting absence in each store; restore drill confirms backups age out. | E02-S05, E02-S06, E02-S07, NFR-PRIV-5 |
| [CTL-44](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-44) | Consent ledger, notices and children | Preventive | E02 acceptance tests; counsel review of notices. | E02-S01, E02-S02, E02-S03, E02-S04, E06-S07, NFR-PRIV-3 |
| [CTL-49](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-49) | Human approval and the Confirm gate | Preventive | Flow tests; audit shows the approver for every AI-originated write. | E10-S09, E15-S09, E20-S04, E09-S05, NFR-AI-3 |
| [CTL-57](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-57) | Tamper-evident audit log | Detective, Preventive | Daily chain-verification job; tamper test. | E02-S09, P5-S07, NFR-OBS-4, NFR-OBS-5 |
| [CTL-58](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-58) | Security logging, retention and time | Detective | Log-scan test in CI and staging; retention configuration check. | P5-S01, P5-S02, P5-S07, NFR-PRIV-2, NFR-PRIV-8, NFR-OBS-1 |
| [CTL-72](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-72) | Vendor and sub-processor management | Preventive | Register review; contract checklist. | E02-S10 |

## Standards mapping

- **OWASP Top 10:2025 (section 6):** A01:2025 Broken Access Control (TH-23); A06:2025 Insecure Design (TH-35)
- **OWASP API Security Top 10 2023 (section 7):** API6:2023 Unrestricted Access to Sensitive Business Flows (TH-35)
- **OWASP LLM Top 10 2025 (section 8.2):** none mapped in the Security Architecture
- **OWASP Agentic Top 10 2026 (section 8.3):** ASI09:2026 Human-Agent Trust Exploitation (TH-57)
- **ASVS 5.0.0 chapters, through the controls below (section 9.2):** V2 Validation and Business Logic (CTL-26); V8 Authorization (CTL-17); V14 Data Protection (CTL-43, CTL-44); V15 Secure Coding and Architecture (CTL-17); V16 Security Logging and Error Handling (CTL-57, CTL-58); V17 WebRTC (CTL-36)

## Gaps and open items

- Candidate threat, not in the catalogue: Referral partners (I, LINDDUN DD): patient data sent to external referral partners beyond what the referral needs. No TH row; confirm the data flow at the E18 design review.
- STRIDE categories with no catalogue threat in this context: S Spoofing, E Elevation of privilege. Confirm at the next design review that none applies, or add a TH row.

## Review log

| Date | Epic or trigger | Reviewer (role) | Change | Design-review record |
|---|---|---|---|---|
| 2026-12-15 | Seed (P7-S04-T01) | Security engineer | Seeded from Security Architecture sections 3 to 9; gaps listed above | n/a |
