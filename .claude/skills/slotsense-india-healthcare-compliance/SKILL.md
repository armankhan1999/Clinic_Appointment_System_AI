---
name: slotsense-india-healthcare-compliance
description: Indian law, regulation and accreditation rules that shape SlotSense AI features - DPDP Act 2023 and DPDP Rules 2025 (notice, consent, children, breach, retention, rights, fiduciary vs processor), CERT-In Directions 2022, Aadhaar Act limits, ABDM (ABHA, Scan and Share, HIP/HRP certification), NABH 6th edition (two identifiers, complaints, document control, KPI 22), NMC ethical advertising 2026, Telemedicine Practice Guidelines 2020, IRDAI cashless timelines, RBI payment aggregator scope, TRAI TCCCPR for automated calls, Meta WhatsApp terms and the GST/TDS questions for a chartered accountant. Use when writing or reviewing stories, designs or code for consent, patient records, identity, messaging, calls, payments, insurance, doctor profiles, AI features or minors. It informs; it is not legal advice.
when_to_use: '"DPDP", "consent", "privacy notice", "data principal", "breach", "retention", "erasure", "minor", "child", "Aadhaar", "ABHA", "ABDM", "NABH", "KPI 22", "NMC", "telemedicine", "prescription", "IRDAI", "cashless", "TRAI", "DLT", "A2P", "WhatsApp policy", "GST", "TDS", "CERT-In", "compliance review"'
---

# India healthcare compliance for SlotSense AI

SlotSense sells to Indian hospitals. Each hospital is the **data fiduciary** for its patients; SlotSense is
its **data processor** for patient data and a fiduciary for its own customer, staff-account and billing
data (an inference from DPDP Act s.8; see [references/dpdp.md](references/dpdp.md)). Under s.8(1) the
hospital stays liable for what SlotSense does, so hospitals will buy only what lets them prove compliance.

This skill gives facts with their sources and the product rules that follow. It is not legal advice:
anything marked Not verified, and every interpretation that changes money or liability, goes to the user
for counsel or a chartered accountant.

Phase 2 documents in `phase 2/`: `SlotSense-AI-Phase-2-Product-Backlog.html` (E02 privacy centre, the
`compliance` line of every epic, NFR-PRIV-1..8; link as `#E02-S08` or `#NFR-PRIV-4`),
`SlotSense-AI-Phase-2-Security-Architecture.html` (India controls CTL-42 residency, CTL-43 retention and
erasure, CTL-44 consent and children, CTL-45 prohibited data, CTL-72 vendors and sub-processors),
`SlotSense-AI-Phase-2-HLD.html` (ADR-228 residency), `SlotSense-AI-Phase-2-LLD.html` (section 5, data
lifecycle), `SlotSense-AI-Phase-2-Task-Tracker.html` and `index.html`. The backlog's acceptance criteria
win on behaviour.

## Fiduciary vs processor: who does what for patient data

The split is an inference from DPDP Act s.8 (the Act puts no direct duties on processors), not quoted
text; the data processing agreement (DPA) with each hospital fixes it. Sources in
[references/dpdp.md](references/dpdp.md).

| Duty | Hospital (data fiduciary) | SlotSense (processor; product features) |
|---|---|---|
| Notice and consent (s.5, s.6, Rule 3) | Decides purposes, approves notice text, holds consent | Notice versions per tenant and language, append-only consent ledger, one-step withdrawal (E02-S01..S03) |
| Safeguards (s.8(1), s.8(5), Rule 6) | Accountable, including for SlotSense's processing | Safeguards required by the DPA (Rule 6(1)(f)): encryption, access control, logs, backups |
| Breach (s.8(6), Rule 7) | Notifies the Board (without delay; detail within 72 hours) and each patient | Detects, contains, tells the hospital at once with the Rule 7 fields and patient lists; 6-hour CERT-In report for incidents it notices; the DPA says who files what (E02-S08, NFR-PRIV-4) |
| Retention and erasure (s.8(7), Rule 8) | Sets retention per record type; decides erasure; legal holds | Erases every copy on instruction (s.8(7)(b)) with a certificate; keeps processing logs at least one year (Rule 8(3), Illustration Case 2) (E02-S05..S07) |
| Rights and grievances (ss.11-14, Rules 9, 14) | Publishes its response period (at most 90 days) and answers | Rights desk with timers, identity check, nomination, DPO contact in every reply (E02-S04, NFR-PRIV-3) |
| DPO or contact (s.8(9)) | Appoints and publishes | Shows it in notices and replies (E02-S01) |
| Children and wards (s.9, Rules 10, 11) | Obtains verifiable parental consent where needed | `minor` from date of birth; non-care processing off for minors without consent; guardian links |
| Transfers and sub-processors (Rule 15) | Accountable | Data and logs in India (ADR-228); sub-processor register and DPA in the console (E02-S10, CTL-72) |
| SlotSense's own customer, staff-account and SaaS billing data | n/a | SlotSense is the fiduciary: its own notice, rights and breach duties |

## Dates that drive the roadmap

