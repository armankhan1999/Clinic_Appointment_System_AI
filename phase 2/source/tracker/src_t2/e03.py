"""E03 Omnichannel front door, WhatsApp first: stories S01-S06."""
from common import (AIE, BE, COMP, DBA, FEE, INTE, OPSE, UI, SECE, EP, EV, P, T, Story, ref)

CHN = "apps/backend/src/clinic/channels"
WA = f"{CHN}/infra/whatsapp"
AST = "apps/backend/src/clinic/assistant"

# ---------------------------------------------------------------- E03-S01
s = Story("E03-S01", sec="channel credentials, channel-to-tenant binding and tenant isolation",
          doc="WhatsApp onboarding endpoint and new Meta variables in .env.example")
db = s.t("DB", DBA, 8, "Create the channel tables in revision 0014",
    f"Tenant revision `0014_channels.py` (data LLD 4.6): {T('channel_accounts', 'message_templates', 'conversations', 'messages', 'work_queues')} per "
    f"data LLD 3.7, with `credentials_ct` and the Flows private key column encrypted under the tenant key (ADR-212), `messages` partitioned by month "
    f"(partitions created by the scheduler), RLS T1 with FORCE and tenant-leading indexes. Downgrade drops while empty. Done when: the revision "
    f"round-trips and the P2-S10 catalog check sees FORCE RLS on every table.", acs=[1], deps=["P2-S04-T05"], tag="db")
it = s.t("INT", INTE, 8, "Build the Meta Graph adapter for Embedded Signup v4 onboarding",
    f"`{WA}/graph.py` behind a `CallPolicy` (backend LLD 10.12): exchange the signup code for a business token, register the number for Cloud API, "
    f"subscribe our app to the account's webhooks, read the account's billing currency, create a 2048-bit RSA key per number and upload the public key "
    f"to `POST /PHONE_NUMBER_ID/whatsapp_business_encryption`; each call retries twice with jittered backoff inside a 10 s budget (AC4). Graph version "
    f"pinned in `META_GRAPH_API_VERSION`. Not verified (record verified paths in the adapter's certification checklist): exact Graph paths for code "
    f"exchange, registration and subscription, the billing-currency field, and Tech Provider onboarding caps. Done when: contract tests against "
    f"recorded sandbox responses cover success, 5xx and timeout.", acs=[1, 2, 4], deps=["P4-S05-T01"], tag="int")
be = s.t("BE", BE, 8, "Connect a hospital's WhatsApp number, refuse non-INR billing and numbers in use, and never expose the token",
    f"`{CHN}/app/channel_accounts.py`, {EP('POST /api/v1/channel-accounts/whatsapp', 'GET /api/v1/channel-accounts', 'PATCH /api/v1/channel-accounts/{account_id}')} "
    f"(scope `channels.manage`, re-authentication, `Idempotency-Key`), steps 1-8 of backend LLD 10.2: store WABA id, phone number id, display name and "
    f"billing currency; the business token is envelope-encrypted with KMS and returned by no API; status `connected` (AC1). Currency other than INR "
    f"keeps the account out of `active`, activation returns 409 {P('whatsapp_currency_not_inr')} and no patient message is sent from it (AC2). A phone "
    f"number id already routed to another tenant in {T('platform.channel_routes')} returns 409 {P('whatsapp_number_in_use')} without naming the "
    f"tenant, audited (AC3). A failure in any step leaves the account in `setup`, never `connected`, and returns a retryable error with the "
    f"correlation id (AC4). Another tenant's account id returns 404 {P('not_found')} with `security.cross_tenant_denied` audited (AC5). Connect, "
    f"rotate and disconnect write audit `channel.whatsapp.connected` (and rotated, disconnected) with the token only as a key version (AC6). Done "
    f"when: AC1-AC6 pass in `apps/backend/tests/integration/channels/test_whatsapp_onboarding.py` with the Graph adapter faked at its boundary.",
    acs=[1, 2, 3, 4, 5, 6], deps=[db, it, "P2-S03-T01", "P3-S05-T02"], tag="be")
