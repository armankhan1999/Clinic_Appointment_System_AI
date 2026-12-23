# Hospital payments runbook

What to do about a hospital's Razorpay connection, its webhooks and a gateway outage (E19-S01, E19-S03, E19-S10).
Design: backend LLD 10.9 and 7.3, security architecture CTL-35. Code: `apps/backend/src/clinic/payments/`.

Status: draft. The Razorpay adapter itself is not built (E19-S01-T01 waits for a Razorpay partner account), so
today only `PAYMENTS_GATEWAY_ADAPTER=local` (development) or `not_connected` runs. Steps that need the real
adapter say so.

**Rules**

- Never mark a payment paid by hand, in the console or in SQL. Only a verified capture (webhook, the status poll or
  reconciliation) or a cash or card payment recorded with its HIS receipt number marks one paid.
- Never copy a token, a webhook secret, a webhook body or a patient's details into a ticket or a chat. Write the
  tenant id, the gateway account id and the log event.
- A refund always goes back to the original payment. Never refund to an account or UPI id someone gives you.

## Configuration

| Variable | Process | What it is |
|---|---|---|
| `PAYMENTS_GATEWAY_ADAPTER` | api, worker | `not_connected` (default) or `local` (development and tests; refused in production) |
| `RAZORPAY_AUTH_BASE_URL`, `RAZORPAY_API_BASE_URL` | api, worker | Razorpay's sign-in and API addresses |
| `RAZORPAY_PARTNER_CLIENT_ID`, `RAZORPAY_PARTNER_CLIENT_SECRET` | api, worker | SlotSense's partner app (the secret is a secret) |
| `RAZORPAY_OAUTH_REDIRECT_URI` | api | The console's `/api/v1/payment-gateways/razorpay/callback` |
| `RAZORPAY_WEBHOOK_SECRETS` | gateway | The partner app's webhook secrets, current then previous |
| `HOOKS_BASE_URL` | api | Public webhook address; without it a connection registers no webhook |

A hospital's access and refresh tokens and its webhook secret are stored envelope-encrypted with the hospital's
data key (`payment_gateway_accounts`). Nobody, including operators, can read them back through any screen or API.

## Tokens and revocation (E19-S01)

- A finance admin connects Razorpay on **Payment settings** (`/settings/payments`). The browser goes to Razorpay
  and comes back with `?gateway=connected`, `failed` or `try_again`. Connecting and disconnecting need a sign-in
  within the last 5 minutes.
- The worker's `gateway_tokens.refresh` job runs daily at 03:00 and rotates each token 30 days before it expires.
  A refresh that times out waits for the next run (`payments_gateway_refresh_deferred`). A refresh the gateway
  refuses marks the account `error` and logs `payments_gateway_refresh_failed` at error level, which pages
  operations; bookings then follow the hospital's gateway-down rule until its finance admin connects again.
- When a hospital revokes our app in Razorpay, the `account.app.authorization_revoked` webhook disconnects the
  account at once: its tokens are wiped and new bookings follow the hospital's gateway-down rule.
- A disconnect keeps the webhook secret, so links sent before it can still be paid and refunds can still settle.
  The same daily job wipes the secret 24 hours after the last link has expired and the last refund has settled,
  and writes audit `payments.webhook_secret_retired`.

**A hospital says payments stopped after it changed something in Razorpay.** Look up its account in
`payment_gateway_accounts` (status and `revoked_at`, never the token columns). `revoked` means the app was revoked:
ask its finance admin to connect again on Payment settings.

## Webhooks (E19-S03)

Razorpay posts to `POST {HOOKS_BASE_URL}/v1/payments/razorpay/{gateway_account_id}` on the gateway process.

| Answer | Meaning | What to do |
|---|---|---|
| 200 | Stored once and handled | Nothing |
| 401 | Bad signature, the signed `account_id` is not this hospital's, or no hospital has this address | A burst of `security.webhook_signature_invalid` is someone probing: check the source in the access logs. A verified event for an unknown address is in `platform.unrouted_webhooks` |
| 413 | Body over the cap | None expected from Razorpay |
| 429 | More than 600 requests a minute from one source, or 20 address misses without a valid signature | Not expected from Razorpay. If Razorpay's own addresses get 429, raise it as an incident |

