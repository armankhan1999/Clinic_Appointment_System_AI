# Threat model: `org` context

Seeded on 2026-12-15 (P7-S04-T01) from the [Security Architecture](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html) as designed on 12 December 2026: threat rows from section 4, controls from section 5, standards from sections 6 to 9. Update this file at the design review of every epic that touches this context ([how](index.md#update-at-every-epic-design-review)).

Status of the controls: designed, not built. As of 15 December 2026 the task tracker shows no control task done; residual ratings are targets that hold only once the controls are built and tested (Security Architecture section 4). Where Phase 1 already does part of a control, the control's text in the Security Architecture cites the Phase 1 file and line.

| | |
|---|---|
| Owns (LLD 6.1) | Organisation, branches (HFR ID), departments, doctors, rosters and leave, fee master, doctor profiles |
| Tables (LLD 6.1) | branches, departments, doctors, doctor_schedules, doctor_leaves, fee_schedules |
| Epics | E01, E09 |
| Data classes (Security Architecture 2.1, 2.2) | Directory, roster and fee data; Security Architecture 2.1 does not list these tables, so each column takes its class from the data LLD |
| ASVS 5.0.0 level (Security Architecture 9.1) | L2 |
| Threat owner | Backend lead (org) |
| Trust boundaries crossed (section 3.1) | TB-06 Anonymous to authenticated principal at our API, TB-10 Model output to code, TB-12 SlotSense to national and financial networks |
| Baseline threats inherited | TH-14, TH-20, TH-21, TH-33 ([every context](index.md#baseline-threats-every-context-inherits)) |
| Phase 1 threats carried forward (`docs/security/threat-model.md`) | none |

## STRIDE view

| Category | Threats |
|---|---|
| S Spoofing | none in the catalogue |
| T Tampering | TH-57, TH-68 |
| R Repudiation | TH-57 |
| I Information disclosure | none in the catalogue |
| D Denial of service | none in the catalogue |
| E Elevation of privilege | TH-32 |

## Threats

| ID | Category | Threat (attacker and path) | Inherent | Controls | Residual | Also in |
|---|---|---|---|---|---|---|
| [TH-32](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-32) | E | Function-level authorization: a front-desk executive calls admin or finance endpoints directly (exports, settings, connector configuration, refunds), or a branch admin grants themselves chain-admin rights or another branch's scope. Phase 1 tests the admin guard on some routes only (docs/security/threat-model.md:40). | 3×4 = 12 High | CTL-10, CTL-15, CTL-57 | 1×4 = 4 Low | identity |
| [TH-57](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-57) | R, T · ASI09 | Staff approve AI drafts (call summaries, complaint tags, policy-card fields, doctor bios) without reading them, or AI content reaches the public unlabelled, against NMC's rule that permitted AI content be labelled (Medical Dialogues report of the NMC guidelines). | 4×3 = 12 High | CTL-49, CTL-57 | 3×3 = 9 Medium | assistant, engagement, estimates |
| [TH-68](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#TH-68) | T | The amount on a payment link or order comes from the browser, a URL or the LLM, so a patient pays 1 rupee for a 1,000-rupee consultation. | 3×4 = 12 High | CTL-35, CTL-48 | 1×4 = 4 Low | payments |

## Controls and the evidence that will prove them

| Control | Name | Type | How it is tested (evidence) | Built by |
|---|---|---|---|---|
| [CTL-10](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-10) | Step-up authentication for high-risk actions | Preventive | Authorization matrix (section 13) includes step-up cases; the CI route check; E2E for each listed action. | P3-S09, E15-S02, E21-S02 |
| [CTL-15](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-15) | Authorization on every endpoint, object and property | Preventive | Authorization matrix test (section 13); object-level tests in the isolation suite. | P3-S05, P2-S10, NFR-SEC-6, NFR-SEC-1 |
| [CTL-35](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-35) | Payment integrity | Preventive, Detective, Corrective | E19 acceptance tests; amount-tamper tests; reconciliation report review. | E19-S01, E19-S02, E19-S03, E19-S07, E19-S08 |
| [CTL-48](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-48) | Tool allowlists and code-injected identity | Preventive | Injection evals PI-01 to PI-04 and the red-team suite; tool-contract unit tests. | E10-S01 |
| [CTL-49](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-49) | Human approval and the Confirm gate | Preventive | Flow tests; audit shows the approver for every AI-originated write. | E10-S09, E15-S09, E20-S04, E09-S05, NFR-AI-3 |
| [CTL-57](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#CTL-57) | Tamper-evident audit log | Detective, Preventive | Daily chain-verification job; tamper test. | E02-S09, P5-S07, NFR-OBS-4, NFR-OBS-5 |

## Standards mapping

- **OWASP Top 10:2025 (section 6):** A01:2025 Broken Access Control (TH-32); A06:2025 Insecure Design (TH-68)
- **OWASP API Security Top 10 2023 (section 7):** API5:2023 Broken Function Level Authorization (TH-32)
- **OWASP LLM Top 10 2025 (section 8.2):** LLM06:2025 Excessive Agency (TH-68)
- **OWASP Agentic Top 10 2026 (section 8.3):** ASI02:2026 Tool Misuse and Exploitation (TH-68); ASI09:2026 Human-Agent Trust Exploitation (TH-57)
- **ASVS 5.0.0 chapters, through the controls below (section 9.2):** V2 Validation and Business Logic (CTL-35); V8 Authorization (CTL-10, CTL-15); V16 Security Logging and Error Handling (CTL-57)

## Gaps and open items

- Candidate threat, not in the catalogue: Fee-master integrity (T, R): an unauthorised or mistaken change to `fee_schedules` flows into every payment intent (`create_intent(purpose, amount_from_fee_master)`, LLD 6.9) and estimate. Covered only indirectly by TH-32 (function-level authorization) and TH-14 (audit). Raise at the E01 or E09 design review.
- STRIDE categories with no catalogue threat in this context: S Spoofing, I Information disclosure, D Denial of service. Confirm at the next design review that none applies, or add a TH row.

## Review log

| Date | Epic or trigger | Reviewer (role) | Change | Design-review record |
|---|---|---|---|---|
| 2026-12-15 | Seed (P7-S04-T01) | Security engineer | Seeded from Security Architecture sections 3 to 9; gaps listed above | n/a |
