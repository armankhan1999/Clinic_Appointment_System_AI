# The webhook inbox (ADR-209)

Inbound webhooks land on the hooks host (`/v1/<provider>/...`), served only by the `gateway` process,
which connects as `clinic_gateway` (INSERT on the inbox only, 2 s statement timeout). LLD 7.6 lists every
endpoint with its verification, dedupe key and answer. Each handler does the same five things.

```
provider --> gateway: read raw body (size cap, 413 above it) --> verify signature (constant time)
                       --> resolve tenant from the routing key (T6 lookup; unknown -> platform.unrouted_webhooks)
                       --> INSERT webhook_inbox (provider, provider_event_id UNIQUE, tenant, sealed body)
                           ON CONFLICT DO NOTHING
                       --> try to enqueue a pointer (0.5 s budget) --> answer 2xx
scheduler: inbox.sweep re-enqueues rows still 'received' after 60 s
worker  <-- inbox-messaging / inbox-payments / inbox-integration --> idempotent handler under the tenant's RLS
```

## Rules

1. **Raw body.** Read `await request.body()` before any JSON parsing; providers sign the exact bytes.
   Razorpay: "Do not parse or cast the webhook request body"
   (https://razorpay.com/docs/webhooks/validate-test/).
2. **Constant-time comparison** with `hmac.compare_digest` (Phase 1 compares CSRF tokens this way,
   `docs/architecture/hld-lld.md` B9). Reject with 401 or 403 and a log line with the provider and reason
   only.
3. **Dedupe** on the provider's event id: unique `(provider, provider_event_id)`. A duplicate answers 2xx
   without enqueueing again.
4. **Ack fast.** No outbound calls, no heavy work in `gateway`. Limits: Razorpay 5 s; WhatsApp states no
   timeout, so answer immediately; `NFR-PERF-5`: p99 under 2 s from receipt to 2xx for every provider.
5. **Process async** in `worker`; handlers are idempotent and tolerate out-of-order delivery (compare
   provider timestamps or status precedence before applying a state change). A correctly signed payload
   that does not match the provider's schema is stored as `rejected_schema`, acknowledged so the provider
   stops retrying, and alerted; no business table changes (`P7-S10-AC2`).
6. **Payload storage.** The body is sealed with the tenant's data key before insert (LLD 7.6) and kept only
   as long as processing and replay need, under its retention class (`webhook_inbox.purge`, LLD 8.5);
   never logged. Sensitive fields that must never be stored (for example an ABHA OTP entered in a WhatsApp
   Flow) are stripped before the inbox row is written.
7. **Size.** WhatsApp payloads can be up to 3 MB (https://developers.facebook.com/docs/whatsapp/webhooks);
   set the gateway body limit per route accordingly and reject larger bodies.
8. **Replay.** Operators can re-run a failed inbox row through the handler; the handler's idempotency
   makes replay safe.

## Provider specifics

| Provider | Signature | Event id for dedupe | Retries |
|---|---|---|---|
| WhatsApp (Meta) | `X-Hub-Signature-256: sha256=<hex>`, HMAC-SHA256 of the payload keyed with the **App Secret**; GET handshake with `hub.mode=subscribe`, `hub.challenge`, `hub.verify_token` (https://developers.facebook.com/docs/graph-api/webhooks/getting-started) | message id or status id inside the payload (one webhook can carry several) | "up to 7 days", "can result in duplicate webhook notifications" (https://developers.facebook.com/docs/whatsapp/webhooks) |
| WhatsApp mTLS (optional) | Meta client certificate; trust `meta-outbound-api-ca-2025-12.pem`, check CN `client.webhooks.fbclientcerts.com`; Meta recommends mTLS over IP allowlists | | |
| Razorpay | `X-Razorpay-Signature`, HMAC-SHA256 of the raw body keyed with the **webhook secret** (not the API key secret) | `x-razorpay-event-id` header | exponential backoff for 24 hours, then the webhook is disabled; 5 s window; at least once, order not guaranteed (https://razorpay.com/docs/webhooks/best-practices/) |
| ABDM gateway callbacks | Bearer-authenticated gateway calls; `REQUEST-ID` and `TIMESTAMP` headers; `X-HIP-ID` per facility (NHA wrapper code) | `REQUEST-ID` (Not verified as the dedupe key in V3 docs) | Not verified |
| Telegram (webhook mode) | Per-account secret set with `setWebhook` `secret_token`, compared in constant time; path `/v1/telegram/{channel_account_id}` (LLD 7.6). Not verified: the name of the header Telegram sends it in | `update_id` | Not verified |
| Cashfree, PayU | Not verified | Not verified | Not verified |

Because Razorpay disables a webhook after 24 hours of failures, payments also reconcile by polling the
gateway daily (ADR-218), so a missed webhook never leaves a booking wrongly unpaid or paid.

## Tests

- Valid signature accepted; one changed byte, wrong secret, missing header, wrong algorithm prefix
  rejected.
- Duplicate delivery stored once and processed once.
- Unknown account (no tenant mapping) stored in `platform.unrouted_webhooks` and alerted, never
  assigned to a default tenant; a bad signature answers 401, writes nothing to business tables, and logs
  the security event `security.webhook_signature_invalid` with a `reason` (the single name fixed by backend
  LLD 11.1; `E19-S03-AC2` writes it `webhook.signature_invalid`). It goes to the security log only, never a
  database row (decision log D-60).
- Out-of-order events (for example "failed" after "captured") do not regress state.
- Gateway answers within the budget under load (no outbound calls on the path).
