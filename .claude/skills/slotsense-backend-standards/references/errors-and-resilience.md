# Errors, timeouts, retries and circuit breakers

## Expected errors

- Model expected outcomes as result codes or typed exceptions. Phase 1 uses `ResultCode` (a `StrEnum`,
  `apps/backend/src/clinic/domain/results.py:6`) for tools and services, `OperationRefusedError` for
  refused staff operations, and `ApiError(status, code, message, details)` at the API edge
  (`api/errors.py:27-31`). Status mapping lives in one table (`api/errors.py:12-24`). Phase 2 replaces
  this with typed `ProblemError` subclasses rendered by one handler in `shared.errors` (LLD 6.5). Add new
  codes to the LLD catalogue (11.1) and the error hierarchy, never inline in routes.
- Catch the narrowest exception that you can handle. Re-raise or convert everything else. No bare
  `except`, no `except Exception: pass`. A broad catch is allowed only where the contract is "any failure
  means X", it logs the type, and it has a comment (Phase 1 readiness probe, `api/app.py:181-183`).
- Unknown errors reach the middleware, which logs `safe_exception_fields` and answers a generic 500 with
  the request id (`api/app.py:150-159`). Never return exception messages: they can carry personal data
  and SQL parameters (the reason `hide_parameters=True` is set, `db/session.py:56-57`).

## Timeouts (every I/O has one)

| Call | Phase 1 value | Where |
|---|---|---|
| DB connect | 10 s | `db/session.py:37` |
| DB command | 15 s (longer than the role's 10 s `statement_timeout`, so Postgres cancels first) | `db/session.py:38-40`, `infrastructure/db/bootstrap.sql:33` |
| Pool checkout | 10 s | `db/session.py:41` |
| Readiness probe | 5 s | `api/app.py:39` |
| One LLM call | 8 s, retried once inside a 25 s turn budget (D-54) | `config.py:43-47` |
| Browser to API | 15 s | `packages/api-client/src/client.ts` (`DEFAULT_TIMEOUT_MS`) |

Rules: set connect and read timeouts separately on HTTP clients; derive per-call timeouts from the
request or job deadline so retries never exceed it; webhook handlers in `gateway` do no outbound calls.

## Retries

- Retry only idempotent operations, or operations protected by an idempotency key at the provider.
- Outbound HTTP goes through `clinic.shared.http.ProviderHttp` (P4-S05-T01; LLD 6.7, 10.12), which does all
  of this: up to 3 retries with full jitter over 1, 2 and 4 s, `Retry-After` honoured up to 30 s, a limit per
  attempt and a deadline for the call. Each operation passes its own `CallPolicy`; mark a write
  `provider_idempotent` only when the provider honours the key you send. Queue retries use the SQS policy
  (base 5 s, cap 15 min, LLD 8.7).
- Retry transport errors, timeouts, 408, 429 and 5xx. Never retry 4xx validation or auth failures.
- A handler's calls must end within its queue's visibility timeout (30 s for `inbox-integration` and
  `outbound-webhooks`): the default policy can take 48 s, so give those a shorter one.
- Inside workers, prefer letting SQS redeliver (visibility timeout) over long in-process retry loops.
- A timeout after the request was sent means **outcome unknown**: record it, and reconcile (status webhook,
  polling, daily reconciliation for payments) instead of blindly re-sending. The dashboard already treats
  timeouts on writes as unknown (`packages/api-client/src/errors.ts:86-92`).

## Circuit breakers

Required on calls to Meta (WhatsApp), Razorpay, Cashfree, PayU, ABDM, Vertex AI, HIS connectors and SMS/
email providers.

- Per provider and per tenant connection where credentials differ, so one hospital's broken HIS does not
  open the breaker for others.
- States closed -> open (P4-S05, LLD 6.7: when 50% of calls fail within 60 s) -> half-open (one probe every
  30 s) -> closed.
- When open, fail fast with a catalogued code and a user-facing fallback (for chat: the Phase 1 fallback
  reply pattern; for staff: "the hospital system is not answering, try again in a few minutes").
- Emit a metric and a structured log on every state change; alert on open breakers.
- LLD 6.7 puts retries and the breaker in `shared.http` (one implementation for every adapter). Retries are
  built; the breaker is not (P4-S05-T02). No circuit-breaker library is in `pyproject.toml`; a small
  implementation in `shared` needs no new dependency, a library does: ask first.
- One `ProviderHttp` (one `httpx.AsyncClient`) per provider. Bodies, URLs and headers are never logged: only
  provider, operation, status, latency, the provider's error code and its request id. The Phase 1 Gemini and
  Telegram clients are not on it yet.

## Transactions and side effects

- No network call while a database transaction is open (Phase 1 outbox rule, `hld-lld.md` B7.2). Commit,
  then call, then record the outcome in a new transaction; or hand the call to the outbox.
- Row locks for contention points (Phase 1 locks the patient row and relies on a partial unique index and
  an exclusion constraint for double booking, `hld-lld.md` A5.3). Keep the defence in depth.
- Long work never runs in the request: return 202 and a status resource, do it in `worker`.
