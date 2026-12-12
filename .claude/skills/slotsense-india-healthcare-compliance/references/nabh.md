# NABH Hospital Accreditation Standards, 6th edition (effective January 2025)

Source: https://portal.nabh.co/images/Standards/NABH%20Hospital%20Accreditation%20Standard%206th%20Edition%20January%202025.pdf
(read via `research_notes/Hospital chain SaaS phase 2 features/compliance_interop_platform.md` and
`patient_identity_verification.md`). NABH sets the standard; it does not set numeric turnaround times
where noted below. Do not invent them: make them tenant settings.

| Clause | Text or requirement | SlotSense feature and rule |
|---|---|---|
| COP.1.b | "uniform process for identification of patients and uses at least two identifiers" | F7: confirm name + full date of birth at booking and check-in; print both on the token |
| AAC.2.b | "A unique identification number is generated at the end of the registration" | F7, F8: one UHID per patient per tenant; duplicate guard with human merge |
| AAC.2.a | 6th edition interpretation adds "General Consent" | Consent capture at registration (E02, E07) |
| IMS.3.a | Unique identifier for the medical record | Map to HIS UHID (F4) |
| IMS.5 | "confidentiality, integrity and security of records, data and information"; disclosure "as authorised by the patient and / or as required by law"; consistent handling of record-access requests | Role-based access, audit, rights requests (E02) |
| IMS.6 / IMS.6.a | "availability of current and relevant documents ... and provides for retention"; "an effective process for document control" | F21 knowledge hub: only current approved versions retrievable |
| Controlled documents | Available at the point of use at all times; obsolete documents removed; changes by authorised signatory; name, purpose, creation, approval and review dates, signatories, document number, a "Control Box" with code, issue date, next revision date and Issue No./Version No. | F21 document metadata and approval workflow |
| IMS.1.e | Contingency plan for continuity of information | DR runbook, downtime procedures |
| PRE.6 | "Patients and families have a right to information on expected costs" | F20 cost estimates (from SQL tariffs, never AI) |
| PRE.7 | "a mechanism to capture patient's feedback and to redress complaints"; PRE.7.c is a CORE element; PRE.7.e requires a "defined time frame" with no number set | F18: complaint SLA is a tenant setting; escalation and closure audit |
| PRE.8 | "a system for effective communication with patients and / or families" | Multilingual messaging (F3, F10) |

## Quality KPIs (PSQ.3c)

| KPI | Definition | Data SlotSense needs |
|---|---|---|
| KPI 22, waiting time for outpatient consultation | Sum of waiting minutes ÷ total outpatients, monthly, no sampling. Appointment patients: clock starts at the **scheduled appointment time** and stops when the **consultant** (not a junior doctor or resident) begins assessment; 0 if seen early. Walk-ins: clock starts on arrival at the OPD (may differ from registration time) | Appointment time, arrival time, consultant-start timestamp (from HIS or doctor desk), visit type |
| KPI 23, waiting time for diagnostics | Outpatients only, lab and imaging, same appointment rule | Diagnostic appointment and start timestamps |
| KPI 24, time taken for discharge | As defined by NABH | Discharge request and completion timestamps (F20) |

Rules for F13 and F22:
- Implement the formula exactly; unit-test the early-arrival zero rule, walk-ins, the consultant-start
  rule and month boundaries in the hospital's time zone (store UTC, compute in tenant time zone).
- Show the data completeness rate next to the KPI; never impute missing consultant-start times silently.
- Exports for the quality team are audited.