fe = s.t("FE", FEE, 4, "Launch Embedded Signup v4 from the channels page and post its result to the backend",
    "On `/settings/channels` start Meta's Embedded Signup v4 and send `waba_id`, `phone_number_id` and the code to the backend with an "
    "`Idempotency-Key`. Meta's signup runs in Meta's own window or SDK, which conflicts with the no-third-party-runtime rule (ADR-221) and the "
    "staff CSP: limit any exception to this route only, and get the solution architect's approval first. Done when: Vitest covers the result "
    "hand-off and the retryable-error state, the CSP exception is approved and limited to `/settings/channels`, and a header test "
    "shows that no other console page allows a third-party script.", acs=[1, 4], deps=[be], tag="fe")
ui = s.t("FE", UI, 6, "Build the WhatsApp connection page with status, INR explanation and retry",
    "WhatsApp section of `apps/web/app/(staff)/settings/channels/page.tsx`: connection status with text and icon (never colour alone), billing "
    "currency, the INR explanation (English; staff screens add Hindi in R2), retryable error with correlation id, disconnect. Done when: "
    "AC7's keyboard, contrast and axe checks pass in CI with zero serious or critical issues; NVDA and TalkBack are in QA's manual "
    "release pass.", acs=[2, 4, 7], deps=[fe], tag="ui")
s.t("SEC", SECE, 4, "Review WhatsApp onboarding for secret handling, channel binding and the CSP exception",
    "Check token encryption context and that no response, log or audit row carries it, that a phone number id cannot be bound to two tenants under "
    "race, cross-tenant probes, and the Embedded Signup CSP exception. Verifies CTL-30, CTL-32, CTL-40, CTL-15 and CTL-22. Done when: findings fixed "
    "with tests.", acs=[1, 3, 5, 6], deps=[fe])
s.t("DOC", BE, 2, "Document the WhatsApp onboarding endpoint and Meta configuration variables",
    "`docs/api/staff-api.md` (endpoint, codes) and `apps/backend/.env.example` with `META_APP_ID`, `META_GRAPH_API_VERSION` and the Secrets Manager "
    "names for the app secret (backend LLD 11.2). Done when: both updated.", acs=[1, 2, 3], deps=[be])
s.qa(8, "Automate: AC1 stored fields and no token in any response; AC2 non-INR refused with the code and no send; AC3 in-use number refused without "
    "naming the tenant; AC4 Graph 5xx and timeout leave `setup`; AC5 cross-tenant 404 with RLS-only check in the P2-S10 suite; AC6 audit content; AC7 "
    "Playwright `apps/web/tests/e2e/whatsapp-connect.spec.ts` with keyboard and axe in English, a check that no other console page loads a third-party script (AC1), plus the manual NVDA and TalkBack pass QA records for the release. Done when: all seven criteria pass in CI.",
    deps=[be, ui])

# ---------------------------------------------------------------- E03-S02
s = Story("E03-S02", sec="inbound webhooks, signatures and personal data in logs",
          doc="webhook runbook and Meta secret variables in .env.example")
db = s.t("DB", DBA, 3, "Store message status transitions and keep unrouted webhooks bodiless",
    f"Tenant revision: on {T('messages')} the status columns and `ux_messages_tenant_provider_message_id`; platform revision: "
    f"{T('platform.unrouted_webhooks')} keeps provider, routing key and event id only, no body (AC4; backend LLD lists this as an open conflict with "
    f"data LLD's encrypted payload). Done when: revisions round-trip.", acs=[4, 5], deps=[ref("E03-S01", "db")], tag="db")
