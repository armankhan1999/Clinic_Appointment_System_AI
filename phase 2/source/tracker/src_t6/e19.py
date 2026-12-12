"""E19 Billing and payments, UPI first, through each hospital's own gateway account (R2).

Adapters follow backend LLD 10.9 (final): PaymentGateway port, Razorpay partner OAuth,
signed webhooks into webhook_inbox, one payment state machine, per-tenant breaker.
Money is integer paise; SlotSense never holds funds (ADR-218).
"""

from common import A11Y, PW_WEB, QA_BASE, Epic

EPIC = Epic("E19")
PAY = "apps/backend/src/clinic/payments"
RZP = f"{PAY}/infra/razorpay.py"
QA_PAY = (
    f"{QA_BASE}; Razorpay replaced only at the adapter boundary by a fake that records calls "
    f"and plays back sandbox fixtures"
)

# ---------------------------------------------------------------- S01 partner OAuth
s = EPIC.story("S01")
s.t("int", "INT", "INT", 8,
    "Implement the Razorpay partner OAuth part of the `PaymentGateway` adapter",
    f"`{RZP}` implementing `authorize_url`, `exchange_code`, `refresh` and `revoke` of the "
    f"`PaymentGateway` port in `{PAY}/app/ports.py` (backend LLD 10.9): authorize at "
    f"`https://auth.razorpay.com/authorize` with scope `read_write` and the given state, exchange at "
    f"`POST https://auth.razorpay.com/token`, refresh token rotated on use, revoke at "
    f"`POST https://auth.razorpay.com/revoke`. Calls go through the `razorpay.call` CallPolicy in "
    f"`shared/http.py` (10 s timeout). Partner client ID and secret from `RAZORPAY_PARTNER_CLIENT_ID` "
    f"and `RAZORPAY_PARTNER_CLIENT_SECRET` (11.2). Contract tests against recorded sandbox responses. "
    f"Not verified: whether `read_write` covers links, QR and refunds. Done when: AC1, AC2 and AC4 "
    f"adapter behaviour passes in `apps/backend/tests/integration/payments/test_razorpay_oauth_adapter.py`.",
    [1, 2, 4], ["E19-S02:db", "P4-S05", "P1-S07"])
s.t("be", "BE", "BE", 8,
    "Build the connect and callback flow with a session-bound single-use state and encrypted tokens",
    f"`{PAY}/app/gateway_accounts.py` and routes `POST /api/v1/payment-gateways/razorpay/connect` "
    f"(FIN or CA, step-up P3-S09, Idempotency-Key) and `GET /api/v1/payment-gateways/razorpay/callback` "
    f"(backend LLD 7.3). State: random, stored hashed with the staff session ID in Valkey for 10 "
    f"minutes and deleted on first use; missing, reused or foreign state stores nothing, shows "
    f"Connection failed and records security event `payments.oauth_state_invalid`. The code is "
    f"exchanged server-side; access and refresh tokens are envelope-encrypted with the tenant KMS key "
    f"under encryption context purpose `provider_token` (BE-33) into `payment_gateway_accounts`, never "
    f"returned by `GET /api/v1/payment-gateways`; the merchant name is shown as Connected; a token "
    f"call timeout or error stores nothing and returns Try again. The merchant mapping is written to "
    f"`channel_routes` through the platform function. Audit `payments.gateway_connect`. Other roles "
    f"get 403 `FORBIDDEN`, another tenant 404. Done when: AC1, AC2, AC3, AC6 and AC7 (token isolation) "
    f"pass in `apps/backend/tests/integration/payments/test_gateway_connect.py`.",
    [1, 2, 3, 6, 7], [":int", "P3-S09", "P2-S03", "P2-S07"])
s.t("life", "BE", "BE", 6,
    "Refresh gateway tokens daily and disconnect on revocation within one minute",
    f"`gateway_tokens.refresh` daily job in `{PAY}/jobs.py` (backend LLD 8.5): refresh tokens older "
    f"than 60 days so refresh happens at least 7 days before the 90-day expiry, store the rotated "
    f"refresh token, row version guards the race; a failed refresh alerts the finance manager and "
    f"SlotSense operations and puts the tenant on its E19-S10 fallback. The "
    f"`account.app.authorization_revoked` event, applied through the E19-S03 inbox handler, sets the "
    f"account `revoked` within 1 minute, blocks new intents with 409 `GATEWAY_NOT_CONNECTED`, lists "
    f"open intents for the cashier and writes audit `payments.gateway_disconnect`. Token values are "
    f"added to the structlog redaction list. Done when: AC4 and AC5 pass in "
    f"`apps/backend/tests/integration/payments/test_gateway_token_lifecycle.py` with a frozen clock.",
    [4, 5], [":be", "E19-S03:sm", "E19-S10:be"])
s.t("fe", "FE", "FE", 3,
    "Add gateway connection hooks with redirect, step-up and outcome states",
    "`apps/web/features/payments/api.ts`: connect mutation that follows the returned authorize URL "
    "with a full-page redirect, step-up handling for STEP_UP_REQUIRED without losing state, gateway "
    "list and disconnect. Done when: AC1 and AC6 data paths are covered by Vitest tests.",
    [1, 6], [":be"])
s.t("ui", "FE", "UI", 4,
    "Build the gateway connection section of the payments settings page",
    f"`apps/web/app/(staff)/settings/payments/page.tsx`: Connect Razorpay button, Connected with "
    f"merchant name and last verified time, Disconnected, Try again and Connection failed states; no "
    f"field anywhere for a key ID or secret. Meets {A11Y}. Done when: AC1, AC2, AC3 and AC7 pass in "
    f"`apps/web/tests/e2e/payments-connect.spec.ts` with axe-core.",
    [1, 2, 3, 7], [":fe"])
