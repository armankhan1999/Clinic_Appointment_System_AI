# Release checklist

The checks every Phase 2 release passes before it ships, and the template its release notes are written from. This
file starts with the error-budget rule (P5-S03-AC3, task P5-S03-T04); other tasks add their gates to the
[gates table](#gates) as they are built. The Phase 1 release record stays in
[`../tracking/release-readiness.md`](../tracking/release-readiness.md).

Sources: [P5-S03](../../phase%202/SlotSense-AI-Phase-2-Product-Backlog.html#P5-S03) (the criteria win on behaviour),
[HLD 12.3](../../phase%202/SlotSense-AI-Phase-2-HLD.html) and the stories named in each gate. Values marked Proposed
are not yet agreed by the user.

## What runs today and what waits for the cloud

Phase 2 is being built locally (user decision of 15 December 2026): no AWS accounts, no CloudWatch SLOs, no staging
environment.

| Part | Today (local) | When the designed tooling exists |
|---|---|---|
| Release notes from the template below | Yes, by hand | Same file, checked by the release-notes lint (P5-S03-T05) |
| Error-budget figures | Not measurable: there is no SLO dashboard; write `not measurable` and leave the sign-off empty | Read from the SLO dashboard (P5-S03-T01), which shows each SLO's 30-day value and remaining budget (P5-S03-AC1) |
| Engineering lead sign-off | Yes, by hand when it applies | Same; the lint fails a draft that needs a sign-off and has none (P5-S03-T05) |
| Other gates | Each gate runs once the task named in its row is built; until then mark it `not built` | Automated as the row says |

## Error-budget rule

When a journey has used its whole error budget over the rolling 30 days, a non-urgent release needs the engineering lead's sign-off,
recorded in the release notes (P5-S03-AC3, Proposed policy).

**Journeys and objectives** (P5-S03-AC1; names from HLD 12.3):

| Journey | SLO (P5-S03-AC1) |
|---|---|
| Availability (patient channels, AI voice included, and staff console) | 99.9% |
| Staff console reads | p95 under 300 ms |
| Patient reply time | p95 under 5 s |
| Webhook intake | 99.95% of deliveries answered without a 5xx or a timeout; p99 acknowledgement under 2 s |
| Reminders | 99.5% sent within 5 minutes of their due time (Proposed) |

At 99.9%, a 30-day window allows 43.2 minutes of failure (HLD 12.3).

**Budget used up** means the SLO dashboard shows no remaining error budget for that journey over the current 30-day
window (P5-S03-AC1 shows a rolling 30-day value and remaining budget). The rule reads the same rolling 30 days as the
dashboard and the burn-rate alerts; the calendar month (NFR-AVAIL-1) is only for the SLA report and the status page
(owner's decision, 15 December 2026, decision log D-63).

**Urgent release** (Proposed; no source defines it). A release is urgent if, and only if, it does one of these, and
the release notes say which:

- fixes or mitigates an open Sev 1 or Sev 2 incident ([incident response](incident-response.md));
- fixes a critical or high security finding, or a finding past its due date
  ([vulnerability register](../security/vulnerability-register.md));
- meets a legal or regulatory deadline (for example a CERT-In or DPDP duty);
- restores the exhausted journey itself (reliability work).

Any other release is non-urgent.

**Who signs and what the sign-off records.** The engineering lead (role) signs. The sign-off states which journeys
are exhausted, why the release goes ahead anyway, and what reliability work is planned to bring the budget back. A
sign-off covers one release; the next release needs a new one while the budget is still used up.

HLD 12.3 is stricter ("When a budget is spent, feature releases to that journey stop until reliability work brings it
back"). The backlog wins on behaviour (repository `CLAUDE.md`), so this checklist follows P5-S03-AC3; the HLD line is
reported as a document disagreement to fix.

## Release notes template

Copy this into the release notes for each release, at `<RELEASE_NOTES_LOCATION>` (Proposed:
`docs/releases/<release-id>.md`; not decided). Keep personal data, tenant names and secrets out: every collaborator
reads the release notes, and secrets never go into git.

````markdown
# Release <release-id>

- Commit: <git SHA>
- Planned date (UTC): <yyyy-mm-dd>
- Release manager (role): <role>
- Scope: <task IDs and stories in this release>
- Migrations: <revision IDs, or none>; rehearsal timings on a staging copy: <numbers, or not applicable> (P2-S04-AC6)
- Rollback: <how, and the last known-good commit>

## Error budget (P5-S03-AC3)

```release-error-budget
release_id: <release-id>
budget_source: <SLO dashboard link and time read (UTC)> | not measurable
exhausted_journeys: none | <comma-separated: availability, staff-read, patient-reply, webhook-ack, reminders>
urgency: urgent | non-urgent
urgency_reason: <which urgent case applies, with the incident, finding or deadline ID> | n/a
engineering_lead_signoff: <engineering lead's GitHub handle> | n/a
signoff_time_utc: <yyyy-mm-ddThh:mmZ> | n/a
signoff_reason: <why this release goes ahead while the budget is used up> | n/a
reliability_work: <task IDs that bring the budget back> | n/a
```

Rule: if `exhausted_journeys` is not `none` and `urgency` is `non-urgent`, then `engineering_lead_signoff`,
`signoff_time_utc`, `signoff_reason` and `reliability_work` must all be filled in, or the release does not ship.

## Gates

| Gate | Result (pass / fail / accepted / n/a / not built) | Evidence link |
|---|---|---|
| <one row per gate in the gates table of docs/operations/release-checklist.md> | | |
````

Field values for `exhausted_journeys` use the short names in the template so the lint (P5-S03-T05) can read them.
The lint's exact parsing is that task's to define; this block is the contract it reads.

## Gates

Each gate names its source and the task that automates it. "Accepted" means a risk acceptance with an owner, a reason
and an expiry, recorded where the gate says.

| Gate | Blocks the release when | Source | Automated by |
|---|---|---|---|
| Error budget | A journey's budget is used up, the release is non-urgent and the engineering lead has not signed off | P5-S03-AC3 | P5-S03-T04 (this field), P5-S03-T05 (release-notes lint) |
| Scans on every pull request | A change in the release was merged while its SAST, dependency, secret, container or IaC scan showed a new critical or high finding that is neither fixed nor accepted (the scan itself fails the pull request) | NFR-SEC-4 (0 unresolved critical or high at merge), P7-S01-AC2 | P7-S01-T01, P7-S01-T02, P7-S01-T06 |
| DAST before release | A high finding is neither fixed nor formally accepted in the vulnerability register | P7-S03-AC2 | P7-S03-T02, P7-S03-T03 |
| Threats without a control | A threat in `security/threats.toml` has no evidence for any of its controls (a control that is only named or planned does not count) and no unexpired acceptance by the security lead, or is rated Critical, which cannot be accepted. Run `uv run python scripts/threat_register.py gate` in `apps/backend`: exit 0 is a pass ([guide](../security/threat-model/README.md#release-gate)) | P7-S04-AC3; Security Architecture 1.3 and 5 | P7-S04-T03 (the `gate` command), P7-S04-T05 |
| Overdue vulnerabilities (Proposed gate) | A finding is past its due date without an unexpired acceptance | No criterion requires it; proposed from NFR-SEC-4 and P7-S08 | Not assigned; P7-S08-T02 only notifies owners |
| AI evaluations | A prompt, model-routing or agent-graph change scores below the last accepted baseline (31/38, AEV-PROD-06), below 100% on emergency, medical-advice refusal or prompt-injection scenarios, or the eval job cannot reach Vertex | NFR-AI-1, P6-S06-AC2, P6-S06-AC5 | P6-S06-T01, P6-S06-T02, P6-S06-T05, P6-S06-T06 |
| Chat latency (from R1) | p95 time from message received to reply sent is 5 s or more over 3 eval runs | E10-S03-AC1 | E10-S03-T01, E10-S03-T05, E10-S03-T06, E10-S03-T08 |
| Voice emergency (from R2) | Fewer than 100% of the voice emergency eval set trigger the emergency path | E11-S04-AC5 | E11-S04-T04, E11-S04-T06 |
| Voice simulation (from R2) | Emergency cases below 100%, booking cases below 90%, or p95 reply latency 2 s or more | E11-S10-AC1 | E11-S10-T01, E11-S10-T02, E11-S10-T04, E11-S10-T05 |
| Patient matcher (from R2) | Recall drops by more than 1 point or precision by more than 2 points on the labelled set | E07-S09-AC3 | E07-S09-T02, E07-S09-T03, E07-S09-T09 |
| WASA re-test question (from R2) | A major change to ABDM-facing code since certification has no recorded answer to "is a WASA re-test needed?" | E08-S08-AC4 | E08-S08-T04, E08-S08-T05 |
| Migrations | Downgrade not rehearsed on a staging copy, or Phase 1 policies, constraints or rows not restored by it; for revision 0013, the account-holder checks of the [runbook](runbook.md#database) not met | P2-S04-AC6, E06-S01-AC1, AC2, AC5 | P2-S04-T05, P2-S04-T09, E06-S01-T06 |
| Deploy safety | Error rate during deploy 0.1% or more, or no automatic rollback within 10 minutes of failed health checks (Proposed) | NFR-AVAIL-5 (verified by deployment metrics per release and a quarterly rollback drill) | No task names NFR-AVAIL-5 in its detail yet |
| Release security sign-off | The security lead has not signed the release checklist. Before R1 the sign-off includes the written acceptance, with an expiry, of RR-10 (TH-52), the one risk that stays High with its controls in place | Security Architecture 1.5, 14.1 | Manual sign-off by the security lead |
| Security verification level | The ASVS 5.0 checklist for the release's modules has not been reviewed by the security lead (L2; L3 for identity, payments and compliance) | NFR-SEC-1 (verify: "ASVS checklist reviewed by the security lead per release") | Manual review by the security lead |

Rows marked "from R1" or "from R2" apply once that release's feature exists. The task IDs in the last column are the
tracker tasks that list the criterion in their `acs` (checked on 15 December 2026).

## Open items

- Release-notes location is not decided (`<RELEASE_NOTES_LOCATION>`).
- "Urgent release" is Proposed above and needs the engineering lead's decision. The budget window is decided:
  rolling 30 days (D-63).
- Voice and webhook intake are decided: AI voice counts under the patient channels at 99.9% (D-62), and webhook
  intake has its own 99.95% availability objective next to p99 acknowledgement under 2 s (D-64), in P5-S03-AC1.
- HLD 12.3 stops feature releases when a budget is spent; P5-S03-AC3 asks for a sign-off instead (see above).