gw = s.t("INT", INTE, 6, "Verify, store and acknowledge Meta webhooks in the gateway",
    f"`{WA}/webhooks.py` on the `gateway` process: {EP('GET /v1/whatsapp', 'POST /v1/whatsapp')}: size-capped raw body, `X-Hub-Signature-256` "
    f"HMAC-SHA256 with the app secret (old and new during rotation); a missing or wrong signature returns 401, stores nothing and records "
    f"`security.webhook_signature_invalid` with source IP (AC3); the tenant is resolved by phone number id through {T('platform.channel_routes')}; an "
    f"unknown id returns 200, discards the body and logs only the id (AC4); each event is inserted into {T('webhook_inbox')} with ON CONFLICT DO "
    f"NOTHING on (provider, wamid or wamid:status), so re-deliveries add no row (AC2), and the gateway answers 200 within 2 s (AC1, P4-S04). "
    f"Done when: AC1-AC4 gateway parts pass in `apps/backend/tests/integration/channels/test_whatsapp_gateway.py`.",
    acs=[1, 2, 3, 4], deps=[db, "P4-S04-T02", "P2-S03-T02"], tag="gw")
wk = s.t("BE", BE, 6, "Route inbound messages to the tenant once and apply statuses forward-only",
    f"`{CHN}/app/inbound.py` consumer of `inbox-messaging`: decrypt the inbox row, map to the transport-neutral message model "
    f"(`{CHN}/domain/messages.py`), write the message and {EV('message.received')} for tenant A, so the assistant replies once; duplicates increment "
    f"`webhook_duplicates_total` (AC1, AC2). Status updates only move forward with `failed` terminal and UTC times per transition, emitting "
    f"{EV('message.status_changed')}, and `failed` triggers the E03-S06 fallback hook (AC5). Logs and traces carry tenant id, request id and a hashed "
    f"sender id only (AC6). Done when: AC1, AC2, AC5 and AC6 pass in `apps/backend/tests/integration/channels/test_whatsapp_inbound.py`.",
    acs=[1, 2, 5, 6], deps=[gw, "P4-S02-T03"], tag="worker")
ops = s.t("OPS", OPSE, 3, "Alarm on signature failures and expose webhook metrics",
    "CloudWatch alarm paging platform on-call when more than 20 `security.webhook_signature_invalid` events arrive in 5 minutes (AC3); "
    "`webhook_duplicates_total` and gateway ack latency through the ADOT collector; WAF body-size rule on the hooks host. Terraform in "
    "`infrastructure/terraform/modules/observability/` and `modules/edge/`. Done when: a staging burst of bad signatures pages on-call.",
    acs=[2, 3], deps=[gw, "P5-S04-T03"], tag="ops")
s.t("SEC", SECE, 4, "Review the WhatsApp webhook path for signature, replay and logging",
    "Check constant-time comparison on the raw body, secret rotation, dedupe key choice and 8-day retention, unrouted handling, and a log sample "
    "for phone numbers or message text. Verifies CTL-28, CTL-29, CTL-30 and CTL-58. Done when: findings fixed with tests.",
    acs=[2, 3, 4, 6], deps=[wk])
s.t("DOC", OPSE, 2, "Add the webhook alarms to the runbook and secret names to .env.example",
    "`docs/operations/runbook.md` (signature-failure page, unrouted numbers, re-driving the inbox) and `apps/backend/.env.example` names for the "
    "Meta app secrets and verify token. Done when: both updated.", acs=[3, 4], deps=[ops])
s.qa(6, "Automate: AC1 signed POST stored, acknowledged under 2 s and routed to tenant A; AC2 three deliveries, one row, one reply, metric +2; AC3 "
    "401, nothing stored, security event and the 20-in-5-minutes alarm in staging; AC4 unknown number 200 with id-only log; AC5 out-of-order statuses "
    "end forward-only and failed triggers fallback; AC6 log scan finds no phone number or text. Done when: all six criteria pass in CI.",
    deps=[wk, ops])

# ---------------------------------------------------------------- E03-S03
s = Story("E03-S03", sec="encrypted Flows endpoint that reads family members and books for patients (personal data, AI fallback)",
          doc="Flows key rotation and 421 handling runbook")