s.t("sec", "SEC", "SEC", 4,
    "Security review of partner OAuth, token storage and tenant isolation (ASVS L3)",
    "Review against ASVS 5.0.0 Level 3 for the payments module: state binding and single use, code "
    "exchange server-side, KMS envelope encryption with purpose context, no token in APIs or logs, "
    "step-up on connect and disconnect; verifies CTL-32, CTL-40, CTL-41, CTL-10 and CTL-16 (tenant A "
    "tokens unusable in a tenant B context). Done when: the review note marks these verified for AC1, "
    "AC3, AC5 and AC7 with no open high finding.",
    [1, 3, 5, 7], [":be", ":life"])
s.t("doc", "DOC", "INT", 2,
    "Add Razorpay variables to `.env.example` and the token and revocation runbook",
    "Add `RAZORPAY_AUTH_BASE_URL`, `RAZORPAY_API_BASE_URL`, `RAZORPAY_PARTNER_CLIENT_ID`, "
    "`RAZORPAY_PARTNER_CLIENT_SECRET` and `RAZORPAY_OAUTH_REDIRECT_URI` (backend LLD 11.2) to the "
    "root `.env.example` with placeholders; add runbook entries for refresh failure and merchant "
    "revocation to `docs/operations/runbook.md`; add the gateway endpoints to `docs/api/staff-api.md`. "
    "Done when: AC4 and AC5 operating steps are documented and the env names match 11.2.",
    [4, 5], [":life"])
s.qa(6, "Automate E19-S01 acceptance tests for gateway connection",
     f"{QA_PAY}; {PW_WEB}. Cases: authorize URL with read_write and session-bound state, no key "
     f"fields, code exchange and encrypted storage, 10 s timeout stores nothing, missing, reused and "
     f"foreign state, refresh 7 days before expiry with rotation, revocation within 1 minute with "
     f"audit, 403 and 404 cases, tokens absent from logs, tenant B cannot read or use tenant A "
     f"tokens, keyboard, contrast and axe checks in English and Hindi. Done when: AC1-AC7 are automated and green in CI.",
     [":ui", ":life"])

# ---------------------------------------------------------------- S02 pay to confirm
s = EPIC.story("S02")
s.t("db", "DB", "DB", 6,
    "Create the core payments tables of revision 0025",
    "Alembic revision in the 0025 group: `payment_gateway_accounts`, `payment_intents`, `payments`, "
    "`payment_events` (T5), `refunds` with `refunds_total_guard` and `ck_refunds_two_person`, and "
    "`payment_receipts`, as in data LLD 3.12, RLS T1 with FORCE, integer paise checks, "
    "`ux_payment_intents_idempotency`, and `payments.verified_via` values webhook, reconciliation "
    "and `external` (cash or card taken on the HIS, E19-S05-AC3). Reversible. Done when: AC1-AC3 "
    "storage rules hold in `apps/backend/tests/integration/payments/test_payments_schema.py` (same "
    "key unique, amount >= 100 paise, refund total guard, tenant B insert refused 42501).",
    [1, 2, 3], ["P2-S04", "E01-S03"])
s.t("be", "BE", "BE", 8,
    "Create pay-to-confirm intents idempotently from the fee master",
    f"`{PAY}/app/intents.py:create_intent` and `POST /api/v1/payment-intents` (Idempotency-Key): the "
    f"amount comes from `org.contracts.FeeMaster.fee_for` (E09-S02), never from the client; "
    f"`scheduling.contracts.Booking` creates the appointment as `pending_payment` with a "
    f"`slot_holds` row of kind payment for the tenant window (default 15 minutes); the intent ID is "
    f"the gateway reference. Same key returns the same intent and link; same key with another amount "
    f"returns 409 `IDEMPOTENCY_CONFLICT` (`request_hash`). Enabling pay-to-confirm for an emergency "
    f"department is refused with 422 `EMERGENCY_NOT_GATED` (`{PAY}/domain/rules.py`). Audit "
    f"`payment.intent_create` per attempt; another tenant's intent returns 404. Done when: AC1, AC2, "
    f"AC6 and AC7 (audit, 404) pass in `apps/backend/tests/integration/payments/test_intents.py`.",
    [1, 2, 6, 7], [":db", "E09-S02", "E19-S09:be", "P4-S01"])
s.t("int", "INT", "INT", 6,
    "Create and cancel Razorpay UPI payment links with retries on the same reference",
    f"`{RZP}` `create_link` and `cancel_link`: `reference_id` = intent ID, `expire_by` = hold "
    f"expiry (at least 15 minutes ahead), INR, `upi_link: true`, amount in paise; 10 s timeout, up "
    f"to 3 retries with the same reference; a 400 for a duplicate reference fetches the existing link "
    f"instead of creating another (backend LLD 10.9). Not verified: the fetch-by-reference and "
    f"link-cancel endpoints. Done when: AC1, AC2, AC4 and AC7 adapter behaviour passes in "
    f"`apps/backend/tests/integration/payments/test_razorpay_links.py`.",
    [1, 2, 4, 7], ["E19-S01:int"])
s.t("hold", "BE", "BE", 6,
    "Confirm bookings only from verified captures and expire unpaid holds",
    f"Link creation after the intent row is committed; on 3 failed attempts the hold is released and "
    f"the patient is told to try again. The `holds.expire` job (backend LLD 8.5) moves unpaid "
    f"`pending_payment` appointments to `hold_expired`, cancels the link at the gateway, releases the "
    f"slot and tells the patient the booking was not completed. Only the E19-S03 state machine moves "
    f"`pending_payment` to `booked`, on captured 80000 paise with the same reference; "
    f"the patient payment page (`GET /api/patient/v1/payments/current`, built in P8-S06-T01) reads "
    f"this stored status, so a browser redirect changes nothing. Done when: AC3, AC4 and AC7 pass in "
    f"`apps/backend/tests/integration/payments/test_pay_to_confirm.py` with a frozen clock.",
    [3, 4, 7], [":be", ":int", "E19-S03:sm"])
