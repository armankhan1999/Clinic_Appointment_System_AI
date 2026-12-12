# Personas

Names are fixed by the design brief (section 9); use them exactly in `as_a`. The feature column comes
from the BRD's "Main users" column (F-table in `phase 2/Hospital chain SaaS phase 2 features.md`); rows
marked "brief" come from the design brief only. Needs and channels for each persona are in the Product
Backlog's persona section; this list does not invent them.

| Persona | Features where the BRD names this user |
|---|---|
| Patient | F1, F2, F3, F8, F9, F10, F11, F13, F14, F15, F16, F17, F18, F19 |
| Caregiver (account holder booking for family) | F6 (caregivers), F20 (families) |
| Front-desk executive | F6, F7, F13, F14 |
| Registration desk | F8 |
| Call-centre agent | F1 (call centre), F10 (contact centre), F12 |
| Call-centre supervisor | F12 (supervisors) |
| Doctor | F13, F15, F16, F17 |
| Nurse | F17 |
| Lab and radiology staff | F15 |
| Cashier | F19 |
| Finance manager | F5 (hospital admins and finance), F19 |
| TPA desk executive | F20 |
| Quality and NABH coordinator | F18 (quality team), F21, F22 |
| Data protection officer (DPO) | F2 |
| Branch admin | F2, F5 (admins) |
| Chain admin | F1 (chain admins), F2, F5 |
| Chain leadership (COO, CFO) | F22 |
| Hospital IT and integration admin | F4 |
| SlotSense operations (support and billing) | F5 (our operations team) |
| SlotSense implementation engineer | F4 (our implementation team) |
| Platform operator (SlotSense engineer with audited break-glass access) | brief: P3 just-in-time, audited access |

Notes:
- F7 also names "medical records" staff; use Registration desk or Front-desk executive unless the backlog
  adds a persona (that change needs the user's agreement).
- F21 names "all staff": use the specific persona the story serves.
- Patients never get staff accounts (ADR-207): their identity comes from the verified channel plus OTP for
  sensitive actions plus two identifiers.
- Operator personas (SlotSense operations, implementation engineer, platform operator) act across tenants
  only through audited, scoped access; every story for them has an audit criterion visible to the tenant.