fl = s.t("INT", INTE, 8, "Serve the encrypted WhatsApp Flows data endpoint with tenant-bound flow tokens",
    f"{EP('POST /v1/whatsapp/flows/{channel_account_id}')} on the hooks host, routed to the `api` process (BE-21): verify `X-Hub-Signature-256`, "
    f"unwrap the AES key with the number's 2048-bit RSA key (RSA-OAEP SHA-256), AES-GCM decrypt, answer with the inverted IV, 421 on decryption "
    f"failure; flow tokens are HMAC-signed, 30-minute, bound to tenant and channel account, and a token issued for tenant B is rejected with no data "
    f"and `security.cross_tenant_denied` audited (AC6). Not verified: the MGF1 hash inside OAEP and the response content type; test both against "
    f"Meta's sample request. Done when: AC6 passes and Meta's sample request round-trips.", acs=[6], deps=[ref("E03-S01", "be")], tag="flows")
be = s.t("BE", BE, 8, "Answer booking Flow screens from SQL and book only on Confirm through the shared booking service",
    f"`{CHN}/app/flows.py`: screens list members from the E06 family picker, departments, doctors and at most 5 slots per screen (Phase 1 "
    f"`MAX_SLOTS_SHOWN`) from SQL only, and the final screen reads `Asha Verma (daughter, 14 Mar 2016) - Dr Rao, Cardiology, Fri 13 Feb 10:30` "
    f"(AC1); Confirm books through the same `Booking.book` as chat and sends the utility confirmation template, and nothing is booked earlier (AC2); a "
    f"slot taken between selection and Confirm makes no booking and shows `This slot was just taken` with up to 5 fresh slots, decided by the slot "
    f"guard (AC3). Endpoint replies target under 1 s. Where the HIS masters slots (E04-S04, R2) Confirm will run hold-and-confirm. Done when: AC1-AC3 "
    f"pass in `apps/backend/tests/integration/channels/test_booking_flow.py`.", acs=[1, 2, 3], deps=[fl, "E06-S03-T01"], tag="be")
js = s.t("FE", UI, 6, "Design the booking and family-picker Flow screens in English and Hindi",
    f"Flow JSON for the booking Flow in `{WA}/flows/booking.json`: member, department or doctor, date, slot and summary screens; every label, error "
    f"and button from staff-approved {T('translation_strings')} in English and Hindi, dates as DD Mon YYYY (AC5). Done when: the Flow validates in "
    f"Meta's Flow builder and renders both languages on a test number.", acs=[1, 5], deps=[be], tag="json")
pub = s.t("INT", INTE, 4, "Publish the booking Flow for each connected number",
    "Create and publish the Flow per WhatsApp Business account through the Graph API and store the Flow id on the channel account; republish on "
    "Flow JSON change. Not verified: current Flow JSON version and client support matrix. Done when: a staging number shows the published Flow.",
    acs=[1], deps=[js], tag="pub")
ai = s.t("AI", AIE, 4, "Fall back to list and button messages when Flows cannot render or fail three times",
    f"`{AST}/graph/booking.py`: the booking subgraph sends the Flow first; if the client cannot render Flows or the endpoint has failed 3 times for the "
    f"conversation, it runs the same steps as list and button messages with the same Confirm gate (AC4). Done when: AC4 passes in the booking eval "
    f"scenarios and an integration test.", acs=[4], deps=[be, "E10-S01-T03"], tag="ai")
s.t("SEC", SECE, 4, "Review the Flows endpoint crypto, token binding and booking authorization",
    "Check key storage and decryption context, token forgery and replay, that person ids come from the token's account holder and never from the "
    "payload, and that the AI fallback keeps the Confirm gate. Verifies CTL-28, CTL-30, CTL-48 and CTL-49. Done when: findings fixed with tests.",
    acs=[2, 4, 6], deps=[ai, pub])
s.t("DOC", OPSE, 2, "Add Flows key rotation and 421 handling to the runbook",
    "`docs/operations/runbook.md`: rotating a number's Flows key, what a burst of 421 responses means, republishing a Flow. Done when: documented.",
    acs=[6], deps=[pub])
