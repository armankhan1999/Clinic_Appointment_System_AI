# Structured logging, audit logging and metering

## Structured logs

Phase 1 setup (`apps/backend/src/clinic/observability.py:84-104`): JSON lines to stdout through structlog,
processors `merge_contextvars`, request id, log level, ISO UTC timestamp, a redaction safety net, then
JSON. CloudWatch Logs receives stdout from ECS in Phase 2 (`slotsense-devops-sre`).

- **Event names** are short snake_case facts: `http_request`, `readiness_failed`, `db_tls_unverified`.
  Context goes in fields, not in the message string.
- **Context fields** bound once per request or message with `structlog.contextvars.bind_contextvars`:
  `request_id` (Phase 1), and in Phase 2 `tenant_id`, `actor_type`, `actor_id` (opaque ids only),
  `operation`, `process` (api, gateway, worker, scheduler, voice-agent), and the trace id from
  OpenTelemetry. `NFR-OBS-1`: 100% structured JSON with `request_id`, `trace_id` and `tenant_id` where a
  tenant applies.
- **Never log:** patient or staff names, phone numbers, email addresses, addresses, chat or voice text,
  clinical text, OTPs, tokens, cookies, passwords, API keys, Aadhaar or ABHA numbers, full request bodies,
  query strings, SQL parameters, provider payloads. Where a phone must be shown to a person, mask it to the
  last 4 digits (`NFR-PRIV-8`). `SENSITIVE_KEYS` redaction (`observability.py:23-36`)
  is a safety net for mistakes, not permission.
- **Exceptions:** log `safe_exception_fields(exc)` (type and code locations, `observability.py:41-47`),
  never the message or traceback.
- **Noisy libraries:** `httpx` and `httpcore` are raised to WARNING because they log full URLs, and the
  Telegram URL contains the bot token (`observability.py:37-38`). Do the same for any client that logs URLs
  with secrets.
- **Levels:** `info` for business-significant facts and access logs, `warning` for degraded but handled,
  `error` for failures that need a human. No `debug` noise in production paths.

## Audit log

Phase 1 `AuditService.record` (`services/audit.py:33-60`) adds an `audit_log` row to the caller's
transaction, so it commits or rolls back with the change; payload keys that could carry personal data
(`text`, `message`, `name`, `phone`, `full_name`) are refused (`services/audit.py:15`). The table is
append-only: a trigger rejects `UPDATE` and `DELETE`, and the app role has no `UPDATE`/`DELETE` on it
(`migrations/versions/0001_baseline.py`, `reject_audit_change`).

Phase 2 audit record (brief section 7; ADR-225):

| Field | Note |
|---|---|
| `tenant_id` | required, RLS |
| actor type and id | staff, patient channel, system, platform operator, agent |
| action | dotted, stable: `<context>.<entity>.<verb>` (Phase 1 uses `staff.login`, `staff.lockout`, `staff.logout`) |
| entity type and id | ids only |
| before/after hash | hashes of the changed fields, not their values |
| `request_id`, IP, user agent | from the request context |
| chain hash | per-tenant hash chain, daily anchor to S3 Object Lock (ADR-225) |

What must be audited: every create, update and delete of business data; sign-in success and failure,
lockout, MFA and SSO changes, role and scope changes, session revocation; consent given and withdrawn;
rights requests; exports and downloads of personal data; platform-operator access to a tenant; settings,
plan and entitlement changes; AI tool calls that stage or change data.

Write the audit row in the same transaction as the change (`uow.audit`; the unit of work also sets
`app.actor` and `app.request_id` for audit triggers, LLD 6.4). If the audit write fails, the change fails.
`NFR-OBS-4`: 100% of writes produce an audit row with actor, tenant, action, entity, before/after hash,
request id, IP and user agent. `NFR-OBS-5`: the per-tenant chain is verified and anchored daily (scheduler
job `audit.seal_and_anchor`, LLD 8.5) and any break alerts within 24 hours. `audit_log.id` stays a
`bigint` identity because the chain needs a stable append order (LLD 1.2).

## Metering events

Billing (ADR-219) reads an append-only usage ledger, never logs or metrics.

| Field | Note |
|---|---|
| `event_id` | UUIDv7, unique: retries never double-count |
| `tenant_id` | required |
| `meter` | stable name from the LLD (for example a WhatsApp message sent, an AI turn, an active doctor) |
| `quantity`, `unit` | integers |
| `occurred_at` | `timestamptz` UTC |
| source reference | entity type and id that caused it |

Rules (LLD 2.7, 8.4): add the usage event to the tenant's outbox in the same transaction as the billable
action (or from the consumer that performs the external action, keyed by its event id); the `metering`
worker copies it to `platform.usage_events` on the shared cluster with the event id as idempotency key,
because no transaction spans two clusters. Never update or delete a usage event (corrections are new
events); roll-ups run in `worker`/`scheduler` per tenant. Quantities are integers in the meter's smallest
unit; provider costs below one paisa are integer `_micros` with a `cost_currency` (LLD 1.4).
