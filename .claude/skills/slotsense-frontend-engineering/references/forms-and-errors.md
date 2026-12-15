# Forms, validation and error handling

## Forms

- `react-hook-form` 7.91.0 with `zod` 4.6.7 through `@hookform/resolvers` 7.0.1 (`apps/web/package.json`).
- Form schemas live in `lib/validation/` (`forms.ts`, `schedule.ts`) and mirror the server's limits
  (lengths, formats, ranges). The server stays the authority; the client schema exists for fast feedback.
- Example of a client rule matching the server: time zones validated with `Intl.DateTimeFormat`
  (`lib/validation/forms.ts:153`, `175`).
- Every input has a visible label, an error message tied with `aria-describedby`, and focus moves to the
  first invalid field on submit.
- Disable the submit button while a write is in flight and ignore repeated submits; keep the user's input
  after any error.

## Server validation errors

- The server is authoritative. Phase 1: 422 `VALIDATION_ERROR` names fields in `details.fields` using
  FastAPI locations such as `body.patient.full_name`; `applyApiFieldErrors(error, setError, map)` marks the
  mapped form fields and focuses the first (`packages/api-client/src/field-errors.ts:25-33`); unmapped fields fall back to
  a form-level message.
- Phase 2 (LLD 12.13): the same helper reads RFC 9457 `errors[].pointer` (JSON Pointer, for example
  `/patient/dob`) as well, during the move from the Phase 1 envelope. Schemas come from the shared
  `schemas` package, so the browser checks the shapes the API declares.
- Keep the `map` next to the form and test it (`tests/unit/field-errors.test.tsx` is the pattern).

## Error mapping (LLD 12.13; codes owned by LLD section 11)

The client parses both the Phase 1 envelope and problem details. The user sees the catalogue message for
the `code`, in their language; the server's `detail` is used only for codes the catalogue does not know
and never for 5xx. The request id is always shown as "Support reference".

| Code (status) | UI behaviour |
|---|---|
| `VALIDATION_ERROR` (422) | Mark fields, focus the first |
| `UNAUTHENTICATED` (401) | Clear the cache, go to sign-in with `next` (handled by the client) |
| `REAUTH_REQUIRED` (401) | Re-authentication redirect, then retry the action |
| `FORBIDDEN` (403) | No-access state; a CSRF reason is refreshed and retried once (`execute` in `client.ts`) |
| `FEATURE_NOT_IN_PLAN` (403) | Plan state with the admin contact; `feature` in the body is the feature's code. During an outage `detail` says the plan cannot be confirmed right now, so show `detail` |
| `TENANT_SUSPENDED` (403) | Full-page state |
| `NOT_FOUND` (404) | "Not found or no longer available"; also returned for another tenant's or another branch's ids, so ids cannot be probed |
| `SLOT_TAKEN` / `SLOT_UNAVAILABLE` / `HOLD_EXPIRED` (409) | Show the alternatives, keep the form; back to the slot step with patient details kept |
| `IDEMPOTENCY_CONFLICT` (409) | Wait, then refetch |
| `PRECONDITION_FAILED` (412) | "Someone else changed this"; keep input, offer reload |
| `OTP_INVALID` / `OTP_EXPIRED` (400), `OTP_LOCKED` (429) | Attempts left shown; resend after the cooldown (3 wrong attempts, 15-minute block, `P8-S03-AC2`) |
| `QUOTA_EXCEEDED` / `RATE_LIMITED` (429) | "Too many requests"; respect `Retry-After` |
| `HIS_UNAVAILABLE` (503) | "The hospital system isn't answering"; retry with the same idempotency key |
| 5xx | "Something went wrong" plus the support reference; retry allowed for reads |
| `TIMEOUT` / `NETWORK_ERROR` (client) | **Outcome unknown** (below) |
| `BAD_RESPONSE` | Treat as a server error; it is already reported |

Messages come from the message catalogue (i18n) and never show stack traces, SQL or provider errors.
Error copy and placement follow the designer's spec. Codes marked new in LLD 12.13 stay Proposed until
LLD section 11 confirms them.

## Outcome unknown

`isOutcomeUnknown(error)` is true when a request got no HTTP answer (timeout or dropped connection)
(`packages/api-client/src/errors.ts:86-92`). For a write the server may have done it, so:

1. Tell the user "We could not confirm this. Check before trying again."
2. Refetch the affected data (for a booking, the patient's appointments for that day).
3. If the change is there, show success; if not, let the user retry with the **same** idempotency key.

`tests/unit/unknown-outcome.test.tsx` is the existing pattern.

## Idempotency and concurrency (Phase 2, ADR-222, LLD 12.11)

- Creating, booking and money POSTs carry an `Idempotency-Key` (8-128 characters of `[A-Za-z0-9_-]`,
  LLD 6.6). Generate it once per user intent (`crypto.randomUUID()` when the form opens or on first
  submit), keep it in component state for retries of that same intent, and create a new key only when the
  user starts a new intent. Nothing about money or bookings is optimistic (LLD 12.11).
- Editable shared records return an `ETag`; send it back as `If-Match` on update; handle 412 as above.
- Mutations are never retried automatically (`lib/query.ts:40`); retries are user actions.

## Money, dates and identifiers in forms

- Money is entered and shown in rupees, sent and stored in paise (integers). Convert once at the form
  boundary and test the conversion with values like 0, 1, 99.99, 100000.
- Appointment times come from the API's clinic-time labels; the client does not convert time zones for
  appointments (`lib/dates.ts:1-5`).
- Phone numbers are normalised to E.164 before submit; never put a phone number in the URL.