s.t("ai", "AI", "AI", 3,
    "Give the assistant a read-only `payment_status` tool that reports webhook-confirmed status",
    "`apps/backend/src/clinic/assistant/tools/payments.py` in the payments_estimates subgraph: "
    "returns only the stored status of the conversation's own intent; no tool can change a payment; "
    "wording rendered by code (Waiting for confirmation, Paid). Grounding eval cases added: asked "
    "whether a payment went through with no webhook, the reply never says paid. Done when: AC5 passes "
    "in `apps/backend/tests/integration/assistant/test_payment_status_tool.py` and the grounding "
    "suite stays at 0 ungrounded values.",
    [5], [":hold", "E10-S01", "P6-S06"])
s.t("sec", "SEC", "SEC", 3,
    "Security review of pay-to-confirm amount integrity and idempotency (ASVS L3)",
    "Review: server-side amount from the fee master in paise, intent stored before the link, same "
    "key different amount refused, confirmation only on a matching verified capture, tool allowlist "
    "has no payment write; verifies CTL-35, CTL-24, CTL-26 and CTL-48. Done when: the review note "
    "marks these verified for AC1, AC2, AC3 and AC5 with no open high finding.",
    [1, 2, 3, 5], [":hold", ":ai"])
s.t("doc", "DOC", "BE", 2,
    "Document pay-to-confirm in the patient and staff API docs",
    "Add the pay-to-confirm fields of the `POST /api/patient/v1/appointments` response (intent, "
    "link, hold expiry) to `docs/api/patient-api.md` (the payment page endpoints are documented by "
    "P8-S06-T07), and `POST /api/v1/payment-intents` with `IDEMPOTENCY_CONFLICT` and "
    "`EMERGENCY_NOT_GATED` to `docs/api/staff-api.md`. Done when: AC1, AC2 and AC6 contracts are "
    "documented.",
    [1, 2, 6], [":hold"])
s.qa(8, "Automate E19-S02 acceptance tests for pay-to-confirm",
     f"{QA_PAY}. Cases: 80000 paise intent and 15-minute hold, idempotent retry and 409 on another "
     f"amount, parallel double submit creates one gateway order, redirect without webhook stays "
     f"pending, expiry cancels the link and releases the slot, agent reports stored status only "
     f"(eval), emergency department 422, 10 s timeouts retried 3 times then hold released, audit "
     f"`payment.intent_create`, tenant B 404. Done when: AC1-AC7 are automated and green in CI.",
     [":hold", ":ai"])

# ---------------------------------------------------------------- S03 signed webhooks
s = EPIC.story("S03")
s.t("int", "INT", "INT", 8,
    "Verify Razorpay webhooks on the raw body in the gateway process and store them once",
    f"`{PAY}/api/webhooks.py` mounted by `apps/backend/src/clinic/entrypoints/gateway.py` at "
    f"`POST /v1/payments/razorpay/{{gateway_account_id}}` (backend LLD 7.6): read the raw body with "
    f"a size cap, verify `X-Razorpay-Signature` (HMAC-SHA256, constant-time) with the webhook secret "
    f"before parsing, resolve the tenant from the path and the `channel_routes` merchant mapping, never "
    f"from payload notes, insert into `webhook_inbox` with ON CONFLICT on (tenant, provider, "
    f"`x-razorpay-event-id`) DO NOTHING and answer 200 (also for duplicates); bad or missing signature "
    f"answers 401, writes nothing and records security event `security.webhook_signature_invalid` with tenant "
    f"and source IP. `parse_event` normalises events in `{RZP}`. Not verified: one secret per partner "
    f"app or per merchant (`RAZORPAY_WEBHOOK_SECRETS` vs `webhook_secret_ct`). Done when: AC1-AC3 "
    f"pass in `apps/backend/tests/integration/payments/test_razorpay_webhook.py` and a k6 run shows "
    f"p99 acknowledgement under 2 s.",
    [1, 2, 3], ["E19-S02:db", "E19-S01:int", "P4-S04"])
s.t("sm", "BE", "BE", 12,
    "Build the payment state machine and the `inbox-payments` consumer",
    f"`{PAY}/domain/state_machine.py` and `{PAY}/app/inbox_handler.py` (backend LLD 10.9 rules "
    f"table): events applied in gateway-timestamp order; an early event (refund before capture) is "
    f"parked and retried, never dropped; captured with matching amount and reference while the hold "
    f"is live -> intent paid, appointment `booked`; captured after the hold expired -> `booked` if "
    f"the slot is free, otherwise an automatic full refund (`refunds.rule` `auto_late_payment`), the "
    f"patient is told and the case is listed for reconciliation; amount mismatch -> not confirmed and "
    f"an `amount_mismatch` item in `reconciliation_items`. `payment_events` unique provider event ID "
    f"makes replay apply once; processing errors retry 5 times with jitter then go to the DLQ (BE-10); "
    f"`payment.captured` and `payment.failed` go to `events-ordered`. Each applied change writes audit "
    f"`payment.state_change`. Done when: AC3-AC6 pass in "
    f"`apps/backend/tests/unit/payments/test_state_machine.py` and "
    f"`apps/backend/tests/integration/payments/test_inbox_payments.py` including DLQ replay.",
    [3, 4, 5, 6], [":int", "E19-S08:db", "P4-S02", "P4-S06"])
s.t("poll", "BE", "BE", 6,
    "Poll open intents every 15 minutes and alert when webhooks go silent",
    f"`payments.poll_pending` job in `{PAY}/jobs.py` (backend LLD 8.5): `fetch_by_reference` for "
    f"every open intent of the tenant, applied through the same state machine and inbox dedupe on the "
    f"provider payment ID; emits metric `payments_webhook_silence_seconds` per tenant and raises an "
    f"on-call alert (P5-S04 route) when a tenant has open intents and no verified webhook for 1 hour. "
    f"Done when: AC7 passes in `apps/backend/tests/integration/payments/test_poll_pending.py` with a "
    f"gateway fake that stops delivering webhooks.",
    [7], [":sm", "E19-S02:int", "P5-S04"])
