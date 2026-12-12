---
name: slotsense-delivery
description: How every SlotSense AI engineering agent works a Phase 2 task end to end - find the task in the task tracker, read its story and acceptance criteria, restate goal and impact, work test-first inside the HLD/LLD, run every check and a live verification, update the tracker row and change log, commit on dev, and report with evidence. Use for ANY build, fix, migration, infrastructure or documentation task in this repo, and before marking any task done or blocked.
when_to_use: '"next task", "work on E07-S03-T02", "implement this story", "pick up a task", "mark it done", "update the tracker", "commit this", "definition of done", "definition of ready", "task is blocked"'
---

# Delivery workflow for SlotSense AI tasks

Every engineering agent (backend, database, integration, devops, frontend, AI, QA, security, UI) follows
this workflow. The goal is simple: nothing is called done unless a test proves its acceptance criteria and
the evidence is in the report and the tracker.

## Sources of truth

All in `phase 2/`; start at `phase 2/index.html` (the document map). Read them in this order:

| Document | What you take from it |
|---|---|
| `SlotSense-AI-Phase-2-BRD.html`, `Hospital chain SaaS phase 2 features.md` | Why the feature exists, F1-F22, plans, what is kept out |
| `SlotSense-AI-Phase-2-Product-Backlog.html` | Epic (`#E07`, `#P2`), story (`#E07-S03`), criteria (`#E07-S03-AC2`), NFRs (`#NFR-SEC-6`), definition of ready (`#s1-1`) and done (`#s1-2`) |
| `SlotSense-AI-Phase-2-HLD.html` | Architecture and decisions (`#ADR-201` ... `#ADR-232`, new from `ADR-233`) |
| `SlotSense-AI-Phase-2-LLD.html` | Tables `#tbl-<name>`, endpoint groups `#api-<context>`, events `#evt-<name>`, queues `#q-<name>`, error codes and env vars (section 11), routes and sequences (sections 12-13) |
| `SlotSense-AI-Phase-2-Security-Architecture.html` | Threats `#TH-nn`, controls `#CTL-nn`, OWASP and India mappings |
| `SlotSense-AI-Phase-2-Task-Tracker.html` | Task row `#E07-S03-T02`: layer, owner agent, estimate, dependencies, status |

Link to them by file name and anchor, for example
`SlotSense-AI-Phase-2-Product-Backlog.html#E07-S01` and `SlotSense-AI-Phase-2-Product-Backlog.html#NFR-SEC-6`.

**When documents disagree:** the backlog's acceptance criteria win on behaviour, the HLD on
architecture, the LLD on implementation detail. Known differences are listed in
`phase 2/source/KNOWN-CONFLICTS.md`; if your task touches one that is still open, say which rule you
followed in the report, or stop and ask when the rule does not settle it. If a document is missing, or code
and documents disagree, stop and say so. Scope changes go to the backlog first, then the design documents,
then the tracker; never widen scope inside a task.

## The nine steps

1. **Find the task row.** Search the tracker for `id="E07-S03-T02"`. Check that the Agent column names
   you (otherwise hand it to that agent), that every task in "Depends on" is Done, and that the status is
   To do or In progress. Read the task's "What to build" text: it names files, tables and the done check.
2. **Read the story and its context.** Open `SlotSense-AI-Phase-2-Product-Backlog.html#E07-S03`; read every
   criterion the task lists (`E07-S03-AC1` ...) and the NFRs its epic names. Then read the LLD and HLD sections the task names, the security controls that
   apply, and the code you will change with its tests. Find every caller and dependent (grep, imports,
   API consumers in `apps/web`, database usages).
3. **Restate before you build.** In a short paragraph: goal, criteria in scope, files to touch, impact on
   existing behaviour and contracts (API shapes, schema, events, component props), what is out of scope,
   and any decision you need. Decisions that affect behaviour, data, security or design go to the user
   (AskUserQuestion when available: 2-4 options, recommended first). Minor reversible details follow the
   project convention; state the choice.