s.qa(8, "Automate: AC1 three-member family booking screens and the summary text; AC2 booking only after Confirm and the template sent; AC3 race gives "
    "the taken message and fresh slots; AC4 fallback after 3 endpoint failures; AC5 Hindi strings and date format; AC6 tenant B token rejected and "
    "audited. Done when: all six criteria pass in CI.", deps=[ai, pub])

# ---------------------------------------------------------------- E03-S04
s = Story("E03-S04", sec="consent-gated marketing, minors and tenant isolation of templates",
          doc="template endpoints and template categories")
db = s.t("DB", DBA, 2, "Allow consented marketing templates in the template category check",
    f"Widen `ck_message_templates_category` on {T('message_templates')} to include `marketing` (data LLD allows only utility and authentication; "
    f"backend LLD lists the conflict with AC4). Added although the story lists no DB layer. Done when: the revision round-trips.",
    acs=[4], deps=[ref("E03-S01", "db")], tag="db")
it = s.t("INT", INTE, 6, "Submit templates to Meta per language and apply Meta's status changes",
    f"`{WA}/templates.py`: submit each language version with category and numbered variables; template status webhooks (`approved`, `rejected`, "
    f"`paused`) update `approval_status` with Meta's reason; send errors 132015 and 132016 flip the state at once (AC1, AC3). Not verified: Graph path "
    f"and webhook field names. Done when: contract tests with recorded payloads pass.", acs=[1, 3], deps=[ref("E03-S02", "worker")], tag="int")
be = s.t("BE", BE, 6, "Enforce the service window, template state, marketing consent and isolation in sending",
    f"{EP('POST /api/v1/message-templates', 'GET /api/v1/message-templates', 'GET /api/v1/message-templates/{template_id}')} store both language "
    f"versions as `pending` (AC1). The notification service uses only an approved template when the last inbound message is over 24 hours old and "
    f"refuses free-form sends with {P('outside_service_window')} (409 when the send was requested through the API) (AC2); a paused or rejected template is not sent, the E03-S06 SMS fallback is used "
    f"if enabled, and the templates page shows an alert (AC3); marketing sends reach only patients with purpose-level marketing consent in the E02 "
    f"ledger and never anyone under 18, checked at send time from the person's date of birth (E06-S07-T02 also drops minors from marketing audiences and depends on this story) (AC4); another tenant's template id returns 404 with `security.cross_tenant_denied` audited (AC5). Done when: "
    f"AC1-AC5 pass in `apps/backend/tests/integration/channels/test_templates.py`.",
    acs=[1, 2, 3, 4, 5], deps=[db, it, ref("E02-S02", "be2"), "E06-S01-T01", "P4-S07-T01"], tag="be")
fe = s.t("FE", FEE, 3, "Add template client with status polling",
    "Client and schemas; status refresh; alert state for paused or rejected templates. Done when: Vitest covers the states.",
    acs=[1, 3], deps=[be], tag="fe")
ui = s.t("FE", UI, 6, "Build the templates page with drafts per language and Meta status",
    "Templates section of `apps/web/app/(staff)/settings/channels/page.tsx`: draft with numbered variables, category, English and Hindi versions, "
    "status with Meta's reason as text and icon, alert for paused or rejected. Done when: AC6's keyboard, contrast and axe checks pass in CI in English (staff Hindi from R2); NVDA and TalkBack are in QA's manual release pass.",
    acs=[1, 3, 6], deps=[fe], tag="ui")
s.t("SEC", SECE, 3, "Review template sending for consent, minors and isolation",
    "Check that no path sends marketing without the ledger check, that age is evaluated at send time, and cross-tenant probes. Verifies CTL-44, "
    "CTL-37 and CTL-15. Done when: findings fixed with tests.", acs=[4, 5], deps=[be])
s.t("DOC", BE, 2, "Document template endpoints, categories and window rules",
    "`docs/api/staff-api.md`: endpoints, `OUTSIDE_SERVICE_WINDOW`, marketing consent rule. Done when: documented.", acs=[2, 4], deps=[be])