Razorpay retries a failed delivery and, by its documentation, disables a webhook that keeps failing for 24 hours
(Not verified for partner webhooks). A 401 for an unrouted address therefore needs fixing within a day.

**Webhooks went silent.** The worker's `payments.poll_pending` job (every 15 minutes) asks the gateway about every
open request older than 2 minutes, and a capture it finds confirms the booking (`payment_capture_found_by_poll`,
verified via `reconciliation`). When requests have been open for an hour and no webhook arrived for an hour, it
logs `payments_webhooks_silent` at error level, and the gauge `payments_webhook_silence` (seconds since the last
webhook, per tenant) keeps rising.

1. Check the gateway process is up and `/v1/payments/...` is reachable from outside.
2. Look for `security.webhook_signature_invalid` in the same window: a rotated secret that is not yet in
   `RAZORPAY_WEBHOOK_SECRETS` refuses every delivery. Add the new secret first, then remove the old one.
3. Check the webhook in the hospital's Razorpay dashboard is enabled (needs the Razorpay adapter and the hospital's
   help).
4. Payments are not lost meanwhile: the poll confirms them within 15 minutes.

## Gateway outage (E19-S10)

Each hospital's account has its own circuit breaker: five failed calls in a minute open it for that hospital only.

- While it is open, a booking that needs payment follows the hospital's rule on Payment settings: **Pay at counter**
  books the visit as `booked_pay_at_counter`, **Pause** refuses it with `PAYMENT_UNAVAILABLE`. No payment state is
  ever guessed.
- Requests already open still expire on time (`holds.expire`, every minute) and release their slots, even with the
  breaker open.
- A link that could not be cancelled stays marked; `payments.link_cancel_retry` (every 5 minutes) asks again, and
  the appointment takes no new request until the gateway confirms.
- Look for `payment_gateway_call_failed` with `unknown=true` (timeouts) by `gateway_account_id`. Many hospitals at
  once means Razorpay itself: check its status page and wait; the breakers close by themselves.

## Counter payments (E19-S05)

A cashier's counter QR is single use, for the visit's fee, and closes after the hospital's counter time (default 15
minutes). If the gateway does not answer, the request ends at once and the cashier can try again. Cash or card taken
on the HIS is recorded with the HIS receipt number (`verified_via = external`); the QR is then closed at the
gateway. A QR payment that still arrives after that is a duplicate: it is refunded in full automatically
(`payment_duplicate_refunded`) and listed for finance as a reconciliation gap.

## Daily reconciliation (E19-S08)

`payments.reconcile` runs every hour. From 06:00 in the hospital's zone it reconciles the previous local day for
each connected gateway account whose adapter has a settlement report, with that account's own token. One run row
per account and day (`reconciliation_runs`) holds the outcome; each gap is one `reconciliation_items` row in one
category (paid not booked, booked not paid, missing HIS receipt, amount mismatch, refund mismatch, settlement
differs, unknown payment).

- **Report API down.** The run is `failed` and is tried again at the next hourly runs, six times
  (`payments_reconciliation_report_unavailable` at warning). After the seventh attempt the day is `not_reconciled`
  and `payments_reconciliation_not_reconciled` is logged at error with `gateway_account_id` and `business_date`:
  this is the line SlotSense operations alert on. The finance manager sees the day as Not reconciled on the
  reconciliation screen. Not built yet: an email or in-app alert to the finance manager.
- **Re-run a business day.** Only a `failed` run is tried again by itself. To re-run a day that ended `completed`
  or `not_reconciled`, a database operator deletes that day's run row in a reviewed change (its items go with it,
  `ON DELETE CASCADE`); the next hourly run after 06:00 does the day again. Resolved items of the deleted run
  are lost with it, so export the run's CSV first.
- **Gateway without a settlement report** (the local adapter, and any gateway whose adapter says so): no run is
  made; its days wait for the settlement file the finance manager uploads (E19-S08-T09, not built yet).
- **Ageing.** An open gap older than two working days (Monday to Friday, less the hospital-wide closed holidays)
  is shown as aged on the screen and in the CSV.
- **Who closes a gap.** A person with `reconciliation.manage` (finance manager) assigns an owner and records a
  note; `recon.resolve` keeps actor, owner and note. The CSV export (`recon.export`) prefixes any cell a
  spreadsheet would read as a formula with `'`.