s.t("sec", "SEC", "SEC", 4,
    "Security review of webhook verification, routing, dedupe and ordering (ASVS L3)",
    "Review: signature verified on the raw unparsed body in constant time, tenant never from payload "
    "fields, 401 stores nothing, dedupe key, ordering and parking, replay exactly once, poller uses "
    "the same state machine; verifies CTL-28, CTL-29, CTL-30, CTL-35 and CTL-24. Done when: the "
    "review note marks these verified for AC1-AC6 with no open high finding.",
    [1, 2, 3, 4, 5, 6], [":sm"])
s.t("doc", "DOC", "INT", 2,
    "Document the payment webhook endpoint and the webhook runbook",
    "Add `POST /v1/payments/razorpay/{gateway_account_id}` (verification, answers, dedupe) to a "
    "webhook section of `docs/api/patient-api.md`; add runbook entries to `docs/operations/runbook.md` "
    "for signature-failure spikes, a webhook disabled by Razorpay after 24 hours of failures, and "
    "`inbox-payments` DLQ replay. Done when: AC2, AC6 and AC7 operating steps are documented.",
    [2, 6, 7], [":poll"])
s.qa(8, "Automate E19-S03 acceptance tests for signed webhooks and the state machine",
     f"{QA_PAY}. Cases: valid, missing and wrong signatures, tenant from path and mapping only, "
     f"duplicate event ID returns 200 with no change, late capture with the slot free and taken "
     f"(automatic refund), amount mismatch gap, refund before capture parked and applied in order, "
     f"5 retries then DLQ and replay exactly once, audit `payment.state_change`, poller after webhooks "
     f"stop and the 1-hour alert, ack p99 under 2 s in a k6 run. Done when: AC1-AC7 are automated "
     f"and green in CI.",
     [":poll", ":sm"])

# ---------------------------------------------------------------- S04 WhatsApp card or link
s = EPIC.story("S04")
s.t("int", "INT", "INT", 8,
    "Send a native WhatsApp payment card or a payment-link message with SMS fallback",
    "`apps/backend/src/clinic/channels/whatsapp/payments.py`: when the tenant's gateway supports "
    "native payment cards (Razorpay or PayU) and the tenant's account is enabled for them (a "
    "capability flag on the gateway account, set only after the enablement is confirmed), send a "
    "native payment card with amount, doctor, date and time; an account not enabled for cards, or a "
    "gateway without them, takes the payment-link utility template with the same details (backend "
    "LLD 10.2; Not verified: the Cloud API message type and allowlisting). Meta timeout or 5xx: `meta.send` retries 3 times, then the link goes by "
    "SMS if the tenant enabled it (P4-S07 fallback chain); the hold window is unchanged. Only the "
    "tenant's own WhatsApp number (`channel_accounts`) and gateway account are used. Done when: AC1, "
    "AC2, AC3 and AC5 pass in `apps/backend/tests/integration/channels/test_payment_messages.py`.",
    [1, 2, 3, 5], ["E19-S02:int", "E03-S04", "E03-S06"])
s.t("be", "BE", "BE", 4,
    "Send links on intent creation and confirmations only from verified captures",
    f"`POST /api/v1/payment-intents/{{intent_id}}/links` (backend LLD 7.3) and the automatic send "
    f"after a pay-to-confirm intent; capability flag per gateway account in `{PAY}/app/links.py`; the "
    f"`payment.captured` handler sends the confirmation and receipt message, and no code path sends a "
    f"confirmation from a client callback. Audit `payment.link_sent` with channel and intent ID. Done "
    f"when: AC2, AC4 and AC5 pass in `apps/backend/tests/integration/payments/test_payment_links_send.py`.",
    [2, 4, 5], [":int", "E19-S03:sm"])
s.t("sec", "SEC", "SEC", 2,
    "Review payment messages for tenant binding and confirmation integrity",
    "Review: tenant A's number and gateway only (verifies CTL-30), confirmation only from verified "
    "captures (CTL-35), message content hygiene (CTL-37). Done when: the review note marks these "
    "verified for AC4 and AC5.",
    [4, 5], [":be"])
s.qa(4, "Automate E19-S04 acceptance tests for WhatsApp payment cards and links",
     f"{QA_PAY}. Cases: native card for a supporting gateway with an enabled account, run in the "
     f"gateway's test mode; a supporting gateway with an account not enabled takes the link path, "
     f"as does an unsupported gateway; Meta 5xx retried 3 times then "
     f"SMS when enabled with the hold unchanged, confirmation only after the verified webhook, tenant "
     f"A number and account only, audit `payment.link_sent`. Done when: AC1-AC5 are automated and "
     f"green in CI.",
     [":be"])

# ---------------------------------------------------------------- S05 counter QR
s = EPIC.story("S05")
s.t("int", "INT", "INT", 6,
    "Create and close single-use Razorpay UPI QR codes",
    f"`{RZP}` `create_upi_qr` and `close_qr`: single use, fixed amount in paise, reference = intent "
    f"ID, close time = tenant expiry; 10 s timeout. Not verified: the QR API's single-use and "
    f"close-on-expiry behaviour and whether partner OAuth scope covers it; the spike result sets the "
    f"adapter's `single_use_qr` capability, which is false for any gateway that cannot create a "
    f"single-use, fixed-amount QR. Done when: AC1 and AC4 adapter behaviour passes in "
    f"`apps/backend/tests/integration/payments/test_razorpay_qr.py`.",
    [1, 4], ["E19-S01:int"])
