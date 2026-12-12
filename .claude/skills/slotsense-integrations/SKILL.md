---
name: slotsense-integrations
description: Rules and verified provider facts for every SlotSense AI integration - the adapter interface, timeouts, retries and circuit breakers, the webhook inbox (verify signature on the raw body, dedupe on the provider event id, ack fast, process async), WhatsApp Cloud API (Embedded Signup v4, X-Hub-Signature-256, 7-day retries, Flows RSA keys, INR billing deadline), Telegram, SMS/email, LiveKit SIP telephony, Razorpay OAuth partner with Cashfree/PayU, ABDM V3 (client_credentials, X-CM-ID/X-HIP-ID, Fidelius), FHIR R4 NRCeS, HL7 v2 through Open Integration Engine 4.7.0, outbound webhooks, sandbox-first and contract testing. Use for ANY external system, webhook, channel, payment gateway, telephony, ABDM, HIS or connector work.
when_to_use: '"WhatsApp", "Meta", "Embedded Signup", "Flows", "Telegram", "SMS", "email", "webhook", "Razorpay", "Cashfree", "PayU", "payment link", "ABDM", "ABHA", "HIP", "Scan and Share", "FHIR", "HL7", "Mirth", "Open Integration Engine", "HIS", "LiveKit", "SIP", "Exotel", "Plivo", "connector", "outbound webhook"'
---

# Integrations for SlotSense AI