s.qa(6, "Automate: AC1 both languages pending then updated from webhooks with reason; AC2 closed window refuses free form; AC3 paused template "
    "falls back to SMS and alerts; AC4 only consented adults get marketing; AC5 cross-tenant 404 with RLS-only check; AC6 Playwright with axe, plus the manual NVDA and TalkBack pass QA records for the release. Done "
    "when: all six criteria pass in CI.", deps=[be, ui])

# ---------------------------------------------------------------- E03-S05
s = Story("E03-S05", sec="AI pause and human takeover in patient chats", doc=None)
pol = s.t("DOC", COMP, 1, "Read Meta's WhatsApp Business policy on human escalation before launch",
    "Record the exact current clause on business-specific AI agents and human escalation, with the URL and date read, in "
    "`docs/compliance/whatsapp-policy.md` (the backlog marks the wording Not verified). Done when: recorded and any gap raised to the product owner.",
    acs=[1])
ai = s.t("AI", AIE, 4, "Detect requests for a person deterministically in every chat state",
    f"`{AST}/guards/handoff.py`: before any model call, in any state including mid-Flow, `staff`, `human`, `insaan`, `staff se baat` or the "
    f"`Talk to staff` button trigger a handoff (AC1); after 3 failed tool calls in one conversation the button is offered automatically, as in Phase 1 "
    f"(AC4). Done when: unit tests and eval scenarios cover AC1 and AC4.", acs=[1, 4], deps=[ref("E03-S02", "worker"), "E10-S01-T02"], tag="ai")
be = s.t("BE", BE, 6, "Open handoffs with context, respect handoff hours and keep the AI silent while staff own the chat",
    f"`{CHN}/app/handoffs.py`: a handoff in the E10 inbox ({T('handoff_tickets')}) with the last 20 messages, the tenant's expected response time "
    f"sent to the patient, and the conversation marked so the AI stops replying (AC1); outside handoff hours the patient gets the next opening time in "
    f"IST and the hospital phone number while the emergency filter still runs on later messages (AC2); while staff own the chat, messages go only "
    f"to them and no AI reply is generated until release (AC3); opened, claimed and closed write audit `handoff.opened` and peers with no phone "
    f"number, OTP, token or clinical text (AC5). Emits {EV('handoff.requested')}. Done when: AC1-AC3 and AC5 pass in "
    f"`apps/backend/tests/integration/channels/test_handoff.py`.", acs=[1, 2, 3, 5], deps=[ai, "E10-S07-T01"], tag="be")
s.t("FE", UI, 3, "Keep a 'Talk to staff' button on the patient web chat",
    "`apps/patient/app/[lang]/chat/page.tsx`, in P8-S04-T05's chat client: a labelled 'Talk to staff' button on every chat screen and a visible state when staff own the chat. Done "
    "when: renders in English and Hindi and passes axe.", acs=[1, 3], deps=[be, "P8-S04-T05"])
s.t("SEC", SECE, 2, "Review the AI pause for bypasses",
    "Check that no queued agent turn replies after a handoff, that release is staff-only, and audit content. Verifies CTL-49 and CTL-57. Done when: "
    "findings fixed with tests.", acs=[3, 5], deps=[be])
s.qa(4, "Automate: AC1 each phrase and the button mid-Flow; AC2 after-hours message with emergency filter still running; AC3 no AI reply while "
    "owned; AC4 button after 3 tool failures; AC5 audit content. Done when: all five criteria pass in CI.", deps=[be])

# ---------------------------------------------------------------- E03-S06
s = Story("E03-S06", sec="SMS and email delivery-report webhooks and patient contact data",
          doc="SMS and email provider variables in .env.example and the fallback runbook")
db = s.t("DB", DBA, 3, "Link fallback attempts and record channel opt-outs",
    f"Tenant revision: `fallback_of_message_id` on {T('messages')} (backend LLD 10 Proposed), so the 30-minute rule sees that a fallback already went out, and {T('channel_opt_outs')} (holder, channel, source, "
    f"time; data LLD 3.7) for STOP replies and channel opt-outs. Done when: the revision round-trips.", acs=[2, 6], deps=[ref("E03-S02", "db")],
    tag="db")
