# Backlog format

The Phase 2 backlog was produced as three JSON parts (`phase 2/source/backlog/part-a.json`: personas,
NFRs, P1-P8, E01, E02, E05; `part-b.json`: E03, E04, E06-E12; `part-c.json`: E13-E22), whose format is in
`phase 2/source/backlog/SCHEMA.md`, and rendered by `phase 2/source/render_backlog.py` into
`phase 2/SlotSense-AI-Phase-2-Product-Backlog.html`. When you change the backlog, edit the JSON if it is
still in the repo and re-render; otherwise edit the HTML in the same structure. Keep these field names.
Never renumber an existing ID; retire an item by marking it "Withdrawn" with the reason. Validate JSON with
`python -c "import json,sys; json.load(open(sys.argv[1],encoding='utf-8'))" <file>`.

## ID scheme (design brief, binding)

| Item | Format | Example |
|---|---|---|
| Feature | `F1`-`F22` (BRD numbering) | F7 |
| Feature epic | `E01`-`E22`, one to one with features | E07 = F7 |
| Platform epic | `P1`-`P8` | P2 Multi-tenancy core |
| Story | `<epic>-S<nn>` | E07-S03, P2-S01 |
| Acceptance criterion | `<story>-AC<n>` | E07-S03-AC2 |
| Task (tracker) | `<story>-T<nn> [LAYER]` | E07-S03-T02 [BE] |
| NFR | `NFR-<AREA>-<n>`, areas PERF AVAIL SCAL SEC PRIV OBS COST A11Y I18N AI | NFR-PERF-1 |
| Decision | `ADR-201`+ (new from ADR-230) | ADR-204 |
| Release | R0 Foundation, R1 Clinic plan GA, R2 Hospital plan GA, R3 Hospital chain plan GA | R1 |

Platform epics: P1 Cloud foundation and delivery pipeline; P2 Multi-tenancy core; P3 Staff identity and
access; P4 Async and messaging backbone; P5 Observability, SLOs and operations; P6 AI platform and LLMOps;
P7 Security assurance and certification readiness; P8 Patient web app foundation.

## Epic fields

| Field | Content |
|---|---|
| `id`, `feature` | `E07`, `F7` (P-epics have no feature) |
| `title` | The BRD feature name |
| `group` | BRD group: SaaS platform foundations; Patient identity; Access and front office; Care after the consultation; Money, knowledge and insight |
| `goal` | One or two sentences: outcome for users and the business |
| `pain` | The evidenced pain with the BRD figure, if any |
| `in_scope`, `out_of_scope` | Bullet lists; out of scope names kept-out items that are tempting here |
| `plans` | Which plans include it (BRD plan table) |
| `metered` | What usage is counted, or "Nothing" |
| `tenant_settings` | What each hospital configures |
| `release`, `priority` | R0-R3; Must / Should / Could within the release |
| `depends_on` | Other epics (`P2`, `E06`) |
| `compliance` | Clauses with source names (for example "NABH 6th ed. COP.1.b (two identifiers)") |
| `nfrs` | NFR IDs |
| `success_metrics` | Measurable outcomes with a target and how they are measured |
| `risks` | Product, regulatory and delivery risks |
| `stories` | 4 to 12 |

## Story fields

| Field | Content |
|---|---|
| `id`, `title` | `E07-S01`; imperative title |
| `as_a`, `i_want`, `so_that` | Persona name exactly as in [personas.md](personas.md); the need; the benefit with its rule or pain |
| `priority`, `release` | Must / Should / Could; R0-R3 |
| `points` | Fibonacci 1, 2, 3, 5, 8, 13; split anything larger |
| `layers` | Subset of `BE FE DB AI INT OPS SEC QA DOC` |
| `depends_on` | Story IDs |
| `plan_gate` | "All plans", or the plans that include it |
| `acceptance` | 3 to 7 `{given, when, then}` with concrete values |
| `notes` | Evidence, edge cases, `Not verified:` statements |

Text conventions: plain text; code, table names, env vars and API paths in backticks; a sentence starting
`Not verified:` is shown as a warning.

## From story to tasks (what the tracker expects)

Every story produces: build tasks per listed layer; one `QA` task automating its criteria; a `SEC` review
task when it touches identity, money, personal data, files, webhooks or AI; a `DOC` task when it changes an
API, a runbook or `.env.example`. Task estimates are 1, 2, 3, 4, 6, 8, 12 or 16 hours. Owner agents:
slotsense-solution-architect, -product-owner, -backend-engineer, -database-engineer, -ai-engineer,
-integration-engineer, -frontend-engineer, -ui-designer, -security-engineer,
-healthcare-compliance-analyst, -devops-engineer, -qa-engineer. Write the story so these tasks fall out
of it without guessing.

## Phase 1 stories

Phase 1 stories use a different format (`E1-S1` .. `E7-S6`, "Must (P0)", in
`docs/tracking/user-story-tracker.md`). Do not mix the schemes: a Phase 2 story that changes Phase 1
behaviour names the Phase 1 story in its notes.
