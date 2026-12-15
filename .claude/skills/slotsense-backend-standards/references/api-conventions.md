# API conventions (ADR-222, LLD 7.1-7.2)

The LLD is authoritative: 7.1 (API families), 7.2 (conventions and rate-limit classes), 7.3-7.7 (endpoint
catalogue per context with caller, plan, idempotency mode and rate-limit class), 7.8 (Phase 1 routes kept),
6.5 (problem details), 6.6 (idempotency store), section 11 (problem-code catalogue). Values marked
Proposed there are starting points; do not change them in code without updating the LLD.

## API families and paths (LLD 7.1, Proposed BE-01)

| Family | Base path | Session | Notes |
|---|---|---|---|
| Staff | `/api/v1` | cookie `clinic_session` + `X-CSRF-Token`; Cognito through the backend as OIDC client | Every Phase 1 path stays valid (`apps/backend/src/clinic/api/app.py:138-140`; LLD 7.8) |
| Patient | `/api/patient/v1` | OTP session cookie `__Host-ss_pt` + `X-CSRF-Token`; tenant from `Host` | Link tokens in the `X-Link-Token` header, never in the path |
| Ops | `/api/ops/v1` | `__Host-ops_session` + `X-CSRF-Token`; separate operator pool; WAF IP allowlist | Tenant data only under an access grant |
| Webhooks | `/v1/<provider>/...` on the hooks host | provider signature or secret; no cookies | `gateway` process only (LLD 7.6) |
| Internal | `/internal/v1` | short-lived service token plus a per-call context token | Voice agent only, private listener (LLD 7.7) |

Path prefixes, not hosts, decide which authentication dependency runs. Resource names are plural nouns;
non-CRUD actions are sub-resources. Personal data never goes in a URL: phone numbers, names, dates of
birth, ABHA numbers and UHIDs go in POST bodies (`POST .../search`). Additive changes ship without a new
version and clients ignore unknown fields; a breaking change gets a new major path, and old versions answer
with `Deprecation` and `Sunset` headers (their RFC numbers are Not verified in the LLD; check before citing).
OpenAPI 3.1 per family, generated from FastAPI; docs routes only in development (`api/app.py:125-132`).

## Problem details (RFC 9457, LLD 6.5)

RFC 9457 obsoletes RFC 7807; media type `application/problem+json`; members `type` (defaults to
`about:blank`), `status`, `title`, `detail`, `instance`; "Clients consuming problem details MUST ignore any
such extensions that they don't recognize". Source: https://www.rfc-editor.org/rfc/rfc9457.html (fetched
12 December 2026).

```json
{
  "type": "urn:slotsense:problem:slot-taken",
  "title": "Slot taken",
  "status": 409,
  "detail": "That time was just booked.",
  "instance": "/api/v1/appointments",
  "code": "SLOT_TAKEN",
  "request_id": "01JF0Q8W7C5X2N9T4V6B3K1M0H",
  "retryable": false,
  "alternatives": [{"start": "2027-01-14T04:30:00Z", "doctor_id": "0193f6c2-..."}]
}
```

- Domain and application code raise typed `ProblemError` subclasses (`VALIDATION_ERROR` 422,
  `UNAUTHENTICATED` 401, `REAUTH_REQUIRED` 401, `FORBIDDEN` 403, `ENTITLEMENT_REQUIRED` 403, `NOT_FOUND`
  404, `CONFLICT`/`SLOT_TAKEN` 409, `PRECONDITION_FAILED` 412, `RATE_LIMITED` 429, `UPSTREAM_UNAVAILABLE`
  503); one handler in `shared.errors` renders them; no handler builds JSON by hand.
- `type` is a stable URN per code (Proposed); `code` is upper snake case and catalogued in LLD 11.1;
  clients branch on `code`, never on `detail`.
- `detail` is plain English and never contains personal data, SQL, stack traces or upstream bodies. Field
  errors go in `errors[]` as `{pointer, code, message}` (JSON Pointer, for example `/patient/dob`).
- Unknown exceptions become 500 `INTERNAL` with only the request id; log `safe_exception_fields`.
- Webhook endpoints answer providers with the status the provider expects and an empty or minimal body,
  not problem details.
- **Transition:** Phase 1 answers `{"error": {"code", "message", "request_id", "details"}}`
  (`api/errors.py:33-39`) and `packages/api-client/src/client.ts` (`errorFromResponse`) parses only that. The web client learns
  both shapes first (frontend task, LLD 12.13), then endpoints switch one at a time, then the old parser
  goes. Never switch an endpoint the dashboard calls without the client change in the same release.
- **Open conflict (code strings only):** the backlog's criteria use lower-case codes in places
  (`feature_not_in_plan`, `forbidden`); the LLD uses `ENTITLEMENT_REQUIRED` and `FORBIDDEN`. Statuses
  agree. Ask before implementing such a criterion and record the decision in LLD 11.1.

## Status codes

