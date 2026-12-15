# Data layer: API client, TanStack Query and rendering

## The API client (`packages/api-client/src/client.ts`)

Each app builds its own instance with `createApiClient` (`apps/web/lib/api/staff-client.ts`,
`apps/ops/lib/ops-client.ts`) and keeps its own session schema and CSRF token.

- `apiRequest(path, schema, options)` sends the request and validates the JSON with a zod schema; a
  mismatch throws `ApiError` code `BAD_RESPONSE` and is reported with the request id (`requestJson`).
- `apiRequestNoContent` for 204 responses.
- Default timeout 15 s (`DEFAULT_TIMEOUT_MS`), overridable with `timeoutMs`; callers pass `signal` from TanStack
  Query so cancelled queries abort.
- Errors are always `ApiError` (`@slotsense/api-client/errors`); `toApiError` wraps anything thrown.
- Endpoint functions live in `lib/api/endpoints.ts`, schemas in `lib/api/schemas.ts`. Components never
  call `fetch` directly.

Every new endpoint: zod schema for the response (strict enough to catch contract drift), endpoint
function, query key, unit test of the schema against a sample from the real API (no invented fields).
In Phase 2, schemas live in the shared `schemas` package (FE-03) and can be generated from the OpenAPI 3.1
document (ADR-222); the generator choice (`@hey-api/openapi-ts` or `orval`) needs a spike and the user's
approval before any dependency is added (Not verified in the LLD).

## Query keys and defaults (`apps/web/lib/query.ts`)

- One `queryKeys` object (`query.ts:8-26`); a key lists every input that changes the result
  (`["schedule", date]`, `["availability", doctorId, date]`). Add keys there, never inline arrays.
- Defaults (`query.ts:28-42`): `staleTime` 15 s, refetch on window focus, retry only transport and 5xx
  failures (never 4xx or `BAD_RESPONSE`), mutations never retried automatically.
- Live screens refresh every 30 s (`LIVE_REFRESH_MS`, `query.ts:5-6`) so new bot bookings appear within a
  minute (E6-S2-AC2).

Rules:

- After a mutation, invalidate exactly the keys it affects (for a booking: the schedule for that date,
  availability for that doctor and date, attention); prefer invalidation to hand-editing the cache unless
  the designer asks for optimistic UI.
- Optimistic updates only where the server outcome is near certain and reversible; always roll back on
  error and never optimistic for money, bookings or clinical data.
- Phase 2 keys are tenant- and branch-prefixed (LLD 12.10-12.12, Proposed), for example
  `qk.queue.room(tenantId, branchId, room)`, and the whole cache is still cleared on tenant switch and
  sign-out (`bff-session-and-security.md`).
- Lists use cursor pagination in Phase 2 (`useInfiniteQuery` or explicit "next" cursors); never fetch
  unbounded lists.

## Live updates (LLD 12.12, Proposed: Server-Sent Events)

Phase 1 polls every 30 s (`lib/query.ts:5-6`), too slow for "call next" or a waiting transfer. Phase 2:

- One `EventSource` per tab on `GET /api/v1/events?topics=...`; topics `queue:<branch>`, `inbox`,
  `calls`, `flags:<branch>`, `alerts:<branch>`, `payments`, `session`. The API checks every topic against
  tenant, role and branch scope and refuses unauthorized topics with 403 before the stream opens.
- Events carry ids and change types only (`appointment.changed`, `queue.token_changed`,
  `session.ended`, ...; the mapping from domain events is LLD 8.6). The client invalidates the matching
  query keys and refetches through REST, where every read is authorized as usual.
- The stream authenticates without extending the idle timer; on `session.ended` the client runs its
  normal 401 path.
- 15 s heartbeat, server recycle after 30 minutes, reconnect with `Last-Event-ID`, a 5-minute replay
  buffer, `event: resync` after a longer gap (refetch everything visible).
- After three failed reconnects in two minutes the tab drops to 30-second polling with
  `X-Background-Refresh` (`send` in `client.ts`) and says so in text.
- Not verified (LLD): CloudFront and ALB pass-through of `text/event-stream` without buffering, SSE
  through the Next.js dev rewrite, and the 2,000-stream load target.

## Server and client components

- Next.js 16 with `cacheComponents` and `partialPrefetching` on (`apps/web/next.config.ts`). Read
  `node_modules/next/dist/docs/` (caching, Server and Client Components, `proxy`) before choosing where
  data loads.
- Server Components render the shell; the browser owns live tenant data through TanStack Query (LLD
  12.10). Staff and patient data load through the API with the user's session; never call the backend
  from Server Components with a shared service credential.
- Mark components `"use client"` only where they need state, effects or browser APIs; keep large client
  bundles out of the first load.
- Errors: `app/error.tsx` and `app/global-error.tsx` exist; route segments that can fail independently get
  their own error boundary with a retry.