Every external system sits behind an adapter in `channels`, `payments` or `integration` (in each
context's `infra/`), is called with the tenant's own credentials, and fails without corrupting our data.
Provider facts below were verified on 12 December 2026 in `phase 2/source/research/`
(`security-compliance-integrations.md`, `data-ai-infra.md`, `cloud-aws-vertex.md`); each reference file
carries the URLs. Re-check a fact against the provider's current docs before you build on it, and mark
anything you could not verify. The LLD is authoritative for our side: 7.6 (webhook endpoints), 8.4 (inbox
queues), 8.5 (polling and token-refresh jobs), section 10 (adapters), and the sequences in 13.2-13.5 and
13.9.

## Non-negotiables

1. **Adapter boundary.** Business code calls a typed adapter interface (`typing.Protocol`); only the
   adapter knows the provider's HTTP API, payload shapes and error codes. Interface sketches in
   [references/adapter-and-resilience.md](references/adapter-and-resilience.md).
2. **Per-tenant credentials, never ours in their place.** Each hospital connects its own WhatsApp
   business account, its own Razorpay/Cashfree/PayU merchant account (Razorpay through OAuth: we never
   hold hospitals' API keys), its own ABDM facility link and its own HIS. Credentials and tokens are
   envelope-encrypted with KMS in Postgres (ADR-212); platform secrets (our Meta App Secret, Razorpay
   partner client secret, ABDM client secret) live in Secrets Manager.
3. **Every outbound call** has a timeout, bounded jittered retries only when idempotent, a circuit breaker
   per provider and tenant connection, and a user-facing fallback (`slotsense-backend-standards`).
4. **Webhook inbox** (ADR-209): verify the signature over the **raw body** with a constant-time compare,
   write `webhook_inbox` with a unique `(provider, provider_event_id)`, answer 2xx fast, process in
   `worker`. Duplicates and out-of-order delivery are normal. Flow in
   [references/webhook-inbox.md](references/webhook-inbox.md).
5. **Tenant from a verified routing key**, never from payload content (LLD 6.3, 7.6): WhatsApp
   `metadata.phone_number_id` in `channel_routes` after the signature check; Telegram, payment, HIS and
   SMS webhooks by the `{channel_account_id}`, `{gateway_account_id}` or `{connector_id}` path segment plus
   that account's secret or signature; ABDM by `X-HIP-ID` matched to a branch's HFR id. Unroutable events
   go to `platform.unrouted_webhooks` with an alert, never to a default tenant (`slotsense-multitenancy`).
6. **Money and identity are confirmed only by verified provider events or API reads**, never by the
   browser redirect or by an AI tool. Payments: confirmation by verified webhook, a status poller for open
   intents, and daily reconciliation; no funds held (ADR-218). A capture after the hold expired confirms
   the booking if the slot is still free, otherwise a full refund starts automatically
   (`E19-S03-AC4`). AI never initiates or approves refunds (`E19-S07-AC2`).
7. **No personal data in logs, metrics, traces or tickets.** Provider payloads are stored only in the
   inbox (encrypted if they carry personal data) with a retention class.
8. **Sandbox first.** Build and test against the provider's sandbox or test mode, with contract tests from
   recorded sandbox payloads; live calls only under the `live` pytest marker and with the user's
   agreement.

## Provider quick facts (details and sources in the reference files)

| Provider | Facts that shape the design | Reference |
|---|---|---|
| WhatsApp Cloud API | Embedded Signup **v4** (v2/v3 deprecated 15 Oct 2026); exchange the code for a business token server-to-server; `X-Hub-Signature-256` = HMAC-SHA256 with the App Secret; retries up to 7 days (duplicates); payloads up to 3 MB; Flows need a 2048-bit RSA key per phone number and < 1 s responses; 80 mps default per number; messaging limits per business portfolio; INR billing for every account by **31 Dec 2026** or delivery stops 1 Jan 2027 | [whatsapp-and-messaging.md](references/whatsapp-and-messaging.md) |
| Telegram, SMS, email | Telegram kept (Phase 1 long polling; webhook mode via `gateway`); SMS/email fallback; provider facts Not verified | [whatsapp-and-messaging.md](references/whatsapp-and-messaging.md) |
| Razorpay | OAuth Technology Partner; access token about 90 days, refresh 180 days and rotating; handle `account.app.authorization_revoked`; `X-Razorpay-Signature` over the raw body with the webhook secret; answer within **5 s**; retries 24 h then disabled; dedupe on `x-razorpay-event-id`; at-least-once, unordered | [payments.md](references/payments.md) |
| Cashfree, PayU | Secondary gateways behind the same adapter; facts Not verified | [payments.md](references/payments.md) |
| ABDM V3 | Gateway auth `client_credentials` (token about 20 min, `X-CM-ID`); per-facility routing by `X-HIP-ID`; Fidelius encryption (ECDH Curve25519, HKDF-SHA256, AES-256-GCM); Scan & Share token about 30 min; go-live = M1-M4, functional testing, CERT-In-empanelled WASA, NHA demo, HTC certificate, approval; "one facility, one HRP" risk | [abdm-fhir-hl7.md](references/abdm-fhir-hl7.md) |
| FHIR R4 / HL7 v2 | FHIR R4 with NRCeS profiles (IG version Not verified); HL7 v2 through Open Integration Engine **4.7.0** built into our own image (Docker Hub stops at 4.5.2) | [abdm-fhir-hl7.md](references/abdm-fhir-hl7.md) |
| LiveKit SIP | EC2 with host networking (not Fargate); SIP 5060 and RTP 10000-20000 public; cold transfer by SIP REFER, warm transfer by dial-and-move; Plivo and Vobiz have official guides keeping Indian calls in India; Exotel needs static-IP allowlisting, TCP 5070, 20 calls/min default | [telephony.md](references/telephony.md) |

## How to build an integration

1. Read the story, the LLD adapter section (LLD section 10), the security controls and the compliance
   notes (`slotsense-india-healthcare-compliance`) for the provider.
2. Confirm the provider facts you rely on against current docs; note the URL and date in the hand-off.
3. Write contract tests first: signature verification with known vectors (valid, tampered body, wrong
   secret, missing header), payload parsing from recorded sandbox payloads, error mapping, idempotency on
   replay, tenant resolution, timeout and breaker behaviour.
4. Implement the adapter, the inbox handler and the worker handler; keep provider types inside the
   adapter.
5. Run against the sandbox (marked `live`) when the user agrees; record scrubbed fixtures.
6. Add metrics (calls, latency, errors, breaker state per provider), alerts and a runbook entry (replay
   from DLQ, credential rotation, revoked authorization).

## HIS as master for slots (`E04-S04`, LLD 13.9)

Hold in the HIS, then confirm, store the HIS appointment id, and only then confirm to the patient (p95
under 3 s on the HIS sandbox). No answer within 8 s after 2 attempts: store the booking as `pending_his`
(never `confirmed`), tell the patient the hospital will confirm, create a front-desk work item, and retry
within 15 minutes. A failed confirm after a successful hold releases the hold with a compensating cancel
using the same idempotency key. The LLD's hold expiry (5 minutes) and confirm-timeout reconciliation are
separate timers; check that the status names match the LLD section 3 enum (`KNOWN-CONFLICTS.md` item 10).

## Outbound webhooks (to HIS and partners)

Per-tenant endpoint and secret; sign `timestamp + "." + body` with HMAC-SHA256 and send both in headers
(Proposed scheme; the LLD fixes header names);
include an event id for dedupe; retry with backoff to a DLQ; allow replay; only HTTPS; block private
address ranges to prevent SSRF (OWASP API7:2023). Details in
[references/adapter-and-resilience.md](references/adapter-and-resilience.md#outbound-webhooks).

## Review checklist

- [ ] Adapter interface typed; provider types do not leak into services.
- [ ] Signature verified on the raw body, constant-time; unique provider event id; ack within the limit.
- [ ] Tenant from the verified account; credentials encrypted; revocation handled.
- [ ] Timeouts, retries, circuit breaker, fallback; outcome-unknown reconciled.
- [ ] Contract tests and sandbox evidence; no personal data in logs or fixtures.
- [ ] Metering events for billable provider usage (messages, calls); runbook updated.
