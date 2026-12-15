---
name: slotsense-backend-standards
description: Python 3.14 and FastAPI coding standards for the SlotSense AI backend (apps/backend) - mypy strict and ruff rules, structure per bounded context (api, app, domain, infra, contracts), API conventions (/api/v1 and the other API families, RFC 9457 problem details, cursor pagination, Idempotency-Key, ETag/If-Match, rate-limit classes), error handling, timeouts and retries, structured logging without personal data, audit logging, the transactional outbox and SQS consumer rules, metering events, configuration, and the exact backend check commands. Use for ANY backend code, endpoint, service, worker, job or backend review.
when_to_use: '"endpoint", "API", "FastAPI", "service", "router", "worker", "consumer", "SQS", "outbox", "idempotency", "problem details", "error code", "pagination", "audit log", "metering", "logging", "config", "settings", "mypy", "ruff"'
---

# Backend standards for SlotSense AI

Applies to `apps/backend` (package `clinic`). Read the code you change first; follow the patterns that
are already there. Phase 1 conventions are verified below with `file:line`; Phase 2 additions are marked
with their ADR or LLD section. The LLD is authoritative for implementation detail: section 6 (modules and
shared kernel), 7 (API conventions and catalogue), 8 (events, queues, jobs), 11 (problem codes and
configuration catalogue).

## Commands (run exactly as CI does, `.github/workflows/ci.yml:55-68`)

```powershell
cd apps/backend
uv sync --locked
uv run ruff check
uv run ruff format --check
uv run mypy
uv run alembic -x schema=clinic_test upgrade head
uv run pytest -q
uv run python -m pip_audit --skip-editable
```

`uv run mypy` checks `src`, `tests`, `migrations` and `scripts` (`pyproject.toml:65`). `pytest` turns
warnings into errors (`pyproject.toml:41`) and excludes `live` and `eval` markers by default.

## Code rules

- **Typing:** mypy `strict = true` with the `pydantic.mypy` plugin (`pyproject.toml:60-65`). No `Any`
  leaks in public signatures, no `# type: ignore`, no `cast` to silence a real mismatch. Use `type`
  aliases and `Literal` (as in `services/audit.py:12`), frozen dataclasses for value objects, Pydantic
  models at the boundary.
- **Lint and format:** ruff with line length 110 and rule sets
  `E F W I N UP B A C4 S SIM RUF ASYNC PT TRY DTZ LOG G` (`pyproject.toml:43-58`). `TRY400` is off on
  purpose: never use `logging.exception` or log tracebacks; use `safe_exception_fields`
  (`observability.py:41-47`). No `noqa` without a reason on the same line (see
  `tests/integration/conftest.py:20` for the accepted form).
- **Async all the way:** no blocking calls in async code; CPU-heavy or blocking library calls go through
  `asyncio.to_thread` (Phase 1 runs argon2 this way, `hld-lld.md` B9). Every await on I/O has a bound.
- **Time:** inject a clock (`clock: Callable[[], datetime]`, `api/app.py:108`); timezone-aware UTC only
  (ruff `DTZ`); convert to the tenant's time zone only for display and slot arithmetic.
- **Identifiers and money:** UUIDv7 for new tables (`uuid.uuid7()`, available in Python 3.14), integer
  paise for money, `Decimal` never `float` for any computed amount (ADR-229).
- **Structure per bounded context** (LLD 6.1-6.2): `api/` and `infra/` on top, `app/` (use cases) in the
  middle, `domain/` at the bottom, `contracts.py` as the only cross-context surface; tenant-bound unit of
  work from `shared`. Layout and examples in [references/code-structure.md](references/code-structure.md).
- **Configuration:** `pydantic-settings` `Settings` with validation at start-up, `SecretStr` for secrets,
  refusal of unsafe production values (`config.py:18-75`, `db/session.py:19-34`). New variables go into
  the repo-root `.env.example` and the LLD configuration catalogue (section 11).

## API conventions (ADR-222)

Full detail in [references/api-conventions.md](references/api-conventions.md).

