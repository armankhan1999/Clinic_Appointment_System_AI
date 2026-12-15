# Incident response process

How SlotSense AI declares, runs, communicates and reviews an incident: the severity matrix, the incident commander,
the incident channel, the status-page rule and the blameless review (P5-S06). Security and privacy incidents follow
this process and add the legal clocks in [Security and breach clocks](#security-and-breach-clocks); the full security
plan with the CERT-In report template is `docs/security/incident-response-plan.md` (P7-S09-T01, not written yet).

Sources: [P5-S06](../../phase%202/SlotSense-AI-Phase-2-Product-Backlog.html#P5-S06) (the criteria win on behaviour),
[NFR-AVAIL-3](../../phase%202/SlotSense-AI-Phase-2-Product-Backlog.html#NFR-AVAIL-3),
[NFR-OBS-3](../../phase%202/SlotSense-AI-Phase-2-Product-Backlog.html#NFR-OBS-3),
[P5-S04](../../phase%202/SlotSense-AI-Phase-2-Product-Backlog.html#P5-S04), and the
[Security Architecture section 12](../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html#s12-h). Values marked
Proposed are not yet agreed by the user. Status: draft for the engineering lead's review (P5-S06-T01 is done when the
engineering lead has reviewed it).

## What runs today and what waits for the cloud

Phase 2 is being built locally (user decision of 15 December 2026): there are no AWS accounts, no CloudWatch alarms,
no paging tool, no status page and no real tenants yet.

| Step | Today (local) | When the designed tooling exists |
|---|---|---|
| Declare, set severity, name a commander, open a channel, keep the timeline | Yes, by hand with the [record template](#incident-record-template) | Ops console incident record with severity, commander, channel link and declared time (P5-S06-T02) |
| Page on-call | No paging tool; call or message the on-call engineer directly (`<ONCALL_CONTACT>`) | Alerts route through SNS to the paging tool, primary then secondary after 10 minutes (P5-S04-T03; tool not decided) |
| Status page updates | No status page; write the updates into the record so the timing can be checked | Hosted status page outside our platform (P5-S08, R1); reminders at 10 and every 30 minutes for Sev 1 (P5-S06-T02) |
| Possible-breach flag and 6-hour clock | Record the time noticed in the incident record; the security lead runs the clock by hand | `incident.possible_breach_flagged` event (P5-S06-T03), breach console with timers (E02-S08, R1) |
| Evidence preservation | Copy local logs (`logs\*.log`) and note their SHA-256 before changing anything | Restricted Object Lock forensics bucket (P7-S09-T02), CloudTrail and CloudWatch exports (Security Architecture 12.7) |
| Review within 5 working days, actions with owners and due dates | Yes, by hand with the [review template](#review-template) | Review created from the template and one tracked issue per action; overdue reviews flagged (P5-S06-T04) |

## Severity matrix

Declare the severity from the operational impact (P5-S06-AC1). A security or privacy flag can only raise it.

| Severity | Definition (P5-S06-AC1) | Security and privacy examples (Security Architecture 12.2) | First response | Resolution | Status page |
|---|---|---|---|---|---|
| Sev 1 | Patient channels or staff console down for any tenant | Confirmed personal-data breach; active intrusion; data of more than one tenant exposed; ransomware; leaked production secret with evidence of use | Within 15 minutes (Proposed, NFR-AVAIL-3) | Within 4 hours (NFR-AVAIL-3) | Within 10 minutes of declaring, then every 30 minutes until resolved (P5-S06-AC2) |
| Sev 2 | A major feature down or degraded for many tenants | Suspected breach under investigation; one tenant's data exposed to another; leaked secret without evidence of use; prompt injection that disclosed personal data | Within 30 minutes, 24x7 (Proposed, Security Architecture 12.2) | No target set | Within 10 minutes of confirming the incident (Proposed, NFR-OBS-3); each update states when the next one is due |
| Sev 3 | Minor or single-tenant degradation | Blocked attack with no data access; a guard-node miss with no disclosure; a critical finding not yet exploited | Next business day (Proposed, Security Architecture 12.2) | A security finding is fixed by its deadline (Security Architecture 11.12; [register](../security/vulnerability-register.md)); otherwise no target set | Not required; never name a tenant on the public page |
| Sev 4 | Cosmetic | Informational security finding | Backlog | Backlog | Not required |

Rules:

- Any suspected personal-data breach or cross-tenant exposure is at least Sev 2 and is flagged as a possible breach
  (Security Architecture 12.2; P5-S06-AC3). The commander raises it to Sev 1 when the breach is confirmed or more
  than one tenant is affected.
- When unsure between two levels, declare the higher one and lower it later; record why in the timeline
  (Proposed).
- A hospital's Sev 1 support ticket pages on-call and opens an incident if patient channels are affected (E05-S11-AC2).
  The ticket keeps its own response and resolution targets shown to the hospital (E05-S11-AC1: Sev 2 response
  2 hours and resolution 1 working day, Sev 3 1 and 5 working days, Sev 4 2 working days and the next release; all
  Proposed except the Sev 1 resolution); once an incident is declared, the incident targets above also apply.

## Roles

From Security Architecture 12.1. One person can hold several roles in a small team, but during a Sev 1 the commander does
not also do the hands-on fix (Proposed).

| Role | Who | Does |
|---|---|---|
| Incident commander | SlotSense on-call engineering lead | Declares the incident, sets severity, opens the channel, runs the timeline and hands over explicitly (Security Architecture 12.1); also keeps the status-page clock and decides when the incident is resolved (Proposed) |
| Security lead | SlotSense security engineer on call | Decides whether it is a security incident; leads containment and forensics; decides and files the CERT-In report for our platform; is the CERT-In point of contact |
| Privacy lead | SlotSense DPO or responsible person | Decides whether personal data is involved; opens the breach record; notifies each affected hospital and prepares the facts it needs |
| Account owner | SlotSense customer success | Single contact for each affected hospital; keeps its DPO and chain admin updated |
| Communications | SlotSense operations | Status page and customer updates; nothing with personal data (Security Architecture 12.1, ADR-228) and no tenant names or internal hostnames on the status page (Security Architecture 12.9, HLD 12.5) |
| Hospital DPO, chain admin, IT admin | The tenant's named contacts (E02-S01) | Act on the hospital side (IdP accounts, devices, staff, HIS); the DPO decides and files the Board intimation and patient notices and decides on the hospital's own CERT-In report |

Commander handover (Proposed): say in the channel "I am handing incident command to `<name>`", the new commander confirms, and
the timeline records the time. Without the confirmation the old commander still holds command.

## Running an incident

1. **Detect.** An alert, a synthetic check, a support ticket, a hospital, a patient report or a vendor notice. Record
   the time it was first noticed.
2. **Declare.** The on-call engineer declares the incident and is commander until handover. Declaring sets four
   things at once (P5-S06-AC1): severity, commander, channel and the declared time, which starts the incident clock.
3. **Open the channel.** One private channel per incident in `<CHAT_TOOL>` (tool not decided), named
   `inc-<yyyymmdd>-<short-slug>` (Proposed). Members: the responders and the roles above. Write tenant IDs, ticket IDs
   and request IDs, never patient names, full phone numbers (last 4 digits at most, NFR-PRIV-8), message text,
   OTPs, tokens or secrets.
4. **Page and escalate.** Sev 1 pages the primary on-call; the secondary is paged if there is no acknowledgement
   within 10 minutes (P5-S04-AC3). The on-call engineer pulls in the security lead for any security signal of Sev 2
   or above (Security Architecture 12.3).
5. **Flag a possible breach** as soon as personal data may be involved: record the time SlotSense noticed it, which
   starts the 6-hour CERT-In clock (P5-S06-AC3, E02-S08). See the next section.
6. **Preserve evidence before changing anything** when forensics may be needed: copy the relevant logs and
   snapshots with their hashes first (P7-S09-AC2, Security Architecture 12.7).
7. **Mitigate.** Use the runbook for the alert (`docs/operations/runbooks/alerts/`, P5-S04-T05, not written yet; until
   then [`runbook.md`](runbook.md)) and the containment playbooks in Security Architecture 12.8. Prefer stopping the
   harm (feature switch, tenant kill switch, session revocation, rollback) over a root-cause fix during the incident.
8. **Update the status page** on the rule in the matrix. Each update gives the component, the impact, the start time
   and when the next update is due (Security Architecture 12.9).
9. **Resolve** when patient and staff impact has ended and the mitigation holds. Post a final status update. Record
   the resolved time.
10. **Review** within 5 working days of resolution ([review](#blameless-review)).

Vendor escalation: Supabase's support targets an initial response within 24 hours for urgent issues on the Team plan
and 1 hour on Enterprise (Security Architecture 12.3, citing the Supabase SLA page); our current plan is
`<SUPABASE_PLAN>`.

## Security and breach clocks

These clocks start at the time SlotSense noticed the event, not at declaration (Security Architecture 12.4). The
security lead owns them; the full procedure and templates belong to the security incident plan (P7-S09-T01).

| Clock | Who acts | Deadline | Source |
|---|---|---|---|
| CERT-In report | SlotSense, for incidents on our platform (each hospital reports its own systems) | Within 6 hours of noticing or being told | CERT-In Directions of 28 April 2022, direction (ii): https://www.cert-in.org.in/PDF/CERT-In_Directions_70B_28.04.2022.pdf |
| Notice to each affected hospital | SlotSense (processor) | Within 6 hours of our noticing (Proposed; a data processing agreement term) | NFR-PRIV-4, E02-S08 |
| Board intimation and patient notices | The hospital (data fiduciary), with our facts | Without delay; detailed Board report within 72 hours | DPDP Rules 2025, Rule 7; in force from 13 May 2027 (Rules G.S.R. 846(E)) |

CERT-In contact details as listed in the Directions (read on 12 December 2026, `slotsense-india-healthcare-compliance`
skill, `references/cert-in.md`): incident@cert-in.org.in, phone 1800-11-4949, fax 1800-11-6969. Check them against the
Directions page before filing. The current CERT-In report form is Not verified (Security Architecture OI-07).
Whether a processor's awareness starts the hospital's 72-hour clock is Not verified (OI-06); we start all clocks at
our time of noticing.

Until the breach console ships (E02-S08, R1), the security lead keeps the 6-hour clock by hand from the incident
record: a check at 4 hours and at 5 hours after the time noticed (the alert points of E02-S08-AC2).

## Incident record template

Until the ops console holds incident records (P5-S06-T02), keep one record per incident in
`<INCIDENT_RECORD_LOCATION>` (owner's decision): a location readable only by the people who run incidents. Incident
records can hold sensitive facts, so if they go in this private repository, every collaborator can read them.

```text
Incident:            INC-<yyyymmdd>-<n>
Title:               <component and symptom, no personal data>
Severity:            Sev <1-4>   (changes: <time UTC> Sev x -> Sev y, reason)
Commander:           <name>      (handovers: <time UTC> to <name>)
Channel:             <link>
First noticed:       <time UTC>  (by: alert / synthetic check / ticket / hospital / vendor)
Declared:            <time UTC>  (incident clock starts)
Possible breach:     no | yes, time noticed <time UTC> (CERT-In clock starts)
Tenants affected:    <tenant IDs or "all">; components: <list>
Status-page updates: <time UTC> <summary>   (one line per update)
Timeline:            <time UTC> <what happened or was done, by whom>
Resolved:            <time UTC>
Review due:          <date, 5 working days after resolution>
```

All times in UTC with the zone written (CERT-In FAQ Q40 allows UTC when the zone is recorded; Security Architecture
CTL-58).

## Blameless review

Every declared incident gets a review within 5 working days of resolution (P5-S06-AC4). Blameless means the review
asks how the system and process let the failure happen, not who to blame; people describe what they saw and did
without fear of sanction, so the timeline is complete.

Working days follow `<WORKING_CALENDAR>` (SlotSense's working days and holiday list; to be set by the engineering
lead).

### Review template

```text
Incident and severity:   INC-<yyyymmdd>-<n>, Sev <n>
Summary:                 <two or three sentences, no personal data>
Impact:                  <tenants, components, duration, patients or staff affected (counts only)>
Timeline (UTC):          <first noticed, declared, key actions, status updates, resolved>
Cause:                   <technical and process causes>
Contributing factors:    <what made it worse or slower to find>
What went well:          <keep doing>
Targets:                 first response <met/missed>, resolution <met/missed>, status-page updates <met/missed>
Actions:                 <action> | owner <role or name> | due <date> | tracking link
Regression test added:   <isolation case, authorization-matrix row, webhook case, red-team scenario or other>
Threat model updated:    <docs/security/threat-model/<context>.md files changed, or "no change" with the reason>
Findings registered:     <vulnerability register IDs, if any>
Hospitals informed:      <tenant IDs and date of the written summary>
Reviewers:               <engineering lead, commander, security lead if a security flag was set>
```

Every action has an owner and a due date (P5-S06-AC4). A security review also updates the affected threat-model
files ([index](../security/threat-model/index.md)) and adds a regression test (Security Architecture 12.10); a
vulnerability found during the incident goes into the [vulnerability register](../security/vulnerability-register.md).
Affected hospitals get a written summary.

## Contacts

Fill in before the first on-call rota. Personal contact details are not kept in the repository, where git history
keeps them after people change roles; this table points to where they live.

| Role | Where the current contact is kept |
|---|---|
| On-call rota (primary and secondary) | `<ONCALL_CONTACT>` |
| Engineering lead | `<ENGINEERING_LEAD_CONTACT>` |
| Security lead and CERT-In point of contact | `<SECURITY_LEAD_CONTACT>` |
| Privacy lead (SlotSense DPO) | `<PRIVACY_LEAD_CONTACT>` |
| Each hospital's DPO, chain admin and IT admin | Tenant privacy contacts in the console (E02-S01) |
| Supabase support | `<SUPABASE_SUPPORT_ROUTE>` |

## Open items

- Severity names: the HLD (12.4) uses P1 to P3 (Proposed) and places "suspected breach" at P1; the backlog's Sev 1 to
  Sev 4 (P5-S06-AC1) are used here, with a suspected breach at Sev 2 or above (Security Architecture 12.2).
- Sev 2 first response: 30 minutes for incidents (Security Architecture 12.2) and 2 hours for Sev 2 support tickets
  (E05-S11-AC1), both Proposed.
- NFR-AVAIL-3 does not say whether the 4-hour resolution runs from the first alert or from the declaration; the record
  keeps both times until the engineering lead decides.
- Not decided: the chat tool, the paging tool (P5-S04), the status-page service (HLD 12.5), the incident record
  location and the working calendar.
