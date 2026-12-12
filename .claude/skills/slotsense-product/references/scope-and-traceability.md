# Scope, plans, releases, traceability and scope change

## Plans (BRD "Three plans, priced per facility")

| Plan | Includes |
|---|---|
| Clinic | F2, F3, F5, F6, F7, F9, F10 (English and Hindi), F14 (reminders and waitlist), F18 (surveys and complaints) |
| Hospital | Clinic plus F1 (departments), F4 (one standard HIS connector), F8, F10 (regional languages), F11-F13, F14 (risk scores), F15-F17, F18 (scorecards), F19-F21 |
| Hospital chain | Hospital plus F1 (multi-hospital and branch administration with SSO), F4 (full integration hub), F22; option: dedicated database and customer-managed keys |

Add-ons where the base feature exists: extra voice minutes and WhatsApp conversations, extra HIS
connectors, extra languages, embedded BI, faster support targets. Pricing is per facility per year; prices
themselves are an open business decision (BRD "Decisions needed before the first quote"): never put a price
in a story.

## Releases (design brief; plan, not dates)

| Release | Goal | Contents |
|---|---|---|
| R0 Foundation | Phase 1 runs as tenant 1 on AWS Mumbai with Supabase Mumbai, multi-tenant underneath | P1-P5, P6 core, P7 CI scanning; Phase 1 features unchanged for users |
| R1 Clinic plan GA | First paying clinics; DPDP-ready before 13 May 2027 | E02, E03, E05 core, E06, E07, E09, E10 (English and Hindi), E14 (reminders and waitlist), E18 (surveys and complaints), P8 core |
| R2 Hospital plan GA | Multispecialty hospitals | E01 (departments), E04 (one HIS connector), E08 (start ABDM certification early: 2-4 months), E10 (regional languages), E11-E13, E14 (risk scores), E15-E17, E18 (scorecards), E19-E21, P7 VAPT |
| R3 Hospital chain plan GA | Chains | E01 (multi-hospital, cross-branch search, SSO), E04 (full hub, HL7 v2), E22, dedicated database and customer-managed-key option |

Hard dates: WhatsApp INR billing per hospital account by 31 Dec 2026 (onboarding checklist); DPDP core
duties from 13 May 2027 (E02 in R1); ABDM go-live needs functional tests, a WASA audit and an NHA demo.

## Kept out of Phase 2 (BRD "Ten tempting features stay out")

| Feature | Left to | Why (BRD) |
|---|---|---|
| Full EMR and ambient AI scribe | HIS vendors, scribe partners | Only the prescription pad (F15) is in |
| GST tax invoices for patient bills | HIS | HIS is the bill of record; tax class is an accountant's decision |
| NHCX claim submission and denial management | HIS or claims vendor; later | Runs through the hospital's facility ID and HMIS endpoint |
| Drug-interaction and allergy alerts | On hold | Likely medical-device software under CDSCO guidance |
| AI symptom triage or diagnosis | Not planned | Accuracy evidence weak; medical-device risk |
| Aadhaar e-KYC; storing Aadhaar numbers | Never | AUA/KUA licence; Aadhaar Act ss.8A(4), 29 |
| Paid doctor ranking, sponsored listings, published testimonials | Never | NMC guidelines, October 2026 |
| Fetching records from other providers through ABDM (M3) | Later phase | Needs deeper HIS integration |
| Online medicine home delivery | Later | E-pharmacy rules not notified |
| International patient desk | Phase 3 | Evidence thin |

Also deferred: the Aadhaar-app offline QR or face check, commercial OCR and selfie-liveness KYC, a UHI
provider endpoint.

## NFRs (backlog, 45 items)

Areas and IDs: PERF-1..6, AVAIL-1..5, SCAL-1..3, SEC-1..6, PRIV-1..8, OBS-1..5, COST-1..3, A11Y-1..2,
I18N-1..2, AI-1..5 (all `NFR-<AREA>-<n>`, defined in `part-a.json`). Epics in part A carry their NFR
IDs in `nfrs`; for E03, E04 and E06-E22 the renderer adds them from `phase 2/source/backlog/nfr_map.json`
(`render_backlog.py:44`), so edit that map when an epic's NFRs change. Examples: NFR-PERF-1 staff reads p95
< 300 ms; NFR-PERF-3 patient chat reply p95 < 5 s (today 20.34 s); NFR-PERF-5 webhook ack p99 < 2 s;
NFR-AVAIL-1 99.9% a month; NFR-AVAIL-2 RPO <= 5 min, RTO <= 4 h; NFR-SEC-6 zero cross-tenant reads or
writes. Stories reference NFR IDs instead of restating budgets; an epic lists the NFRs it must meet.

## Open consistency items in the backlog (12 Dec 2026; remove each once settled)

| Item | Where | Needs |
|---|---|---|
| Voice p95: the simulated-call suite gates at under 2 s (E11-S10-AC1); the pilot target is at most 2.5 s mouth-to-ear (E11-S02-AC4, NFR-PERF-4) | E11-S10-AC1 | Confirm the stricter suite gate is intended, or align it |

## Traceability chain

```
F7 (BRD feature) -> E07 (epic) -> E07-S03 (story) -> E07-S03-AC2 (criterion)
   -> E07-S03-T02 [BE] (task) -> test name in the QA report -> commit on dev
```

Every criterion maps to at least one task's `acs` list and one test. A test or task without a criterion is
scope creep or a missing criterion: decide which.

## Scope change procedure

1. Write the request: who asked, the problem, the evidence (BRD, research note, customer request).
2. Check it against the BRD scope, the kept-out list, the AI rule and the compliance skill.
3. Classify: clarification within a story (edit the criterion, note it), new story in an existing epic,
   new epic (needs the user), or kept-out item (refuse and explain, unless the user decides otherwise).
4. Assess impact: plans, release, dependencies, NFRs, compliance, tasks already done.
5. Get the user's decision for anything beyond a clarification; record it in the story notes with the date.
6. Update in order: backlog first, then design documents (via their owners), then the task tracker.
7. Tell the agents whose tasks change.