- API families (LLD 7.1, Proposed BE-01): staff `/api/v1` (Phase 1 mounts every router there,
  `api/app.py:138-140`, and every Phase 1 path keeps working), patient `/api/patient/v1`, ops
  `/api/ops/v1`, webhooks `/v1/<provider>/...` on the hooks host (`gateway`), internal `/internal/v1`
  for the voice agent. OpenAPI 3.1 per family; docs routes only in development (`api/app.py:128-130`).
- Errors: RFC 9457 `application/problem+json` with extensions `code`, `request_id`, `retryable` and
  `errors[]`, raised as typed `ProblemError` subclasses and rendered in one handler (LLD 6.5). Phase 1
  endpoints return `{"error": {code, message, request_id, details}}` (`api/errors.py:33-39`) and the
  dashboard parses that shape (`packages/api-client/src/client.ts`, `envelopeSchema`): the client learns both shapes first,
  then endpoints switch one at a time.
- Another tenant's id and an out-of-scope branch's id inside the tenant: 404, existence never revealed
  (backlog `P2-S10-AC2`, `E13-S02-AC6`; LLD 7.2). A role without the permission: 403 `forbidden`
  (`P3-S05-AC3`).
- Lists: cursor pagination (`limit` default 50, max 200; opaque `cursor`; `next_cursor`), never offset on
  large tables. `Idempotency-Key` on creating, booking and money POSTs (428 when missing); ETag/If-Match on
  mutable configuration and documents; rate-limit class per route with `429` and `Retry-After`.
- Every route declares auth family, entitlement key, idempotency mode and rate-limit class through one
  `@endpoint(...)` decorator; a test walks the route table (LLD 6.2).
- Validation errors name fields only, never echo values (`api/app.py:65-72`).

## Errors, timeouts and retries

Details in [references/errors-and-resilience.md](references/errors-and-resilience.md).

- Expected failures are typed exceptions or result codes (`domain/results.py`), mapped to a status and a
  stable code in one place; unknown errors become a generic 500 with the request id
  (`api/app.py:150-159`).
- Every external call: timeout, bounded retries with jittered exponential backoff only for idempotent
  operations, a circuit breaker for Meta, Razorpay, ABDM, Vertex and HIS calls.
- Database: role `statement_timeout = 10s` (`bootstrap.sql:33`), driver `command_timeout` 15 s and pool
  timeout 10 s (`db/session.py:37-41`). No network call while a transaction is open.

## Logging, audit and metering

Details in [references/logging-audit-metering.md](references/logging-audit-metering.md).

- structlog JSON with `request_id` and, in Phase 2, `tenant_id`, actor and operation bound per request or
  message. Never log names, phone numbers, chat or clinical text, tokens, OTPs, secrets or query strings
  (`observability.py:1-36`, `api/app.py:162`).
- Every business write and security event writes an audit row in the same transaction
  (`services/audit.py:33-60`; `uow.audit` in Phase 2, LLD 6.4), with forbidden payload keys enforced.
- Every billable action adds a usage event to the outbox in the same transaction; the `metering` worker
  copies it to `platform.usage_events` keyed by event id (ADR-219, LLD 2.7, `slotsense-multitenancy`).

## Async work (ADR-208)

Details in [references/async-outbox-sqs.md](references/async-outbox-sqs.md).

- Side effects leave the transaction through the outbox (`uow.outbox.add`, events named
  `<aggregate>.<past-tense verb>` such as `appointment.booked`, LLD 8.2); the relay publishes to SQS;
  consumers dedupe on `(consumer, event_id)` in `consumed_events`, set the tenant context from the
  envelope, and let poison messages reach the DLQ.
- The `gateway` process only verifies, stores and acknowledges webhooks (ADR-209); work happens in
  `worker`.

## Review checklist

- [ ] CI commands pass exactly as above; tests cover each acceptance criterion, a cross-tenant case,
      a validation failure, a permission failure and an external-failure path.
- [ ] Tenant-bound unit of work; RLS on; object-level authorization; entitlement and quota checks.
- [ ] Problem details with a catalogued code; no internals, values or stack traces in responses.
- [ ] Timeouts, retries, circuit breaker, idempotency on every external call and every handler.
- [ ] Audit row and metering event written in the same transaction as the change.
- [ ] No personal data in logs, SQL text, URLs or exceptions; config from the environment.
- [ ] No N+1 queries; lists paginated; EXPLAIN reviewed for new queries (`slotsense-database`).
