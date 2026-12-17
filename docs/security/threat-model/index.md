# Phase 2 threat model by bounded context

One STRIDE threat model per bounded context (P7-S04), seeded on 15 December 2026 from the
[Security Architecture](../../../phase%202/SlotSense-AI-Phase-2-Security-Architecture.html) (threats `TH-nn` in
section 4, controls `CTL-nn` in section 5, standards in sections 6 to 9). The contexts are the sixteen packages of
LLD 6.1 (fifteen bounded contexts plus the `shared` kernel; HLD 4.5 lists the same set). Threats that no backend
context owns (edge, network, data platforms, delivery pipeline, people) are in [cross-cutting](cross-cutting.md).

How to keep the model up to date, the mapping lists, the release gate and risk acceptance are in
[README.md](README.md).

Phase 1's model ([`../threat-model.md`](../threat-model.md), T-01 to T-23) stays as the as-built record of the
single-clinic system; each context file names the Phase 1 rows it carries forward.

## Files

| Context | File | Threats | ASVS 5.0.0 level | Threat owner (Security Architecture 1.5, 9.1) | Epics |
|---|---|---|---|---|---|
| `platform` | [platform.md](platform.md) | 8 | L2 | Backend lead (platform) | E05, P2 |
| `identity` | [identity.md](identity.md) | 18 | L3 | Backend lead (identity) with the security lead | E01 (SSO), P3, P8 |
| `org` | [org.md](org.md) | 3 | L2 | Backend lead (org) | E01, E09 |
| `patients` | [patients.md](patients.md) | 10 | L2 | Backend lead (patients) | E06, E07, E08 |
| `scheduling` | [scheduling.md](scheduling.md) | 7 | L2 | Backend lead (scheduling) | E01, E13, E14 |
| `channels` | [channels.md](channels.md) | 17 | L2 | Backend lead (channels) | E03, E11, E12 |
| `assistant` | [assistant.md](assistant.md) | 21 | L2 | AI engineering lead | E10, E11, E12, P6 |
| `knowledge` | [knowledge.md](knowledge.md) | 7 | L2 | Backend lead (knowledge) | E10, E21 |
| `care` | [care.md](care.md) | 8 | L2 | Backend lead (care) | E15, E16, E17 |
| `engagement` | [engagement.md](engagement.md) | 6 | L2 | Backend lead (engagement) | E12, E14, E18 |
| `payments` | [payments.md](payments.md) | 13 | L3 | Backend lead (payments) | E19 |
| `estimates` | [estimates.md](estimates.md) | 5 | L2 | Backend lead (estimates) | E20 |
| `integration` | [integration.md](integration.md) | 10 | L2 | Backend lead (integration) | E04 |
| `compliance` | [compliance.md](compliance.md) | 10 | L3 | Compliance product owner | E02 |
| `analytics` | [analytics.md](analytics.md) | 6 | L2 | Backend lead (analytics) | E22, E05 |
| `shared` | [shared.md](shared.md) | 15 | L3 (Proposed) for tenant context, crypto and idempotency; L2 for the rest | Backend lead with the security lead | P2, P4 |
| Cross-cutting | [cross-cutting.md](cross-cutting.md) | 24 | per component | Platform engineering lead, SRE lead, security lead, by area | P1, P5, P7 |

Owners are roles (Security Architecture 1.5). Section 1.5 names the backend lead per context for channels, integration
and payments, and for care and knowledge (files); the backend-lead owner of `platform`, `org`, `patients`,
`scheduling`, `engagement`, `estimates` and `analytics` applies that same rule to contexts 1.5 does not list
(Proposed).

Coverage: each of the 106 catalogue threats (TH-01 to TH-106) is assigned to at least one file; a threat that
crosses contexts appears in each of them ("Also in" column). The assignment is a judgement made from the threat's
asset and entry point, its epic column and the context's features in LLD 6.1; challenge it at design review.

## Baseline threats every context inherits

Every context with tables or endpoints inherits these, so they are listed once here and owned in the file named:

| Threat | Why every context has it | Owned in |
|---|---|---|
| TH-20 | Any endpoint or job can return another tenant's object by ID | [shared](shared.md) (tenant context) |
| TH-21 | Any new table can ship without FORCE RLS or with a permissive policy | [shared](shared.md) |
| TH-33 | Any request model can bind server-set fields or return fields the role must not see | [shared](shared.md) (validation standard, P7-S10) |
| TH-14 | Any business write without a complete audit row can be denied later | [identity](identity.md), [compliance](compliance.md) |

