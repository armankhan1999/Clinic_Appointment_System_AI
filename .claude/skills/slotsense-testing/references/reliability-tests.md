# Idempotency, concurrency, webhooks and failure tests

## Concurrency

Phase 1 already proves the pattern: `tests/integration/test_booking.py:117`
`test_ten_parallel_bookings_for_one_slot_create_exactly_one` fires parallel bookings with `asyncio.gather`
and asserts one success; `:131` proves one patient cannot exceed the limit in parallel. Copy this pattern
for every write with a uniqueness or quota rule:
- slot booking, rescheduling, waitlist offer acceptance (two patients accept the same freed slot);
- pay-to-confirm holds versus late payment webhooks;
- duplicate-record merges started by two staff members;
- usage metering under parallel messages (counted exactly once each);
- per-tenant quota reached by parallel requests.

Use separate sessions per task (`session_factory`), run at least 10 in parallel, and assert database state
with a fresh connection afterwards.

## Idempotency

- Same request with the same idempotency key twice: one effect, same response body, second call marked as
  a replay; different body with the same key: 409 or 422.
- Retries after a timeout between commit and response do not double-write.
- LangGraph approvals: resuming the same interrupt twice executes the action once (key from thread, node
  and action).
- Queue consumers: the same message delivered twice produces one effect (outbox and inbox tables, P4).

## Webhooks (one suite per provider)

| Case | Expect |
|---|---|
| Valid signature over the raw body | 200 within the 2 s budget; event stored once in the inbox |
| Body re-serialised (whitespace or key order changed) with the original signature | Rejected (proves raw-body verification) |
| Missing or wrong signature | 401 or 403; nothing stored; security log line without the payload |
| Same event ID delivered twice | One effect; second acknowledged as duplicate |
| Events out of order (for example `payment.captured` before `order.paid`, or WhatsApp `read` before `delivered`) | Final state correct |
| Payload for an unknown or inactive tenant account | Rejected; alert raised |
| Oversized payload (WhatsApp payloads can be up to 3 MB) | Accepted up to the provider's documented size; larger rejected |
| Provider retries after our 5xx | Processed once when it finally succeeds |
| WhatsApp Flows decrypt failure | HTTP 421 |

Provider facts and URLs: `slotsense-security` skill, `references/secure-coding-checklist.md`.

## External failure

For each provider adapter (LLM, WhatsApp, Telegram, Razorpay, ABDM, HIS, speech):
- timeout, 429, 5xx, malformed JSON, schema drift (unknown field, missing field);
- circuit breaker opens after the configured failures and closes after recovery;
- the user-facing result is the designed fallback (Phase 1: fallback reply with the clinic phone,
  `conversation/service.py:_fallback`), never a stack trace and never a half-finished write;
- the failure is logged with provider, tenant and request ID, and counted in metrics.

Fakes for these tests sit at the adapter boundary and return documented provider payloads; the service
and the adapter's own parsing are real.