| Date | What | Source |
|---|---|---|
| 13 Nov 2025 | DPDP Rules notified (G.S.R. 846(E)); definitions and Board rules in force | MeitY Rules PDF |
| 13 Nov 2026 | Rule 4 (Consent Managers) in force | same |
| **13 May 2027** | Rules 3, 5-16, 22, 23 in force: notice, safeguards, breach, retention, children, rights, cross-border | same; R1 must be DPDP-ready before it |
| 28 Apr 2022 (in force) | CERT-In: 6-hour incident reports, 180-day logs, NTP | CERT-In Directions |
| 1 Jan 2025 (in force) | NABH hospital standards, 6th edition | NABH PDF |
| 6 Oct 2026 (in force) | NMC Guidelines on Ethical Advertising and Public Communication | Medical Dialogues copy |
| 18 Sep 2026 (in force) | TRAI TCCCPR Third Amendment: automated calls are A2P and must be pre-declared | TRAI |
| about 26 May 2027 | 1601 onboarding deadline for hospitals with turnover of ₹500 crore or more (180 days from 27 Nov 2026; research calculation) | TRAI Direction |
| 31 Dec 2026 | Every hospital's WhatsApp account billed in INR, or delivery stops 1 Jan 2027 | Meta pricing page |
| 1 Apr 2027 | `text-embedding-005` (only India-committed embedding model) retires | Google model versions |

A proposal to shorten the DPDP 18-month timeline is Not verified (law-firm commentary only); plan for
13 May 2027 and re-check the Gazette before each release.

## Product rules (non-negotiable)

1. **Notice before consent, itemised, per purpose, per tenant** (Rule 3, Act s.5). Withdrawal as easy as
   giving consent, from the same channel. Consent records are versioned and audited.
2. **Minimum data.** Collect only what the feature needs; say why in the story.
3. **Children (under 18) and wards.** Health services by the hospital are exempt from s.9(1) and (3)
   (Fourth Schedule Part A item 1) only "to the extent necessary for the protection of her health". Anything
   else (marketing, profiling, surveys beyond care, risk scores used for outreach) needs verifiable parental
   consent (Rule 10) or must be off for minors. Guardians of persons with disability: Rule 11.
4. **Never store or display Aadhaar numbers.** Aadhaar is a verification event, never an identifier.
   Identity rails: ABHA through ABDM (NHA performs the Aadhaar step), HIS UHID, two identifiers (NABH COP.1.b).
5. **Breach readiness.** SlotSense must detect, contain and tell the hospital fast enough for its Rule 7
   duties (Board without delay, detail within 72 hours; each patient without delay) and report to CERT-In
   within 6 hours of noticing.
6. **Logs and retention.** Keep processing logs at least one year (Rules 6(1)(e), 8(3)) and ICT logs 180
   days in India (CERT-In); erase personal data when the purpose ends or consent is withdrawn (s.8(7)),
   unless another law (medical records) requires longer. Retention periods are tenant settings, not code.
7. **Rights and grievances.** Access, correction, erasure, nomination; respond within the hospital's
   published period, not more than 90 days (Rule 14(3)); every response carries the DPO contact (Rule 9).
8. **AI stays administrative.** No counselling or prescribing by AI (Telemedicine Guidelines 5.4); AI
   content labelled (NMC 2026); a human handoff on every channel (Meta terms).
9. **Doctor profiles and reviews.** Factual directory only. No testimonials, superlatives, paid ranking,
   before/after photos or AI-generated promotion (NMC 2026). Genuine ratings: whether they may be published
   is not settled by the source read; treat as Not verified and ask.
10. **Money.** Patient money settles into the hospital's own gateway account; SlotSense never holds funds,
    which keeps it a technology provider outside the RBI payment aggregator direction.
11. **Automated calls and messages.** Each hospital is its own sender (DLT, CLIs, WhatsApp account); no
    shared caller ID pool across tenants; reminders stay non-promotional.

## References

| Topic | File |
|---|---|
| DPDP Act and Rules, roles, children, breach, retention, rights | [references/dpdp.md](references/dpdp.md) |
| CERT-In Directions | [references/cert-in.md](references/cert-in.md) |
| Aadhaar limits and ABDM integration | [references/aadhaar-abdm.md](references/aadhaar-abdm.md) |
| NABH 6th edition clauses and KPIs | [references/nabh.md](references/nabh.md) |
| NMC advertising 2026, Telemedicine Guidelines 2020 | [references/nmc-telemedicine.md](references/nmc-telemedicine.md) |
| IRDAI, RBI, Razorpay, TRAI, WhatsApp | [references/payments-insurance-telecom-whatsapp.md](references/payments-insurance-telecom-whatsapp.md) |
| GST, e-invoicing, TDS (for the chartered accountant) | [references/tax-items-for-ca.md](references/tax-items-for-ca.md) |
| Review checklists per feature type | [references/review-checklists.md](references/review-checklists.md) |

## How to work

1. Classify the feature: consent and notices, records and documents, identity, messaging and calls,
   payments and insurance, doctor-facing content, AI, minors. A feature can be several.
2. Open the checklist for each class in [references/review-checklists.md](references/review-checklists.md)
   and the topic files it points to.
3. For each rule that applies, write it as a testable acceptance criterion (Given/When/Then) or a design
   constraint, with the clause and source. Example: "Given a patient under 18, when a marketing campaign
   audience is built, then the patient is excluded (DPDP s.9(3), Rule 10)."
4. Mark every interpretation as an inference and every unread source as Not verified. Never upgrade a
   secondary source (news, law-firm blog, vendor page) to "the law says".
5. Separate who must act: the hospital (fiduciary), SlotSense (processor duties by contract, product
   features that let the hospital comply), or a third party (NHA, Meta, the telecom operator).
6. List open questions for counsel or a chartered accountant with the exact question to ask.

## Report format

```
## Compliance review: <story or feature>
Classes: <consent | records | identity | messaging | payments | doctor content | AI | minors>
| Rule (clause) | Source | Applies because | Requirement for SlotSense | Criterion or design change | Status |
Status values: Met (evidence) | Gap | Needs counsel | Not verified
Who acts: hospital / SlotSense / third party, per row
Open questions for counsel or CA: <numbered, exact questions>
```
