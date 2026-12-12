---
name: slotsense-architecture
description: SlotSense AI architecture canon for Phase 2 - process types (api, gateway, worker, scheduler, voice-agent), bounded contexts and dependency rules, the ADR process and template (ADR-201 to ADR-232 in the HLD, new from ADR-233), where design docs live, design-review and change-impact checklists, and decisions not to re-open without the user. Use for ANY architecture decision, new module or process, cross-context change, design review, large change, or HLD/LLD update.
when_to_use: '"architecture", "ADR", "design review", "new module", "bounded context", "where should this live", "should we use microservices", "change impact", "update the HLD", "update the LLD", "is this the right design"'
---

# SlotSense AI architecture canon

SlotSense AI is a multi-tenant SaaS for Indian hospitals and chains. Phase 1 (as built, described in
`docs/architecture/hld-lld.md`) is a single-clinic system: a FastAPI staff API, a Telegram bot process
with the AI agent and reminder jobs, a Next.js 16 dashboard, Postgres on Supabase. Phase 2 turns it into a
pooled multi-tenant product on AWS Mumbai without rewriting it.

## The shape (ADR-201)

- **Modular monolith** in `apps/backend` (Python 3.14, FastAPI, SQLAlchemy 2 async + asyncpg, Alembic,
  Pydantic 2, structlog). One image, five process types, each scaled separately:
  `api`, `gateway`, `worker`, `scheduler`, `voice-agent`. Not microservices.
- **Bounded-context packages** under `apps/backend/src/clinic/` (the `clinic` package name stays):
  `platform`, `identity`, `org`, `patients`, `scheduling`, `channels`, `assistant`, `knowledge`, `care`,
  `engagement`, `payments`, `estimates`, `integration`, `compliance`, `analytics`, `shared`.
- **Four Next.js apps** (ADR-221): `apps/web` (staff console), `apps/patient` (white-label patient web),
  `apps/ops` (internal operations console, separate Cognito pool, IP-restricted), `apps/site` (marketing).
  All use the same-origin BFF: the browser talks only to its own Next.js origin.
- **Data in India:** AWS `ap-south-1` (DR `ap-south-2`), Supabase Postgres in Mumbai, S3 with SSE-KMS,
  ElastiCache (Valkey), Vertex AI `asia-south1`.

Process responsibilities, the context map and Phase 1 module mapping are in
[references/process-types-and-contexts.md](references/process-types-and-contexts.md).

## Dependency rules (enforced in review)

1. Dependencies point inward to `shared` (tenancy, db and unit of work, errors, outbox, idempotency,
   crypto, clock, i18n, http, ratelimit, ports, observability). `shared` imports no context.
2. Contexts talk through another context's `contracts.py` (service Protocols, DTOs, event payload types)
   or through **domain events** delivered by the outbox. Never import another context's `api`, `app`,
   `domain` or `infra` package, its ORM models or repositories, and never query its tables directly.
3. Layering inside a context (LLD 6.1-6.2): `api` and `infra` on top, `app` (use cases) in the middle,
   `domain` at the bottom; `api` and `infra` never import each other. Domain code has no I/O, no clock
   reads and no framework imports (Phase 1 `clinic/domain` imports nothing from the project; keep it).
   The LLD proposes Import Linter contracts to enforce this in CI (a new dev dependency: needs the user's
   approval).