s.t("be", "BE", "BE", 8,
    "Serve counter QR intents with branch scoping, live status and external HIS payments",
    f"`POST /api/v1/counter-qr` (CSH, Idempotency-Key; backend LLD 7.3): intent of purpose counter "
    f"for the amount due, expiry from `payments.counter_qr_expiry_minutes` (default 15); when the "
    f"tenant's gateway lacks the `single_use_qr` capability no QR is created and the response offers "
    f"Send payment link instead (the E19-S04 link path); on gateway "
    f"timeout the intent is cancelled so none stays open and 504 `UPSTREAM_TIMEOUT` is returned. The "
    f"`payment.captured` event publishes `payment.status_changed` over SSE (backend LLD 8.6) so the "
    f"screen shows Paid within 5 s and the receipt flow starts. `POST /api/v1/payment-intents/{{intent_id}}/external` "
    f"records cash or card taken on the HIS as `verified_via = external` with the HIS receipt number; "
    f"no endpoint marks a gateway payment paid. Another branch's or tenant's intent returns 404. Audit "
    f"`payment.qr_create` and `payment.qr_close`. Done when: AC1-AC5 API paths pass in "
    f"`apps/backend/tests/integration/payments/test_counter_qr.py`.",
    [1, 2, 3, 4, 5], [":int", "E19-S03:sm", "E19-S09:be"])
s.t("fe", "FE", "FE", 4,
    "Subscribe the counter screen to live payment status with a polling fallback",
    "`apps/web/features/payments/counter-api.ts`: create QR with Idempotency-Key and outcome-unknown "
    "handling, SSE subscription to `payment.status_changed` for the intent with 5-second polling "
    "fallback, external payment form mutation. Done when: AC2 and AC4 data paths are covered by "
    "Vitest tests including the SSE fallback.",
    [2, 4], [":be"])
s.t("ui", "FE", "UI", 6,
    "Build the cashier counter QR screen without a manual paid control",
    f"`apps/web/app/(staff)/payments/counter/page.tsx`: Show QR, amount, countdown, Paid state, "
    f"error with Retry, Send payment link in place of the QR when the gateway cannot make a "
    f"single-use fixed-amount QR, Record HIS payment form with receipt number; no Mark as paid "
    f"control for gateway payments. Meets {A11Y}. Done when: AC1-AC5 screen paths pass in "
    f"`apps/web/tests/e2e/counter-qr.spec.ts` with axe-core.",
    [1, 2, 3, 4, 5], [":fe"])
s.t("sec", "SEC", "SEC", 2,
    "Review counter QR for branch scoping and payment integrity",
    "Review: branch and tenant 404 without revealing existence (verifies CTL-15), no manual paid "
    "path (CTL-35), idempotent creation (CTL-24). Done when: the review note marks these verified for "
    "AC3 and AC5.",
    [3, 5], [":be"])
s.qa(6, "Automate E19-S05 acceptance tests for the counter QR",
     f"{QA_PAY}; {PW_WEB}. Cases: 80000 paise single-use QR with 15-minute expiry, a gateway stub "
     f"without single-use fixed-amount QR shows Send payment link and no QR, Paid within 5 s "
     f"after the verified webhook, no Mark as paid control, external HIS payment recorded, 10 s "
     f"timeout leaves no open intent, other branch and tenant B 404, audits `payment.qr_create` and "
     f"`payment.qr_close`, keyboard, contrast and axe checks in English and Hindi. Done when: AC1-AC5 "
     f"are automated and green in CI.",
     [":ui"])

# ---------------------------------------------------------------- S06 receipts and HIS posting
s = EPIC.story("S06")
s.t("be", "BE", "BE", 8,
    "Issue PDF payment receipts with HIS tax tags and OTP-protected links",
    f"`{PAY}/app/receipts.py`: on `payment.captured` create `payment_receipts` and render a PDF on "
    f"the `render` queue titled Payment receipt (not a tax invoice) with hospital name and address, "
    f"amount, method, gateway payment ID, date and the line tax tags exactly as the HIS supplied "
    f"(`his_tax_tags_doc`); no tax arithmetic anywhere in the module. Stored as a `documents` row "
    f"(kind receipt); the patient link opens only through the link + OTP viewer (P8-S05) in the "
    f"tenant's own context. Audit `receipt.issue` with payment ID. Done when: AC1 and AC5 pass in "
    f"`apps/backend/tests/integration/payments/test_receipts.py`.",
    [1, 5], ["E19-S03:sm", "P8-S05"])
s.t("int", "INT", "INT", 8,
    "Post receipts to the HIS idempotently with 24-hour retries and dead-lettering",
    "Add `post_receipt` (BILLS capability, backend LLD 10.8) to the `HisConnector` adapters built in "
    "E04-S03-T03 and call it through `integration.contracts.Connectors` "
    "with idempotency key = gateway payment ID; store the returned HIS receipt number in "
    "`payment_receipts.his_receipt_ref` and `payments.his_receipt_ref`. HIS timeout or 5xx retries "
    "with backoff for 24 hours, then the item goes to `dead_letters` and appears as "
    "`missing_his_receipt` in reconciliation; the patient's receipt is still sent. A replay looks up "
    "by key first, so no second HIS receipt is created. Audit `receipt.his_post`. Done when: AC2-AC5 "
    "pass in `apps/backend/tests/integration/payments/test_his_receipt_post.py` against the HIS fake.",
    [2, 3, 4, 5], [":be", "E04-S03-T03", "E04-S09"])
s.t("sec", "SEC", "SEC", 2,
    "Review receipt access and HIS posting integrity",
    "Review: receipt link needs OTP and never opens in another tenant's context (verifies CTL-56, "
    "CTL-16), no tax computed (CTL-35), idempotent posting (CTL-24). Done when: the review note "
    "marks these verified for AC1, AC4 and AC5.",
    [1, 4, 5], [":int"])