The tests that prove them are the cross-tenant isolation suite and the authorization matrix (Security Architecture
13.1, 13.2; P2-S10), which must cover every new table and route a context adds (NFR-SEC-6).

## The register

[`security/threats.toml`](../../../security/threats.toml) (P7-S04-AC2) lists all 106 threats with their owners, mapped
controls, and the tests or tracker tasks that prove the controls. The tracker task calls it `security/threats.yaml`; it is
TOML for the reason in decision D-56 (the standard library reads it, so no new dependency).

| Where | What it is the record of |
|---|---|
| Security Architecture, section 4 | Threat ids, text, ratings and control lists |
| The context files here | The STRIDE view per context, the owner of each context, gaps and the review log |
| `security/threats.toml` | The owners and the evidence of each threat. It repeats the control list so that the check can compare the two |

Check it after every change, from `apps/backend`:

```powershell
uv run python scripts/threat_register.py check
```

It exits 0 when clean, 1 when a rule is broken and 2 when a file cannot be read. It fails when a threat has no owner,
control or evidence, when the ids or control lists differ from the Security Architecture, when a cited file or test does
not exist, and when a planned task is not in the tracker. `tests/unit/test_threat_register.py` runs it on the live
register, so the backend test run fails too.

- **Owners.** A threat in one context has that context's owner. A threat in several contexts lists the owner of each. The
  nine threats in Security Architecture 14.2 have the one owner named there.
- **Evidence.** A test counts when it is in the default pytest or vitest run. Agent evaluations are run by hand until the
  evaluation gate exists (P6-S06), so they do not count yet. The check proves that a test exists, not that it passes or
  that it is the right test; that is for the reviewer.
- **Planned.** Open tracker tasks that will prove the rest. When one is done, replace it with the tests it added.
- **State.** Verified means evidence and nothing planned; partly verified means both; planned means no evidence yet. On
  15 December 2026: 0 verified, 41 partly verified, 65 planned.

Which test or task proves which threat is a judgement, like the assignment to contexts. Challenge it at design review.

## Update at every epic design review

P7-S04-AC1: when an epic reaches design review, the threat model for the affected contexts is updated and linked
from the epic. The design-review checklist
([`.claude/skills/slotsense-architecture/references/review-checklists.md`](../../../.claude/skills/slotsense-architecture/references/review-checklists.md),
section "Security and privacy") requires it. Steps:

1. List the contexts the epic touches: the contexts whose packages, tables or endpoints change (LLD 6.1), plus
   cross-cutting if it adds infrastructure, a sub-processor, a pipeline step or operator access.
2. For each context, walk STRIDE for every element that crosses a trust boundary and LINDDUN for every new flow of
   personal data (Security Architecture 11.2). Name a concrete attacker and path.
3. A new threat gets the next free id in the Security Architecture catalogue (TH-107 and up on 15 December 2026; ids
   are append-only, section 1.4), its L and I ratings, mapped controls, owner and a test or evidence reference. Add
   the row to the catalogue, to each affected context file and to the [register](#the-register) in the same change. A new
   control gets the next free `CTL` id (CTL-76 and up).
4. Changed controls: update the "How it is tested" evidence and the threat's entry in the register. Close or keep each
   candidate in "Gaps and open items".
5. Update the STRIDE view and the standards mapping of the file.
6. Add a review-log row: date, epic, reviewer roles, what changed, and the link to the epic's design-review record.
7. Link every updated context file from the epic's design-review record.
8. A threat without a control blocks the release unless the security lead accepts the risk with an expiry date
   (P7-S04-AC3; Security Architecture 11.1). The [release gate](README.md#release-gate) checks this.

Reviews also run outside epics on the triggers in Security Architecture 1.5: before each release, after every
security incident or VAPT finding (the incident review in
[`../../operations/incident-response.md`](../../operations/incident-response.md) requires it), when a provider changes a
security-relevant fact, and at least once a quarter.

## What is not settled yet

- Where an epic's design-review record lives is not defined by any Phase 2 document: backlog epics have no link
  field, and the Security Architecture (11.2) says only that the review "is linked from the epic". Until the product
  owner decides, the review-log row in each context file carries the link.
- Security Architecture 11.2 says "This document is the threat model" and that each threat row has an owner and a
  test or evidence reference, but the rows in its section 4 have neither column. The
  [register](#the-register) holds both. Until the coordinator settles which document is the record of each part, the
  split in that section applies.
