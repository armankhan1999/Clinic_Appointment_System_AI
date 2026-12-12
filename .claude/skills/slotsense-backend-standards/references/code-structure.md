# Code structure, layering and configuration

LLD section 6 is authoritative: 6.1 package layout, 6.2 layers and import rules, 6.3-6.7 the shared
kernel, 6.8 process entrypoints, 6.9 context contracts, 6.10 the Phase 1 module map, 6.11 configuration.
This file states the rules and the Phase 1 patterns to copy.

## Packages (LLD 6.1)

```
apps/backend/src/clinic/
  shared/        kernel, imports no context: tenancy.py (TenantContext, Actor), db/ (DbRouter, UnitOfWork),
                 errors.py (ProblemError, RFC 9457), outbox.py, idempotency.py, crypto.py, clock.py,
                 i18n.py, http.py (timeouts, retries, circuit breaker), ratelimit.py (Valkey),
                 ports.py (AuditWriter, Entitlements, Notifier), observability.py
  platform/ identity/ org/ patients/ scheduling/ channels/ assistant/ knowledge/ care/
  engagement/ payments/ estimates/ integration/ compliance/ analytics/
  entrypoints/   api.py gateway.py worker.py scheduler.py voice_agent.py migrate.py (composition root)
  config.py      base Settings plus one class per process (6.11)
```

Inside every context (a context may leave out a layer it does not need):

```
scheduling/
  api/           FastAPI routers per family (staff.py, patient.py, ops.py); request/response schemas
  app/           application services (use cases), event handlers, queue handlers, ports it needs
  domain/        entities, value objects, policies, domain events; pure Python, no I/O, no clock reads
  infra/         SQLAlchemy models and repositories, external adapters, port implementations
  contracts.py   the public surface: service Protocols, DTOs, event payload types
  jobs.py        registrations: scheduled jobs and SQS handlers this context owns
```

## Layer rules (LLD 6.2)

| Layer | May import | May not |
|---|---|---|
| `api` | own `app`, own `domain` types, `shared`, FastAPI, Pydantic | own `infra`, SQLAlchemy, other contexts except their `contracts` |
| `app` | own `domain`, `shared`, other contexts' `contracts` | own `infra`, `api`, FastAPI, SQLAlchemy ORM classes |
| `domain` | standard library, `shared.errors`, `shared.clock` types | anything with I/O; any other context |
| `infra` | own `app` ports, own `domain`, `shared`, SQLAlchemy, SDKs | own `api`; other contexts' `infra` |

- Routers hold no business rules and no SQL: they parse, declare `@endpoint(...)` metadata (auth family,
  entitlement key, idempotency mode, rate-limit class) and map results to HTTP.
- An application service owns the transaction: it opens one tenant-bound `UnitOfWork`, checks permission,
  scope, entitlement and quota, calls repositories through ports and domain rules, writes the audit entry
  and outbox events, and commits once.
- Domain code is pure and fully unit-tested; it receives `now` as an argument (Phase 1 `clinic/domain`
  imports nothing in the project: `docs/architecture/hld-lld.md` A4).
- Repositories always filter by `tenant_id` as well as relying on RLS, and never leak sessions.
- CI enforcement: Import Linter contracts (Proposed; a new dev dependency that needs the user's approval;
  the LLD marks parts of its contract syntax Not verified until a spike runs `lint-imports`), plus tests
  that every tenant ORM model is in the RLS manifest, every route has `@endpoint` metadata, and every
  event type is catalogued.

## Composition

- Phase 1 builds services in one place and hangs them on `app.state.services`
  (`api/app.py:84-100`, `api/deps.py:23-35`); the bot has its own composition root (`clinic/runtime.py`).
  Phase 2 keeps one composition root per process in `entrypoints/`, the only place that imports every
  context and binds ports to implementations; routes get services through `Depends`.
- Inject collaborators (router, clock, adapters, settings) through constructors. No module-level
  singletons with state, no hidden globals.

## Request data

- `Annotated` dependencies for the principal and roles (`api/deps.py:76-78`): `Staff`, `Admin`. Phase 2
  adds the tenant context, unit of work, scope, entitlement and idempotency dependencies the same way.
- Client IP for rate limiting comes from a trusted proxy chain only (`api/deps.py:38-48` trusts
  `X-Forwarded-For` only from loopback). When CloudFront and the ALB route `/api/*` straight to the API
  (Proposed FE-01), `client_key` must trust the ALB's hop instead; the LLD defines the hops.

## Configuration (LLD 6.11)

- Base `Settings` plus `ApiSettings`, `GatewaySettings`, `WorkerSettings`, `SchedulerSettings`,
  `VoiceAgentSettings`, each validated at start-up by its own entrypoint, which exits non-zero on a
  missing or malformed value. Built on `pydantic-settings` as Phase 1 is (`config.py:18-75`):
  - typed fields with bounds (`Field(ge=..., le=...)`), `Literal` for modes, `SecretStr` for secrets;
  - validators that refuse unsafe combinations at start-up (`config.py:55-66`), and production refusals
    such as `InsecureDatabaseTlsError` (`db/session.py:15-34`);
  - `extra="ignore"`, values from the environment (the repo-root `.env` only for local development).
- Tenant configuration (hours, emergency number and phrases, booking window, reminder offsets, languages,
  channel numbers, gateway accounts, connector settings, AI switches) lives in the database
  (`tenant_settings` with branch overrides, `channel_accounts`, `connectors`). A hospital goes live by
  configuration, never by an environment change or a deploy.
- In AWS, platform secrets come from Secrets Manager into the task environment; tenant credentials are
  envelope-encrypted with the tenant's KMS key in Postgres (ADR-212) and decrypted only inside the adapter
  that uses them.
- Every new variable: add it to the repo-root `.env.example` with a comment and no real value, to the CI
  env block if tests need it (placeholders only, as `.github/workflows/ci.yml:28-43`), and to the LLD
  configuration catalogue (section 11).

## Tests layout

- `tests/unit`: pure logic and adapters with test doubles (no database).
- `tests/integration`: services, repositories, API (`api_harness.py`) and migrations against the
  `clinic_test` schema as `clinic_test_app`; auto-marked `integration` (`tests/conftest.py`).
- `tests/live` and eval tests: real providers, run only on request.
- Never mock the code under test; mock only the boundary you do not own (provider HTTP), and prefer
  recorded contract fixtures for providers (`slotsense-integrations`).
