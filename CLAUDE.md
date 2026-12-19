# SlotSense AI - project rules

SlotSense AI is being built as a multi-tenant subscription SaaS for multispecialty hospitals and hospital
chains in India. Design every feature, existing or new, so it can be sold per tenant: tenant-scoped data,
per-tenant configuration instead of per-customer code, plan entitlements, usage metering, audit per tenant.

## Phase 2 documents (source of truth)
All in `phase 2/`; start at `phase 2/index.html`. If two disagree: the BRD wins on scope, the backlog on behaviour,
the HLD on architecture, the LLD on implementation detail, the security architecture on controls. A disagreement
is a defect: say so, fix the document, then continue.
- `SlotSense-AI-Phase-2-BRD.html` (+ `Hospital chain SaaS phase 2 features.md`): features F1-F22, plans, pricing model.
- `SlotSense-AI-Phase-2-Product-Backlog.html`: epics E01-E22 (= F1-F22) and P1-P8, stories `E07-S01`, criteria
  `E07-S01-AC1`, NFRs `NFR-SEC-6`, releases R0-R3, definition of ready and done.
- `SlotSense-AI-Phase-2-HLD.html`: architecture and decisions ADR-201 to ADR-232 (next free: ADR-233).
- `SlotSense-AI-Phase-2-LLD.html`: tables `#tbl-…`, APIs `#api-…`, events `#evt-…`, queues `#q-…`, agent, routes, sequences.
- `SlotSense-AI-Phase-2-Security-Architecture.html`: threats `TH-nn`, controls `CTL-nn`, OWASP and India mappings.
- `SlotSense-AI-Phase-2-Task-Tracker.html`: every task `E07-S01-T01` with layer, owner agent, estimate, status, commit.
- `phase 2/source/`: the generators and sources behind these pages; `phase 2/source/BUILD.md` says how to rebuild them.
  Change scope in the backlog first (`phase 2/source/backlog/`), then the design documents, then the tracker.

## How to work a task
Follow the `slotsense-delivery` skill: take the next unblocked task for the current release from the tracker, read
its story and criteria, restate goal and impact, write the failing test first, build within the HLD/LLD, run every
check and a live verification, then update the tracker row (status pill, date, commit) and add a change-log line.
Regenerate the page with `python "phase 2/source/render_tracker.py" "phase 2/SlotSense-AI-Phase-2-Task-Tracker.html"`
(it keeps every status and the change log). A task is done only with passing tests and evidence.

## Agents (route work by expertise; each preloads its skills from `.claude/skills/`)
| Work | Agent |
|---|---|
| Architecture decisions, design reviews, HLD/LLD upkeep | `slotsense-solution-architect` |
| Backlog, stories, acceptance criteria, scope checks | `slotsense-product-owner` |
| FastAPI services, APIs, jobs, outbox and queues, metering | `slotsense-backend-engineer` |
| Schema, migrations, RLS, queries, retention and erasure | `slotsense-database-engineer` |
| LangGraph agent, RAG, prompts, evals, voice agent | `slotsense-ai-engineer` |
| WhatsApp, telephony, ABDM, FHIR/HL7, payment gateways, webhooks | `slotsense-integration-engineer` |
| Screens, components, styling, motion, UX (apps/web, apps/patient, apps/ops, apps/site) | `slotsense-ui-designer` |
| Frontend plumbing: BFF and sessions, API client, data layer, real-time, frontend tests | `slotsense-frontend-engineer` |
| AWS, Terraform, CI/CD, observability, SLOs, DR | `slotsense-devops-engineer` |
| Threat models, secure review, OWASP, incident response | `slotsense-security-engineer` |
| DPDP, CERT-In, ABDM, NABH, NMC, TPG, IRDAI, RBI, TRAI checks | `slotsense-healthcare-compliance-analyst` |
| Test strategy, isolation and authorisation suites, e2e, load, eval runs | `slotsense-qa-engineer` |
Changes touching identity, money, personal data, files, webhooks or AI also get a `slotsense-security-engineer` review.

## Non-negotiables
- Tenant isolation: `tenant_id` on every tenant table, FORCE row-level security, runtime roles that own nothing and
  have no BYPASSRLS, tenant set per transaction and failing closed when missing, tenant taken only from the session,
  channel identity or job payload. Caches, queues, files, vectors, logs and metrics are tenant-scoped. Another
  tenant's or another branch's record returns 404; a role without the permission gets 403.
- AI drafts, suggests and finds answers; people approve. AI never decides money, identity, slots, tax or clinical
  matters. Emergency filter before and grounding check after every LLM call; evaluation suites gate releases.
- Data stays in India (AWS `ap-south-1`, DR `ap-south-2`; Supabase Mumbai; Vertex AI `asia-south1`). No personal
  data in SQL text, logs, URLs or traces. Never store an Aadhaar number. Phone numbers are encrypted with a blind index.
- Security baseline: OWASP Top 10:2025, API Security Top 10 2023, LLM Top 10 2025, Agentic Top 10 2026, ASVS 5.0.0
  (L2; L3 for identity, payments and compliance). Staff sign in with a passkey, or password plus email OTP.
- Plain Postgres only (no Supabase Auth, Storage, Realtime or Data API), so the database can move to RDS/Aurora.
- Migrations are reversible, lock-safe and expand/contract; no destructive change without asking.
- API problem codes are UPPER_SNAKE on the wire (Phase 1 `domain/results.py`); criteria write them in lower case.
- Ask before adding any new dependency; the design's planned ones are listed in `phase 2/source/DECISIONS-FOR-USER.md`.

## Git
- All work happens on the `dev` branch (or short branches merged into `dev`). Never commit to, merge into
  or push `main`. Push `dev` only when asked.
- Conventional Commits; name the task ids in the body (for example `Tasks: E07-S01-T01, E07-S01-T02`).

## UI and UX
- Any user-interface work (apps/web dashboard, apps/patient, apps/ops, apps/site product site, components, styling,
  motion, UX review) goes to the `slotsense-ui-designer` agent, which preloads the `slotsense-design` skill in
  `.claude/skills/slotsense-design/`. If you do the work directly, follow that skill and its references.
- Product name on screens: "SlotSense AI" only.

## Apps
- `apps/backend`: FastAPI, Telegram bot, reminders (Python, uv). CI: `uv run ruff check`, `uv run ruff format --check`, `uv run mypy`, `uv run pytest -q`.
- `apps/web`: staff dashboard (Next.js 16). Checks: `npm run lint`, `npx tsc --noEmit`, `npm run test`, `npm run build`.
- `apps/ops`: operations console for our operators (Next.js 16, standalone build, nonce CSP). Same checks, plus `npm run test:e2e`.
- `apps/patient`: patient web app, one hospital per host (Next.js 16, standalone build, nonce CSP). Same checks as `apps/ops`.
- `apps/site`: public product site (Next.js 16, GSAP + Lenis). Checks: `npm run lint`, `npx tsc --noEmit`, `npm run test`, `npm run build`.
- `packages/ui` (tokens, primitives), `packages/api-client`, `packages/i18n` (patient-facing text in `en` and `hi`, language
  choice), `packages/config` (ESLint, TypeScript, test presets, security headers):
  shared by the apps, never import one. Checks: `npm run lint`, `npm run typecheck`, `npm run test`.
- The frontends are npm workspaces with one lockfile: run `npm ci` in the repository root, never in an app folder.
- Planned in Phase 2 (not created yet): `infrastructure/terraform` (AWS).
