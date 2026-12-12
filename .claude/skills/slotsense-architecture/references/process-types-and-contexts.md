# Process types, bounded contexts and the Phase 1 mapping

Source: the coordinator's design brief (sections 5 and 6) and the Phase 1 as-built design
(`docs/architecture/hld-lld.md`). The Phase 2 HLD and LLD elaborate this; when they are published they win.

## Process types (one image, ADR-201)

| Process | Runs | Inbound | Scales on | Notes |
|---|---|---|---|---|
| `api` | Staff (`/api/v1`), patient (`/api/patient/v1`) and ops (`/api/ops/v1`) REST APIs, SSE streams, the private internal API for the voice agent (LLD 7.1) | HTTPS through CloudFront and the ALB on each app's own host | CPU, request latency | Stateless; sessions in Postgres; rate limits in Valkey (ADR-210) |
| `gateway` | Inbound webhooks on the hooks host (`/v1/<provider>/...`): WhatsApp (and the Flows data endpoint), Telegram webhook mode, payment gateways, ABDM callbacks, HIS/OIE, LiveKit | HTTPS from providers | Request rate | Verifies signatures, writes `webhook_inbox`, returns fast, never calls providers inline (ADR-209, LLD 7.6) |
| `worker` | Outbox relay loop and SQS consumers: inbox processing, agent turns, notifications, connector sync, rendering, embeddings, metering, exports | SQS (15 queues, LLD 8.4) | Age of the oldest message per queue | Separate ECS services per worker group (`edge`, `agent`, `heavy`, `default`, Proposed); idempotent handlers; tenant context from the envelope |
| `scheduler` | Reminders, waitlist expiry, SLA timers, retention jobs, KPI refresh | none | Single leader | Leader via Postgres advisory lock (ADR-208); enqueues work, does not do heavy work itself |
| `voice-agent` | LiveKit Agents workers | LiveKit (self-hosted on EC2) | Concurrent calls | Calls the same booking tools through the `api` process's private internal API, so database credentials stay out of the media tier (ADR-217, LLD 7.7) |

App processes run on ECS Fargate; LiveKit media servers run on EC2 because Fargate is awsvpc-only with no
host networking (ADR-202, research correction).

## Bounded contexts (`apps/backend/src/clinic/<context>/`)

| Context | Owns |
|---|---|
| `platform` | Tenants, plans, entitlements, metering, subscriptions, invoices (`platform` schema; no patient data) |
| `identity` | Staff auth via Cognito, sessions, RBAC and branch/department scopes, platform operators |
| `org` | Organisation, branch, department, doctor, roster, fee master |
| `patients` | Account holders, persons, family links, identifiers, consent, MPI matching |
| `scheduling` | Slots, appointments, waitlist, OPD queue |
| `channels` | Adapters: whatsapp, telegram, sms, email, webchat, voice; one transport-neutral message model |
| `assistant` | LangGraph supervisor and subgraphs, tools, guards, memory |
| `knowledge` | Documents, chunks, embeddings, hybrid search, SOP register |
| `care` | Prescriptions, reports, journeys, teleconsult |
| `engagement` | Reminders, surveys, complaints, contact centre, enquiries, referrals |
| `payments` | Gateway adapters, payment intents, refunds, reconciliation |
| `estimates` | Tariffs, estimates, insurance cases |
| `integration` | Connector framework, FHIR, HL7 via OIE, batch, outbound webhooks |
| `compliance` | Consent ledger, rights requests, retention and erasure, breach console, audit chain, sub-processor register |
| `analytics` | KPI views, exports |
| `shared` | DB session and tenant context, errors, outbox, idempotency, crypto, clock, i18n |

## How contexts talk

- **Synchronous:** call the other context's `contracts.py` (service Protocols, DTOs, event payload types);
  `entrypoints/` binds each Protocol to its implementation. Pass ids and value objects, not ORM instances
  (LLD 6.1, 6.9).
- **Asynchronous:** add a domain event to the unit of work (`uow.outbox.add`) in the same transaction as
  the change; the relay sends it to SQS; consumers in other contexts react idempotently (ADR-208,
  LLD 8.1-8.3, `slotsense-backend-standards`).
- **Reads for reporting:** `analytics` reads through views or tenant-filtered functions (ADR-226), not by
  importing other contexts' models.
- **Inside a context** (LLD 6.1): `api/` (routers per family), `app/` (use cases, handlers, ports),
  `domain/` (pure rules), `infra/` (ORM models, repositories, adapters), `contracts.py`, `jobs.py`.

## Phase 1 packages today and where they go

LLD 6.10 is the authoritative module map (destination, what changes, release). Verified import directions
in Phase 1 (`hld-lld.md` A4): `domain` imports nothing in the project; `services` imports `db`, `domain`,
`observability`; `api` imports `services` (plus the agent's `RateLimiter` class only); the bot process
composes `conversation` -> `agent` -> `services`. The main moves, as LLD 6.10 states them:

| Phase 1 module | Phase 2 home (LLD 6.10) |
|---|---|
| `config.py` | `clinic/config.py`, split into base and per-process settings (6.11) |
| `observability.py`, `db/session.py` | `shared/observability.py`, `shared/db/` (`DbRouter`, `UnitOfWork`) |
| `runtime.py`, `api/app.py` | `entrypoints/` composition; `shared/errors.py`; `identity/api/deps.py` |
| `api/routes_*.py` | the owning contexts' `api/staff.py` routers; same paths kept (7.8) |
| `bot/*` | `channels/infra/telegram.py` (webhook mode in `gateway`; JobQueue jobs move to `scheduler`) |
| `conversation/*` | `channels/app/inbound.py`, `patients/app`, `scheduling/app`, `assistant` |
| `agent/*` | `assistant/graph/`, `assistant/tools/`, `assistant/guards/`, `assistant/infra/vertex.py`, `assistant/prompts/` |
| `domain/*.py` | `scheduling/domain`, `patients/domain`, `channels/domain` |
| `services/booking.py`, `availability.py` | `scheduling` |
| `services/staff_auth.py` | `identity` |
| `services/notifications.py`, `reminders.py` | `channels/app/outbound.py`, `engagement` |
| `services/audit.py` | `compliance` (hash chain added, ADR-225) |
| `services/clinic_settings.py` | `platform` (cache keyed by tenant) |

Rules for the move (LLD 6.10): one pull request per module (copy, redirect imports, delete the old file,
run the full suite); no big-bang rewrite; until a module moves, the import contracts list it as an
exception with an owner and a removal release; keep tests green at every commit.

## Known Phase 1 shortcuts to retire

- The staff API reuses the agent's in-memory `RateLimiter` for login throttling (`api/deps.py:10`,
  `api/app.py:99`). With several `api` tasks, per-process memory limits are not shared: Phase 2 moves rate
  limits to Valkey (ADR-210).
- `GET /api/v1/doctors` queries the ORM model in the route (`apps/backend/src/clinic/api/routes_staff.py:107`,
  `hld-lld.md` A4). New routes always go through an application service.
- Single-row `clinic_settings` (`ck_clinic_settings_single_row`, `0001_baseline.py`) becomes per-tenant
  settings with branch overrides (P2).
