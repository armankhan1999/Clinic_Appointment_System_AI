# Payment gateways (ADR-218)

Money flows straight from the patient to the hospital's own merchant account. SlotSense never collects
or settles funds: doing so would make us a Payment Aggregator, which needs RBI authorisation (net worth
₹15 crore at application, ₹25 crore by the end of the third year), per the RBI Master Direction
RBI/DPSS/2025-26/141 (https://www.rbi.org.in/Scripts/BS_ViewMasDirections.aspx?id=12896, fetched 12
December 2026).

## Razorpay (primary)

Facts verified 12 December 2026 (`security-compliance-integrations.md` section 10).

### OAuth Technology Partner model

Sources: https://razorpay.com/docs/partners/technology-partners/onboard-businesses/integrate-oauth/ and
https://razorpay.com/docs/partners/technology-partners/onboard-businesses/integrate-oauth/integration-steps/

- Requires Technology Partner status. Authorize at `https://auth.razorpay.com/authorize` with `state` for
  CSRF; scopes include `read_only` and `read_write`; token exchange at `POST https://auth.razorpay.com/token`.
- Access token "expires every 90 days" (sample `expires_in` 7862400 s); refresh token expires 180 days
  after issue and rotates on use.
- API calls use `Authorization: Bearer <ACCESS_TOKEN>` instead of key id and secret, server-to-server only;
  a `public_token` is used for Checkout.
- Revoke at `POST https://auth.razorpay.com/revoke`; merchants can revoke from their dashboard; subscribe to
  `account.app.authorization_revoked`.
- Production clients are live-mode only and need HTTPS redirect URIs.
- Not verified: whether `read_write` covers the Subscriptions and Payment Links APIs on a merchant's behalf.

### Webhooks

Sources: https://razorpay.com/docs/webhooks/validate-test/, https://razorpay.com/docs/webhooks/best-practices/

- `X-Razorpay-Signature`: HMAC-SHA256 of the raw body with the webhook secret (separate from API keys).
- `x-razorpay-event-id` is unique per event: dedupe on it.
- Non-2xx is a failure; 5-second response window; exponential backoff for 24 hours from event creation,
  then the webhook is disabled and an alert email is sent; at least once; order not guaranteed; ports 80
  and 443 only.

### Payment Links (UPI-only constraints)

Source: https://razorpay.com/docs/api/payments/payment-links/create-upi/

- `upi_link: true`; INR only; no partial payments; **not supported in Test Mode**; `reference_id` unique
  (max 40 characters, reuse returns 400); `expire_by` at least 15 minutes and at most 6 months ahead;
  minimum 100 paise.
- Design: `reference_id` derived from our payment intent id (idempotency); amounts in paise end to end;
  UPI-only links need a live-mode test plan because the sandbox cannot exercise them.

### Subscriptions (our own SaaS billing, ADR-219)

- Cards, UPI AutoPay and eMandate; usage-based billing and add-ons supported.
  Source: https://razorpay.com/docs/payments/subscriptions/
- Not verified: UPI AutoPay amount limits and pre-debit notification rules (RBI e-mandate rules).

### Route

Split settlements exist but have RBI-driven eligibility (turnover thresholds and a direct-service
requirement). Defer; do not design flows that depend on it. Source: https://razorpay.com/docs/payments/route/

## Cashfree and PayU (secondary)

Not verified in this research: their partner/OAuth models, webhook signature schemes, retry windows and
event ids. Research and record them with sources before building the adapter; the adapter interface and
the inbox rules stay the same.

## Flow rules (backlog E19 wins on behaviour; LLD 13.3 and 8.5 on mechanics)

1. A payment intent row (tenant, amount in paise from the fee master, purpose, linked booking, status,
   idempotency key) is created before any gateway call. Payments open the gateway's hosted page; no gateway
   script runs on our pages (Proposed FE-02).
2. The gateway link or order is created with the intent id as the idempotency reference (`reference_id`
   for Razorpay Payment Links).
3. **Only a verified webhook or a gateway API read moves the intent to paid.** The browser redirect only
   shows "we are confirming your payment". A captured amount that differs from the intent does not confirm
   the booking and raises an `amount_mismatch` gap for finance (`E19-S03-AC5`).
4. Pay-to-confirm holds: tenant-configurable 15-30 minutes, because a gateway link cannot expire in under
   15 minutes (`E19-S09-AC1`); the scheduler's `holds.expire` job releases unpaid holds (LLD 8.5).
5. **Late payment** (`E19-S03-AC4`, `KNOWN-CONFLICTS.md` item 2): a capture that arrives after the hold
   expired confirms the booking if the slot is still free; otherwise a full refund to the original method
   starts automatically (deterministic code, not AI), the patient is told, and the case appears in
   reconciliation.
6. Out-of-order events (refund before capture) are applied in gateway-timestamp order; the early event is
   parked for retry; processing failures retry 5 times with jittered backoff, then go to the DLQ for
   replay that applies the event exactly once (`E19-S03-AC6`).
7. A status poller covers missed or disabled webhooks. Backlog `E19-S03-AC7`: every 15 minutes for every
   open intent; LLD 8.5 `payments.poll_pending`: every 5 minutes for intents pending over 10 minutes. The
   two differ: test against the backlog's criterion and flag the LLD.
8. Refunds: a cashier requests within the tenant's rule (amount computed by the rule against the original
   payment id; no field to send money elsewhere); outside the rule a Finance manager approves; AI never
   initiates or approves refunds; idempotency key = refund request id; total refunded never exceeds the
   capture; a 10 s gateway timeout leaves the refund Pending and polled; audit `refund.request`,
   `refund.approve`, `refund.processed` (`E19-S07-AC1`..`AC5`).
9. Daily reconciliation per gateway account compares gateway payments, refunds and settlements with our
   records and HIS receipts, and lists each mismatch under one category (`E19-S08-AC2`).
10. Razorpay OAuth tokens are refreshed by the daily `gateway_tokens.refresh` job when older than 60 days;
    a failed refresh alerts the tenant's finance admins (LLD 8.5).
11. Card data never touches our systems.