s.qa(6, "Automate E19-S06 acceptance tests for receipts and HIS posting",
     f"{QA_PAY}. Cases: receipt content and title with HIS tax tags unchanged, idempotent HIS post "
     f"with receipt number stored, HIS 5xx retried then DLQ and `missing_his_receipt`, patient "
     f"receipt still sent, replay creates no second HIS receipt, audits, OTP-gated link and tenant B "
     f"context refused. Done when: AC1-AC5 are automated and green in CI.",
     [":int"])

# ---------------------------------------------------------------- S07 refunds
s = EPIC.story("S07")
s.t("be", "BE", "BE", 8,
    "Request and approve refunds by tenant rule, only to the original payment",
    f"`{PAY}/app/refunds.py` and `/api/v1/refund-requests` routes (backend LLD 7.3): the amount is "
    f"computed from the tenant refund tiers (E19-S09) against the original gateway payment ID; the "
    f"API has no field for another account, UPI ID or card. Outside the rule the request waits as "
    f"Pending approval until a Finance manager approves (step-up, P3-S09) or rejects with a reason; "
    f"the requester cannot approve (`ck_refunds_two_person`). Idempotency key = refund request ID; "
    f"refunded total can never exceed the capture (service check plus `refunds_total_guard`, 422 "
    f"`REFUND_EXCEEDS_CAPTURED`). No assistant tool or internal voice route can call these endpoints. "
    f"Audit `refund.request`, `refund.approve`, `refund.processed` with actor, amount and gateway "
    f"refund ID. Another tenant's payment returns 404. Done when: AC1, AC2, AC3, AC5 and AC6 pass in "
    f"`apps/backend/tests/integration/payments/test_refunds.py`.",
    [1, 2, 3, 5, 6], ["E19-S03:sm", "E19-S09:be", "P3-S09"])
s.t("int", "INT", "INT", 6,
    "Call Razorpay refunds idempotently and track them to Processed",
    f"`{RZP}` `refund` with header `X-Refund-Idempotency` = refund request ID and `receipt` = the "
    f"same ID, and `fetch_refund`; a 10 s timeout leaves the refund Pending; `payments.poll_pending` "
    f"polls it every 15 minutes for 24 hours; the verified refund webhook, applied through the state "
    f"machine, sets Processed and notifies the patient. Done when: AC3 and AC4 pass in "
    f"`apps/backend/tests/integration/payments/test_razorpay_refunds.py`.",
    [3, 4], [":be", "E19-S01:int"])
s.t("fe", "FE", "FE", 3,
    "Add refund hooks with double-submit protection and step-up",
    "`apps/web/features/payments/refunds-api.ts`: one Idempotency-Key per refund dialog reused on "
    "retry, submit disabled while in flight, STEP_UP_REQUIRED handling on approve, 409 and 422 "
    "mapping. Done when: AC3 double-click and retry paths are covered by Vitest tests.",
    [3], [":be"])
s.t("ui", "FE", "UI", 6,
    "Build the refund request and approval screens",
    f"Refunds view in `apps/web/app/(staff)/payments/refunds/page.tsx`: refund dialog showing the "
    f"computed amount and the rule applied with no account fields, Pending approval list for finance "
    f"with approve and reject (reason required), statuses Pending and Processed as text. Meets {A11Y}. "
    f"Done when: AC1, AC2 and AC6 pass in `apps/web/tests/e2e/refunds.spec.ts` with axe-core.",
    [1, 2, 6], [":fe"])
s.t("sec", "SEC", "SEC", 4,
    "Security review of refunds: original method, approval, idempotency (ASVS L3)",
    "Review: refunds only to the original method (RBI PA Direction para 10(f)), two-person approval "
    "with step-up, refund cap, idempotency, AI cannot start or approve a refund; verifies CTL-35, "
    "CTL-24, CTL-10 and CTL-49. Done when: the review note marks these verified for AC1-AC3 with no "
    "open high finding.",
    [1, 2, 3], [":be", ":int"])
s.qa(8, "Automate E19-S07 acceptance tests for refunds",
     f"{QA_PAY}; {PW_WEB}. Cases: full refund 6 hours ahead under a 4-hour rule, out-of-rule request "
     f"waits for approval and the requester cannot approve, double click and parallel retry create "
     f"one refund, cap at the captured amount, 10 s timeout Pending then polled and Processed by "
     f"webhook, audit entries, tenant B 404, keyboard, contrast and axe checks in English and Hindi. Done when: AC1-AC6 are "
     f"automated and green in CI.",
     [":ui", ":int"])

# ---------------------------------------------------------------- S08 reconciliation
s = EPIC.story("S08")
s.t("db", "DB", "DB", 3,
    "Create `settlements`, `reconciliation_runs` and `reconciliation_items`",
    "Alembic revision in the 0025 group as in data LLD 3.12: unique run per (tenant, account, "
    "business date), item categories as a CHECK list, `ix_reconciliation_items_open`, resolution "
    "check; RLS T1 with FORCE. Reversible. Done when: AC1-AC3 storage rules hold in "
    "`apps/backend/tests/integration/payments/test_reconciliation_schema.py` with the tenant B insert "
    "refused.",
    [1, 2, 3], ["E19-S02:db"])
s.t("int", "INT", "INT", 6,
    "Read the gateway's payments, refunds and settlements for a business day",
    f"`{RZP}` `settlements(business_date)` and paged listing of the day's payments and refunds with "
    f"the tenant's own OAuth token, 10 s per call under `razorpay.call`. Not verified: the settlement "
    f"report endpoint and fields; the spike records them. Done when: AC1, AC4 and AC5 (tenant "
    f"credentials only) pass in `apps/backend/tests/integration/payments/test_razorpay_settlements.py`.",
    [1, 4, 5], ["E19-S01:int"])