4. Process entry points (`clinic/entrypoints/`: `api`, `gateway`, `worker`, `scheduler`, `voice_agent`,
   `migrate`) are the composition root; they hold no business rules. Phase 1 rule kept: processes never
   call each other over HTTP (the voice agent's private internal API is the one exception, LLD 7.7); side
   effects to patients go through the outbox (`hld-lld.md` A2, B7.2).
5. Every external system sits behind an adapter in `channels`, `payments` or `integration`, with
   timeouts, retries and a circuit breaker (`slotsense-integrations`).
6. The database is the source of truth for slots, prices, fees and identity; the model never decides
   them (Phase 1 principle A5.1, kept by ADR-215 and the AI rule).

## Where design lives

| Artifact | Location | Owner |
|---|---|---|
| Document map | `phase 2/index.html` | coordinator |
| Phase 2 HLD with ADRs (`#ADR-2NN`) | `phase 2/SlotSense-AI-Phase-2-HLD.html` | solution architect |
| Phase 2 LLD: conventions and data (1-5), backend (6-11), frontend and sequences (12-13); anchors `#tbl-`, `#api-`, `#evt-`, `#q-` | `phase 2/SlotSense-AI-Phase-2-LLD.html` | solution architect with database, backend, frontend |
| Security architecture (`#TH-nn`, `#CTL-nn`) | `phase 2/SlotSense-AI-Phase-2-Security-Architecture.html` | security engineer |
| Backlog (`#E07-S01`, `#NFR-SEC-6`), tracker (`#E07-S01-T02`) | `phase 2/SlotSense-AI-Phase-2-Product-Backlog.html`, `phase 2/SlotSense-AI-Phase-2-Task-Tracker.html` | product owner, delivery |
| Sources of the HTML (fragments, backlog and task JSON, research notes, known conflicts) | `phase 2/source/` (`research/*.md`, `KNOWN-CONFLICTS.md`) | coordinator |
| Phase 1 as built and decisions D-01..D-xx | `docs/architecture/*.md`, `docs/tracking/decision-log.md` | historical; do not rewrite |

The Phase 2 documents are self-contained HTML built from the shared template; edit them in place, keep
ids stable (other documents link to them), and validate the HTML after editing. Precedence when they
disagree: the backlog's acceptance criteria win on behaviour, the HLD on architecture, the LLD on
implementation detail (`phase 2/source/KNOWN-CONFLICTS.md`). Inside the LLD, each section's owner wins
for its topic (for example section 2 for RLS and tenant context, section 11 for error codes).

## ADR process

- `ADR-201` to `ADR-229` are the coordinator's fixed list; `ADR-230` to `ADR-232` were added in the HLD
  (titles and status in [references/adr-process.md](references/adr-process.md)). New decisions continue
  from `ADR-233`; check the HLD for the highest id first, because it grows.
- Status values: Proposed, Decided, Open, Superseded. Only the user moves a decision to Decided.
  An agent may write a Proposed ADR and must list it in its hand-off.
- Each ADR has context, options (at least two, with trade-offs), decision, consequences, and the
  evidence (repo `file:line`, research note URL). Template in the reference file.
- Superseding: write the new ADR, mark the old one "Superseded by ADR-2NN"; never delete or renumber.
- The LLD also carries numbered Proposed design decisions (`FE-01`..`FE-05`, `FE-04a`, `BE-01`..`BE-06`,
  listed in [references/fixed-decisions.md](references/fixed-decisions.md)). Treat them like Proposed ADRs:
  build to them, but only the user decides them; promote one to an ADR when it changes architecture.

## Reviews

- **Design review** (new module, new process, new external dependency, schema change across contexts,
  anything touching tenancy, identity, money, AI or data residency): use the checklist in
  [references/review-checklists.md](references/review-checklists.md).
- **Change impact** (any change to a public contract: API, event, table, env var, component props):
  use the change-impact checklist in the same file. State the impact before building.

## Decisions not to re-open without the user

Binding user decisions and verified research corrections are listed, with sources, in
[references/fixed-decisions.md](references/fixed-decisions.md). In short: AWS Mumbai with Hyderabad DR;
Supabase Postgres in Mumbai; Cognito for staff identity with sessions and authorization in our database;
patients never get Cognito accounts; product name "SlotSense AI" only; work on `dev`, never `main`;
modular monolith; plain Postgres for portability; data stays in India; AI drafts, people approve.
Open items that need the user (for example the Supabase EU platform-log question, ADR-203 re-check, and
ADR-219 billing build vs buy) are listed there too. Raise them; do not decide them.

## Non-functional targets to design against

The backlog's NFRs are authoritative (`SlotSense-AI-Phase-2-Product-Backlog.html#NFR-PERF-1` and so on;
45 items in areas PERF, AVAIL, SCAL, SEC, PRIV, OBS, COST, A11Y, I18N, AI). The ones most designs hit:

| NFR | Target (backlog JSON, 12 December 2026) |
|---|---|
| `NFR-PERF-1`, `NFR-PERF-2` | Staff API p95 < 300 ms reads, < 600 ms writes, server time excluding external calls |
| `NFR-PERF-3`, `NFR-PERF-4` | Patient chat reply p95 < 5 s (Phase 1 measured 20.34 s); voice about 1.5 s at p50 |
| `NFR-PERF-5` | Webhook acknowledgement p99 < 2 s |
| `NFR-AVAIL-1`, `NFR-AVAIL-2` | 99.9% per calendar month; RPO <= 5 min, RTO <= 4 h into `ap-south-2` (Not verified that Supabase can deliver this; see `slotsense-devops-sre`) |
| `NFR-SCAL-1`..`3` | 200 tenants, 1,000 facilities, 5 million appointments a year pooled; horizontal scale per process; noisy neighbour < 10% p95 impact |
| `NFR-SEC-6` | 0 cross-tenant reads or writes; the isolation suite covers every tenant table and endpoint |
| `NFR-PRIV-1` | All personal data, logs, backups, traces and LLM processing in India |

Several targets are marked Proposed in the backlog itself; treat those as design inputs to confirm, not
as contract.