sms = s.t("INT", INTE, 8, "Send SMS through the DLT-aware provider port with idempotent retries",
    f"`{CHN}/infra/sms/` implementing the `SmsProvider` port (provider chosen in P4, BE-22), which P4-S07-T02's WhatsApp-to-SMS fallback calls, so the SMS "
    f"goes out on the tenant's DLT template and sender ID (AC1): DLT entity, header and template ids per send, our message "
    f"id as client reference, a status lookup before any resend, up to 3 retries with jittered backoff over at most 10 minutes, then the DLQ and an "
    f"alert, so no duplicate SMS (AC5); delivery reports on {EP('POST /v1/sms/{provider}/{channel_account_id}')} verified per provider (Not verified "
    f"until chosen); STOP replies recorded as opt-outs where two-way DLT SMS exists (AC6). Done when: AC1's DLT send, AC5 and AC6 pass against the provider sandbox and a "
    f"fault-injecting fake.", acs=[1, 5, 6], deps=[db, "P4-S05-T01"], tag="sms")
em = s.t("INT", INTE, 4, "Send branded email with a plain-text part through SES",
    f"`{CHN}/infra/email.py` with Amazon SES v2 in ap-south-1 from the tenant's verified domain (BE-23): HTML and plain-text parts, hospital branding, "
    f"no clinical content, documents only as OTP links (AC3). Done when: a staging send shows both parts.", acs=[3], deps=[db], tag="email")
be = s.t("BE", BE, 8, "Add E03-S06's extra fallback rules: undelivered after 30 minutes, no WhatsApp, unregistered template, opt-out",
    f"`{CHN}/app/outbound.py` on top of P4-S07: P4-S07-T02 is the single owner of the WhatsApp-to-SMS fallback on `failed` (P4-S07-AC1, "
    f"E03-S06-AC1), and this task adds only E03-S06's extra rules, each sent once per message: "
    f"a reminder with no `delivered` 30 minutes after sending fires a {T('scheduled_jobs')} timer "
    f"that sends the SMS once, and a late `delivered` afterwards sends nothing more (AC2); a patient with no WhatsApp and a verified email gets SMS and "
    f"email (AC3); a purpose without a DLT-registered template is not sent, recorded as `sms_template_not_registered` (409 when the send was requested through the API) and the tenant admin alerted "
    f"(AC4); opted-out channels are skipped for every later non-emergency message (AC6). Done when: AC2-AC4 and AC6 pass in "
    f"`apps/backend/tests/integration/channels/test_fallback.py`.", acs=[2, 3, 4, 6],
    deps=[sms, em, ref("E03-S02", "worker"), ref("E03-S04", "be"), "P4-S07-T02", "P4-S08-T02"], tag="be")
s.t("SEC", SECE, 3, "Review fallback sending for duplicates, opt-outs and report verification",
    "Check DLR verification and dedupe, that opt-outs cannot be overridden except for emergencies, and that SMS and email bodies carry no clinical "
    "text or OTP in logs. Verifies CTL-28, CTL-29 and CTL-37. Done when: findings fixed with tests.", acs=[5, 6], deps=[be])
s.t("DOC", OPSE, 2, "Add SMS and email settings to .env.example and the fallback DLQ to the runbook",
    "`apps/backend/.env.example` (SES region and configuration set, SMS provider secret names), `docs/operations/runbook.md` (SMS DLQ alert, "
    "unregistered template alert). Done when: both updated.", acs=[4, 5], deps=[be])
s.qa(6, "Automate: AC1 one SMS after `failed` with linked records; AC2 SMS at 30 minutes and none after a late delivered; AC3 SMS and email with "
    "plain text; AC4 unregistered template recorded and alerted; AC5 provider 5xx retried 3 times then DLQ, no duplicate; AC6 opt-out honoured. Done "
    "when: all six criteria pass in CI.", deps=[be, "P4-S07-T02"])