s.t("be", "BE", "BE", 12,
    "Run daily reconciliation at 06:00 tenant time and work gaps to closure",
    f"`payments.reconcile` job in `{PAY}/app/reconciliation.py` (backend LLD 8.5): per gateway "
    f"account, match gateway items to intents, appointments and HIS receipts for the previous local "
    f"day and write one item per gap in exactly one category (paid not booked, booked not paid, "
    f"missing HIS receipt, amount mismatch, refund mismatch, settlement differs, unknown payment) "
    f"with INR amounts. Report API down: retry hourly up to 6 times, then alert the finance manager "
    f"and SlotSense operations and mark the run `not_reconciled`. `POST /api/v1/reconciliation/items/{{item_id}}/resolve` "
    f"assigns an owner and records a note, closing the gap with audit `recon.resolve`; open gaps older "
    f"than 2 working days (tenant `holidays`) are flagged; CSV export of all items. For a gateway "
    f"without a settlement-report API the same matching runs on the settlement file the finance "
    f"manager uploads (task T09). Done when: AC1-AC5 API paths pass in "
    f"`apps/backend/tests/integration/payments/test_reconcile.py`.",
    [1, 2, 3, 4, 5], [":db", ":int", "E19-S06:int", "P4-S08-T06"])
s.t("fe", "FE", "FE", 2,
    "Add reconciliation hooks",
    "`apps/web/features/reconciliation/api.ts`: runs, items by category with cursor pagination, "
    "resolve mutation, CSV download, and the settlement-file upload (presigned PUT, scan status, "
    "parse result). Done when: AC1 upload and AC3 and AC5 data paths are covered by Vitest tests.",
    [1, 3, 5], [":be", ":upload"])
s.t("ui", "FE", "UI", 8,
    "Build the reconciliation screen",
    f"`apps/web/app/(staff)/reconciliation/page.tsx`: daily runs with status (Not reconciled shown "
    f"as text), gaps by category with INR amounts, owner assignment and resolution note, aged gaps "
    f"highlighted with text, CSV export, and Upload settlement file for a gateway without a "
    f"settlement-report API, with per-row rejection reasons. Meets {A11Y}. Done when: AC1-AC3 and AC5 "
    f"pass in `apps/web/tests/e2e/reconciliation.spec.ts` with axe-core.",
    [1, 2, 3, 5], [":fe"])
s.t("sec", "SEC", "SEC", 2,
    "Review reconciliation credentials use and data access",
    "Review: tenant A's run uses only tenant A's token (verifies CTL-32, CTL-16), finance-only access "
    "(CTL-15), resolution audit (CTL-57), and the settlement-file upload: size and type limits, "
    "malware scan, formula injection in the reject report (CTL-55, CTL-21). Done when: the review note "
    "marks these verified for AC1, AC3 and AC5.",
    [1, 3, 5], [":be", ":upload"])
s.t("doc", "DOC", "INT", 1,
    "Add the reconciliation runbook entry",
    "Runbook entry in `docs/operations/runbook.md`: run marked Not reconciled, report API outage, "
    "how to re-run a business day and who is alerted. Done when: AC4 operating steps are documented.",
    [4], [":be"])
s.qa(8, "Automate E19-S08 acceptance tests for daily reconciliation",
     f"{QA_PAY}; {PW_WEB}. Cases: 06:00 run in the tenant zone, every gap category from seeded "
     f"mismatches, resolve with audit `recon.resolve`, ageing over 2 working days, report API down "
     f"retried 6 times then alert and Not reconciled, an uploaded settlement file reconciled with the "
     f"same categories for a gateway without a report API (oversize, wrong type and EICAR files "
     f"rejected), CSV content, tenant A credentials only, keyboard, contrast and axe checks in English "
     f"and Hindi. Done when: AC1-AC5 are automated and green in CI.",
     [":ui", ":upload"])
s.t("upload", "BE", "BE", 6,
    "Reconcile from an uploaded gateway settlement file when the gateway has no report API",
    f"`POST /api/v1/reconciliation/settlement-files` (FIN; Idempotency-Key) in "
    f"`{PAY}/app/settlement_files.py`: presigned PUT into the tenant's imports prefix with the "
    f"malware-scan hook (E04-S07-T02), CSV or XLSX without macros, at most 10 MB; the file is parsed "
    f"into `settlements` for the named gateway account and business date, rows that do not parse are "
    f"listed with reasons, and `payments.reconcile` runs the same matching for that day. Only gateway "
    f"accounts whose adapter lacks a settlement-report API accept files. Audit `recon.settlement_upload` "
    f"with file SHA-256 and counts. Done when: AC1 (upload path) passes in "
    f"`apps/backend/tests/integration/payments/test_settlement_file.py`, including a foreign gateway "
    f"account ID returning 404.",
    [1], [":db", ":be", "E04-S07-T02"])

# ---------------------------------------------------------------- S09 payment rules
s = EPIC.story("S09")
s.t("db", "DB", "DB", 3,
    "Add the pay-to-confirm columns and emergency guard to `branch_departments`",
    "Per data LLD 3.4 the per-department payment rules are `branch_departments.pay_to_confirm` and "
    "`payment_hold_minutes` (`ck_branch_departments_hold` 15-30, NULL uses the tenant's "
    "`payments.hold_minutes`), guarded by the `branch_departments_emergency_guard` trigger that refuses "
    "pay-to-confirm on an emergency department (the service maps it to 422 `EMERGENCY_NOT_GATED`). "
    "E01-S03-T01 creates `branch_departments` without them; this revision owns and adds the two "
    "columns, `ck_branch_departments_hold` and the `branch_departments_emergency_guard` trigger, with "
    "migration tests. Refund tiers, "
    "fallback mode and counter QR expiry are `clinic_settings.settings_doc` keys under `payments`. "
    "Reversible. Done when: AC1 storage limits and the guard hold in "
    "`apps/backend/tests/integration/payments/test_payment_rules_schema.py`.",
    [1], ["E19-S02:db", "E01-S03-T01"])