| Case | Status and code |
|---|---|
| Created | 201 with `Location` |
| Accepted for async processing | 202 with a status resource |
| Validation failure, including unknown fields, wrong types and values outside the declared length, range or pattern (`P7-S10-AC1`) | 422 `VALIDATION_ERROR`, nothing written (Phase 1 also maps 400, `api/app.py:46-55`) |
| Not signed in / session ended; last MFA older than 5 minutes on a high-risk ("re-auth") endpoint (`P3-S09`) | 401 `UNAUTHENTICATED`; 401 `REAUTH_REQUIRED` |
| Role lacks the permission (`P3-S05-AC3`); CSRF mismatch (`reason: "csrf"`) | 403 `FORBIDDEN` |
| Feature not in the tenant's plan | 403 (code: see the open conflict above) |
| Tenant suspended | 403 `TENANT_SUSPENDED` |
| Object of another tenant, object outside the caller's branch or department scope, or does not exist | 404 `NOT_FOUND`, no tenant details; existence is never revealed (`P2-S10-AC2`, `E13-S02-AC6`) |
| Business conflict (slot taken, hold expired) | 409 |
| Same `Idempotency-Key` still running | 409 `IDEMPOTENCY_CONFLICT` with `Retry-After` |
| Same `Idempotency-Key`, different body; cursor from another endpoint or tenant | 422 `IDEMPOTENCY_KEY_REUSED`; 422 `INVALID_CURSOR` |
| `Idempotency-Key` missing; `If-Match` missing | 428 `IDEMPOTENCY_KEY_REQUIRED`; 428 `PRECONDITION_REQUIRED` |
| ETag mismatch | 412 `PRECONDITION_FAILED` |
| Locked account | 423 (Phase 1 `ACCOUNT_LOCKED`) |
| Rate limit; hard safety quota | 429 `RATE_LIMITED`; 429 `QUOTA_EXCEEDED`; both with `Retry-After` (RFC 9110) |
| Provider or HIS down, breaker open | 503 `UPSTREAM_UNAVAILABLE` (or a catalogued specific code such as `HIS_UNAVAILABLE`) |

## Pagination and filtering

- Cursor pagination on every list: `?limit=` (default 50, maximum 200) and `?cursor=`; response
  `{"items": [...], "next_cursor": "..." | null}`. The cursor is opaque base64url of the last row's sort key
  and id and carries no personal data. Totals only where cheap and needed (`?include=total`).
- Phase 1 `page`/`page_size` stays on legacy routes until R1 (LLD 7.8).
- Named filter parameters per endpoint, validated against an allow-list; `sort` accepts only listed keys.
  Times are RFC 3339 with an offset; dates are local dates in the branch's time zone.

## Idempotency-Key (LLD 6.6)

- Required on every creating, booking and money POST (catalogue column "Idem." = Key). "State" endpoints
  are transitions that are safe to repeat; "Natural" means PUT or DELETE semantics.
- Keys are 8 to 128 characters of `[A-Za-z0-9_-]`; the web client makes one UUID per user intent.
- Stored in Postgres `idempotency_keys`, unique on `(tenant_id, scope, key)`; scope = actor + method +
  route template; fingerprint = SHA-256 of the canonical JSON body. The row stores the status code and a
  reference to the created resource, **not the response body** (no personal data). A replay re-reads the
  resource and returns the original status with `Idempotent-Replayed: true` (Proposed).
- Two modes: **local** (key row in the same transaction as the business write) and **external** (key
  committed first as `in_progress` with a lease; the provider call carries a provider-side key derived
  from ours; a reconciliation job asks the provider after a crash).
- Keys expire after 24 hours (Proposed); `idempotency.purge` deletes them (LLD 8.5).
- Not verified: the status of the IETF Idempotency-Key header draft; follow its semantics, do not claim
  conformance.

## ETag and If-Match

- Mutable configuration and documents return `ETag: "<row_version>"`; `PATCH`/`PUT` require `If-Match`.
- Every update is conditional and bumps `version` in the same statement; zero rows updated means 412
  (LLD 1.7). Collections have no ETag. Rules spanning rows keep the Phase 1 row lock
  (`SELECT ... FOR UPDATE`).

## Rate-limit classes (LLD 7.2, Proposed BE-03)

Token buckets in Valkey keyed by class, tenant and principal; per-tenant overrides stored with the plan.

| Class | Applies to | Per principal | Per tenant |
|---|---|---|---|
| R | Staff and ops reads | 600 / min | 12,000 / min |
| W | Ordinary writes | 120 / min | 3,000 / min |
| M | Money, booking and identity writes | 30 / min | 1,000 / min |
| A | Sign-in, callback, re-authentication | 10 / min per client address (Phase 1, `api/app.py:38`) | none |
| O | Patient OTP start and verify | backlog `P8-S03-AC2` wins: 3 wrong attempts then a 15-minute block, at most 5 codes per number per hour (the LLD row still says 5 attempts) | per-tenant SMS ceiling |
| P | Patient public and session calls | 60 / min | 6,000 / min |
| AI | Anything that starts an LLM call | 20 messages / 60 s per conversation (Phase 1 `agent/rate_limit.py`) | plan token budgets |
| X | Exports and bulk imports | 5 / hour | 50 / day |
| S | SSE streams | 5 open streams per session | 2,000 per `api` task |
| H | Inbound webhooks | none | burst 50 / s per channel account; excess still accepted into the inbox |
| I | Internal voice tools | 30 / min per call | plan's concurrent-call limit |

If Valkey is unreachable, API limits fail open with a metric and an alert, but OTP and login limits fail
closed (LLD 6.7, Proposed). `RateLimit-Policy`/`RateLimit` headers follow an IETF draft: Not verified,
pin the draft version before relying on them.

## Security headers and request ids

- Every API response carries `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`,
  `Content-Security-Policy: default-src 'none'; frame-ancestors 'none'` and `Cache-Control: no-store`
  (`api/app.py:40-45`).
- `X-Request-ID` is accepted only if it matches `^[A-Za-z0-9-]{8,64}$`, otherwise generated, and echoed on
  the response (`api/app.py:37`, `146-160`); in Phase 2 it also goes into every problem body, log line,
  audit row and outbox event, and W3C `traceparent` propagates to SQS and outbound calls (LLD 7.2).
- Access logs record method, path (no query string), status and latency (`api/app.py:162-169`).