4. **Work test-first.** Run the existing suite for a baseline. Write one failing test per acceptance
   criterion at the right level (unit; integration against Postgres with RLS on; a cross-tenant test for
   anything tenant-scoped; Playwright for UI). Run it and see it fail for the right reason. For bug fixes,
   first write the test that reproduces the bug.
5. **Implement within the architecture.** Follow your preloaded skills: bounded contexts and dependency
   rules (`slotsense-architecture`), tenant isolation (`slotsense-multitenancy`), coding standards for your
   layer. Keep the diff scoped to the task; list unrelated ideas at the end of the report instead.
6. **Run every check and a live verification.** The exact commands, the stack start and the database
   checks are in [references/checks-and-verification.md](references/checks-and-verification.md). Run them
   as CI runs them. Quote each command and its key output.
7. **Update the tracker.** Change only the task row's status pill (class and text) and its
   "Updated / commit" cell, then add one change-log line. The tracker can be regenerated with
   `python "phase 2/source/render_tracker.py"`, which keeps those cells and the change log; exact HTML and
   the regeneration rules in [references/tracker-updates.md](references/tracker-updates.md).
8. **Commit on `dev`.** Conventional Commits, task ids in the body, the Co-Authored-By trailer, never
   `main`, never push unless asked. Details in [references/tracker-updates.md](references/tracker-updates.md#commits).
9. **Report with evidence.** Use [references/evidence-format.md](references/evidence-format.md): what
   changed, commands and output, the production-readiness checklist, risks and anything not verified.

## Definition of ready and done

The backlog's definition of ready and done is authoritative; the working copy, with the checks each item
needs, is in [references/definition-of-ready-and-done.md](references/definition-of-ready-and-done.md).
In short:

- **Ready:** story and criteria exist and are testable; dependencies are Done; the LLD names the tables,
  endpoints and events; UI stories have the designer's spec; security-relevant stories have their threats
  and controls; anything Not verified the story depends on is resolved or has a spike ahead of it; open
  decisions are answered; the owner agent is you.
- **Done:** every listed criterion has a passing automated test; the cross-tenant isolation suite passes;
  lint, format, type check and the full suite pass against the baseline; no new high or critical scan
  finding; migrations go up, down and up; the live check passed with a clean console; AI changes pass the
  evaluation suites; metering and plan gates in place; security review done where the story touches
  identity, money, personal data, files, webhooks or AI; docs and `.env.example` updated; tracker row and
  change log updated; committed on `dev`.

## Rules that never bend

- **A task is never marked Done without passing tests you ran in this session.** If a check could not run
  (missing service, credentials, a blocked executable such as a Windows Application Control block on
  `uv run pytest`), the task stays **In review**, the reason goes in the change log, and the report says
  "Not verified" with the reason. Never bypass a security control to make a check run.
- Never weaken, skip or delete tests or assertions, add `# type: ignore`, `any`, `eslint-disable`,
  `--no-verify`, or empty `except`/`catch` blocks to make a check pass. If a test looks wrong, explain why
  and ask.
- Fix root causes. If two attempts at a fix fail, stop, summarise what you learned and ask.
- Do not touch files outside the task's scope. Do not edit another agent's skill or the design docs
  without saying so in the report.

## Blocked work

1. Set the row's status to Blocked (`<span class="pill blocked">Blocked</span>`) and add a change-log line:
   date, task id, what blocks it, who can unblock it.
2. Tell the user immediately, with the evidence (error text, missing decision, failing dependency).
3. Do not start a workaround that changes the design. You may take another unblocked task you own.
4. When unblocked, set the status back to In progress and log the change.

## Hand-offs between agents

- A task owned by another agent: stop, name the agent from the tracker's Agent column, and describe what
  you found. Do not do its work "while you are there".
- Changes that touch identity, money, personal data, files, webhooks or AI get a review task for
  `slotsense-security-engineer`; compliance questions go to `slotsense-healthcare-compliance-analyst`;
  architecture questions and new decisions go to `slotsense-solution-architect` (new decisions from `ADR-233`).
- Screens, components, styling and motion belong to `slotsense-ui-designer`; frontend plumbing (BFF,
  sessions, API client, data layer, real-time, frontend tests) belongs to `slotsense-frontend-engineer`.