s.t("be", "BE", "BE", 6,
    "Serve payment rules with validation, plan gate and audit",
    f"`{PAY}/app/rules.py` and `GET`/`PUT /api/v1/payment-rules` (FIN, CA; If-Match; backend LLD "
    f"7.3): pay-to-confirm and hold per branch and department (`branch_departments`), refund tiers, "
    f"fallback mode, counter QR expiry; "
    f"hold outside 15-30 minutes or percentages outside 0-100 return 422 `VALIDATION_ERROR` with "
    f"field codes such as `hold_window_out_of_range`; `Entitlements.require('F19')` returns 403 "
    f"`FEATURE_NOT_IN_PLAN` for Clinic plans; audit `payments.rules_update` before and after; "
    f"another tenant returns 404. Booking reads the rules at hold time, so new bookings follow them. "
    f"Done when: AC1-AC3 API paths pass in `apps/backend/tests/integration/payments/test_payment_rules.py`.",
    [1, 2, 3], [":db", "P2-S07"])
s.t("fe", "FE", "FE", 2,
    "Add payment rules hooks",
    "`apps/web/features/payments/rules-api.ts`: query and PUT with If-Match and field-error mapping; "
    "FEATURE_NOT_IN_PLAN hides the section. Done when: AC1 and AC2 data paths are covered by Vitest "
    "tests.",
    [1, 2], [":be"])
s.t("ui", "FE", "UI", 6,
    "Build the payment rules section of the payments settings page",
    f"Rules section on `apps/web/app/(staff)/settings/payments/page.tsx`: per branch and department switches "
    f"(emergency departments disabled with the reason), hold minutes, refund tiers editor, fallback "
    f"mode, counter QR expiry; hidden for Clinic plans. Meets {A11Y}. Done when: AC1-AC3 pass in "
    f"`apps/web/tests/e2e/payment-rules.spec.ts` with axe-core.",
    [1, 2, 3], [":fe"])
s.t("sec", "SEC", "SEC", 2,
    "Review payment rules for money-policy integrity and plan gating",
    "Review: rule changes audited with before and after (verifies CTL-57), plan gate (CTL-03), "
    "emergency departments never gated (CTL-35). Done when: the review note marks these verified for "
    "AC1-AC3.",
    [1, 2, 3], [":be"])
s.t("doc", "DOC", "BE", 2,
    "Document the payment rules tenant settings",
    "Add the payment keys (pay-to-confirm per branch and department on `branch_departments`, hold "
    "15-30 minutes, refund tiers, fallback "
    "mode, counter QR expiry) to `docs/operations/tenant-settings.md` and the endpoints to "
    "`docs/api/staff-api.md`. Done when: AC1 limits are documented with the reason for the 15-minute "
    "floor.",
    [1], [":be"])
s.qa(4, "Automate E19-S09 acceptance tests for payment rules",
     f"{QA_BASE}; {PW_WEB}. Cases: cardiology 20-minute hold with tiers applied to new bookings, 14 "
     f"and 31 minutes and 101% rejected with 422, Clinic plan hidden and 403, audit "
     f"`payments.rules_update`, tenant B 404, keyboard, contrast and axe checks in English and Hindi. "
     f"Done when: AC1-AC3 are automated and green in CI.",
     [":ui"])

# ---------------------------------------------------------------- S10 fallback
s = EPIC.story("S10")
s.t("be", "BE", "BE", 8,
    "Apply the per-tenant gateway breaker and the tenant fallback for pay-to-confirm",
    f"`razorpay.call` CallPolicy breaker keyed by tenant and gateway account (backend LLD 10.12, "
    f"BE-31): 5 consecutive failures within 60 s open it for 2 minutes, state in Valkey with a local "
    f"fallback. While open, pay-to-confirm bookings follow the tenant fallback in `{PAY}/app/fallback.py`: "
    f"Pay at counter -> appointment `booked_pay_at_counter` with a cashier flag; Pause -> no booking, "
    f"503 `PAYMENT_UNAVAILABLE` and a call-back offer (E12-S04). Each fallback booking writes audit "
    f"`payments.fallback_used`. Done when: AC1-AC4 pass in "
    f"`apps/backend/tests/integration/payments/test_gateway_fallback.py`, including tenant B's "
    f"breaker staying closed.",
    [1, 2, 3, 4], ["E19-S02:hold", "E19-S09:be", "P4-S05-T02", "E12-S04"])
s.t("ops", "OPS", "OPS", 3,
    "Alert on-call when a tenant's payment breaker opens",
    "CloudWatch alarm on the breaker state metric for provider razorpay (through the ADOT collector) "
    "routed to SlotSense on-call with a runbook link, in "
    "`infrastructure/terraform/modules/observability/payments_alarms.tf`. Done when: AC1 alert "
    "fires in staging from a forced breaker opening and `terraform plan` is clean.",
    [1], [":be", "P5-S04"])
s.t("sec", "SEC", "SEC", 2,
    "Review the fallback for guessed payment state and tenant isolation",
    "Review: no payment state is inferred during an outage (verifies CTL-35), breakers per tenant "
    "and account (CTL-27), fallback audit (CTL-57). Done when: the review note marks these verified "
    "for AC2-AC4.",
    [2, 3, 4], [":be"])
s.t("doc", "DOC", "OPS", 1,
    "Add the gateway outage runbook entry",
    "Runbook entry in `docs/operations/runbook.md`: breaker open alert, what Pay at counter and Pause "
    "do for patients and cashiers, and how to confirm recovery. Done when: AC1-AC3 operating steps "
    "are documented.",
    [1, 2, 3], [":ops"])
s.qa(6, "Automate E19-S10 acceptance tests for gateway fallback",
     f"{QA_PAY}. Cases: 5 failures in 60 s open the breaker for 2 minutes and alert, Pay at counter "
     f"creates `booked_pay_at_counter` with a cashier flag, Pause creates no booking and offers a "
     f"call-back, tenant B unaffected, audit `payments.fallback_used`. Done when: AC1-AC4 are "
     f"automated and green in CI.",
     [":be"])

