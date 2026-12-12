# WhatsApp, Telegram, SMS and email

All facts verified 12 December 2026 (research note `security-compliance-integrations.md` section 9) unless
marked Not verified. Re-check before building.

## WhatsApp Cloud API

### Partner model

- **Tech Providers** have no credit lines; each client adds its own payment method and Meta bills the
  client; the Tech Provider bills separately for its service. **Solution Partners** have credit lines.
  Source: https://developers.facebook.com/docs/whatsapp/solution-providers
- Becoming a Tech Provider: Meta app with the WhatsApp use case, business verification, App Review (two
  screen recordings), Advanced access to `whatsapp_business_messaging` and
  `whatsapp_business_management` (without it, calls on accounts we do not own fail with error code 200).
  Source: https://developers.facebook.com/docs/whatsapp/solution-providers/get-started-for-tech-providers
- ADR-231 (Proposed in the HLD): SlotSense AI is a Meta Tech Provider using Embedded Signup v4; each
  hospital keeps its own account and number, billed in INR. Until the user decides it, build to it and
  keep the choice behind the adapter.

### Connecting a hospital (Embedded Signup)

- Build on **Embedded Signup v4**: "Embedded Signup v2 and v3 were deprecated on October 15, 2026".
- The flow returns `waba_id`, `phone_number_id` and a code; "You must exchange this code for a business
  token using a server-to-server call." Then register the number for Cloud API and subscribe our app to
  the customer's webhooks.
- Meta is splitting the WABA into a "WhatsApp account" and a "Messaging account"; existing `waba_id`
  values now denote Messaging account ids. Store both ids as opaque strings.
- Source: https://developers.facebook.com/docs/whatsapp/embedded-signup
- Store per tenant: business token (encrypted), `waba_id`, `phone_number_id`, display number (encrypted or
  masked), quality and messaging-limit status. Tenant resolution on inbound webhooks uses
  `phone_number_id`.

### Webhooks

- `X-Hub-Signature-256: sha256=<hex>`, HMAC-SHA256 over the payload with the App Secret; GET verification
  handshake. Source: https://developers.facebook.com/docs/graph-api/webhooks/getting-started
- Retries "with decreasing frequency ... for up to 7 days"; duplicates happen; payloads up to 3 MB; Meta
  recommends mTLS over IP allowlisting because its IPs change. Source:
  https://developers.facebook.com/docs/whatsapp/webhooks (the generic Graph page says 36 hours; the
  WhatsApp page is more specific).
- Not verified: an expected response time. Answer 200 immediately and process asynchronously.

### Flows endpoints

- 2048-bit RSA key pair per phone number; upload the public key with
  `POST /PHONE_NUMBER_ID/whatsapp_business_encryption` (`business_public_key`), "for each phone number".
- Request fields `encrypted_flow_data`, `encrypted_aes_key` (RSA/ECB/OAEPWithSHA-256AndMGF1Padding),
  `initial_vector`; payload AES-GCM with a 128-bit tag; response encrypted with the same key and the IV
  with all bits inverted, Base64; requests also carry `X-Hub-Signature-256`; answer HTTP 421 when
  decryption fails.
  Sources: https://developers.facebook.com/documentation/business-messaging/whatsapp/flows/guides/whatsapp-business-encryption/,
  https://developers.facebook.com/docs/whatsapp/flows/guides/implementingyourflowendpoint
- "aim to return a response in less than 1 second"; poor health can throttle a Flow to 10 messages per
  hour or block it. Source:
  https://developers.facebook.com/documentation/business-messaging/whatsapp/flows/guides/healthmonitoring/
- Design: Flow endpoints answer from data already in Postgres (no HIS or LLM calls inline); private keys
  in Secrets Manager or KMS-encrypted, one per tenant number.

### Throughput, limits and pricing

- Up to 80 messages per second by default per business number (inbound and outbound); error `130429`
  means over the limit. Source: https://developers.facebook.com/docs/whatsapp/throughput
- Messaging limits (250, 2,000, 10,000, 100,000, unlimited unique users outside the customer service
  window per rolling 24 h) are set per business portfolio and shared by its numbers. Source:
  https://developers.facebook.com/docs/whatsapp/messaging-limits
- Per-message pricing; outside the 24-hour customer service window only templates can be sent; service
  messages charged again from 1 Oct 2026 with 1,000 free delivered service messages per number per month.
  Source: https://developers.facebook.com/docs/whatsapp/pricing
- **INR billing:** every Messaging account in an eligible portfolio must be migrated to INR by
  **31 December 2026**; from 1 January 2027 Meta "will no longer deliver" messages from non-INR accounts.
  A Currency Migration API exists. This is an onboarding checklist item for every hospital. Same source.
- Design: the `notifications` consumer takes a token from a Valkey bucket per channel account before each
  send and returns the message with a short visibility delay when the bucket is empty (LLD 8.4); template
  management per tenant; metering per delivered message by category; human escalation path (Meta policy,
  brief section 7).

## Telegram

- Phase 1: `python-telegram-bot` 22.8 with long polling in the bot process (`hld-lld.md` A2). Phase 2 keeps
  Telegram as a channel and adds webhook mode through `gateway`.
- Not verified: Bot API webhook secret-token header name and retry behaviour. Read the Telegram Bot API
  docs before building webhook mode.
- The Telegram bot token is a secret that appears in request URLs; keep `httpx`/`httpcore` logging at
  WARNING (`apps/backend/src/clinic/observability.py:37-38`).

## SMS and email (fallback channels)

- Not verified in this research: SMS provider, India DLT template registration requirements, sender ids,
  TRAI rules for promotional versus transactional traffic, and the email provider (for example Amazon SES
  availability in `ap-south-1`). The compliance analyst and the architect decide; record the facts with
  sources before building.
- Same adapter interface and transport-neutral message model as WhatsApp; per-tenant sender identities;
  OTP messages never logged.
