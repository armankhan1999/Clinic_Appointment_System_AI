"""E03 Omnichannel front door, WhatsApp first: stories S07-S11."""
from common import (BE, DBA, FEE, INTE, OPSE, UI, SECE, EP, EV, P, T, Story, ref)

CHN = "apps/backend/src/clinic/channels"
WA = f"{CHN}/infra/whatsapp"
PLT = "apps/backend/src/clinic/platform"

# ---------------------------------------------------------------- E03-S07
s = Story("E03-S07", sec="patient sessions, OTP abuse, embedding and third-party scripts on hospital websites",
          doc="embed snippet guide for hospitals and web-chat configuration endpoint")
be = s.t("BE", BE, 6, "Book from the widget through the patient API with OTP limits and no OTP leakage",
    f"{EP('POST /api/patient/v1/otp/challenges', 'POST /api/patient/v1/slot-holds', 'POST /api/patient/v1/appointments')}: after OTP verification the "
    f"widget picks a family member (E06-S03-T01's picker), doctor and slot and shows the same Confirm step, and the booking goes through the shared "
    f"`Booking.book` (AC1); a sixth OTP request for one number within an hour returns 429 {P('rate_limited')} with `Retry-After` and sends no SMS, "
    f"under P8-S03's limit of at most 5 codes per number per hour, which backend LLD rate class O also sets (AC4); the "
    f"OTP never appears in a response body or log (AC6). Done when: AC1, AC4 and AC6 pass in "
    f"`apps/backend/tests/integration/channels/test_widget_booking.py`.", acs=[1, 4, 6], deps=["P8-S03-T02", "P8-S04-T01", "E06-S03-T01"], tag="be")
emb = s.t("BE", BE, 4, "Let admins register the website origins that P8-S04's embed allows",
    f"{EP('GET /api/v1/web-chat/config', 'PATCH /api/v1/web-chat/config')} list and change the tenant's registered website origins, stored as the "
    f"{T('platform.tenant_domains')} rows of kind `widget_origin` that P8-S04-T01 reads to set `frame-ancestors` per request and to refuse and log "
    f"loads from any other origin (AC2); every change is audited. No second origin check or refusal log is built here. Done when: an origin added "
    f"here is allowed and a removed one is refused in `apps/backend/tests/integration/channels/test_embed_origins.py`.",
    acs=[2], deps=[be, "P8-S04-T01"], tag="emb")
chat = s.t("BE", BE, 3, "Run every web-chat turn of P8-S04's adapter through the E10 guards, citations and handoff action",
    f"No new adapter: E03-S07 reuses P8-S04-T02's web-chat adapter and its endpoints "
    f"({EP('POST /api/patient/v1/chat/sessions', 'POST /api/patient/v1/chat/sessions/{chat_id}/messages', 'GET /api/patient/v1/chat/sessions/{chat_id}/events')}). "
    f"This task makes sure every web-chat turn runs the E10 emergency filter first and the grounding check after the model, that answers carry "
    f"citations (E10-S04), and that every event carries the `Talk to staff` action that P8-S04-T03 serves (AC3). Done when: AC3 passes for an "
    f"OPD-timings question in `apps/backend/tests/integration/channels/test_web_chat_guards.py`.",
    acs=[3], deps=[be, "P8-S04-T02", "P8-S04-T03", "E10-S02-T01", "E10-S02-T03", "E10-S04-T03"], tag="chat")
fe = s.t("FE", FEE, 6, "Add the booking flow to the embed and keep chat and sessions safe inside the hospital's page",
    "`apps/patient/app/[lang]/embed/book/page.tsx` inside P8-S04-T04's loader frame, with P8-S04-T05's chat client reused for "
    "`apps/patient/app/[lang]/embed/chat/page.tsx`: inside the hospital's page chat calls send the short-lived `X-Chat-Token` header, never a "
    "cookie (BE-24); OTP and payment steps open a new top-level tab on the tenant's patient domain, which sets the `HttpOnly`, `Secure`, "
    "`SameSite=Lax` session cookie; where the frame cannot use that cookie the chat offers 'Continue in the patient app'; no third-party script or "
    "tracker loads (AC6). The `frame-ancestors` header comes from P8-S04-T01 with the origins registered in E03-S07-T02 (AC2). Done when: header, "
    "cookie and network-log assertions pass in Playwright.", acs=[2, 6], deps=[emb, chat, "P8-S04-T04", "P8-S04-T05"], tag="fe")
ui = s.t("FE", UI, 8, "Design the widget's booking steps for 320 px phones inside P8-S04's widget shell",
    "In P8-S04-T06's embedded widget shell: booking steps (family member, doctor, slot, name and date-of-birth confirmation, Confirm) and `Talk to "
    "staff` on every screen, at 320 px width, in English and Hindi (patient-facing), with logical focus order, visible focus, accessible names and "
    "status never by colour alone. Done when: AC5's keyboard, contrast and axe checks pass in CI; NVDA and TalkBack are in QA's manual release "
    "pass.", acs=[1, 3, 5], deps=[fe, "P8-S04-T06"], tag="ui")
s.t("SEC", SECE, 6, "Review the embedded widget for clickjacking, session, OTP abuse and tracker risks",
    "Test framing from unregistered origins, cookie attributes in third-party iframes, OTP enumeration and rate limits, token leakage in URLs and logs, "
    "and CSP against injected scripts. Verifies CTL-75, CTL-13, CTL-22 and CTL-02. Done when: findings fixed with tests.",
    acs=[2, 4, 6], deps=[fe])
s.t("DOC", BE, 2, "Add widget booking and origin registration to the hospital embed guide",
    "Extend P8-S04-T08's embed guide for hospitals with the booking steps, registering website origins in the console, and the OTP and payment "
    "top-level tabs. Done when: a hospital web team can embed the booking widget from the guide alone.", acs=[1, 2], deps=[fe, "P8-S04-T08"])
s.qa(8, "Automate: AC1 widget booking on a registered domain through the shared service; AC2 unregistered domain refused and logged by P8-S04-T01's "
    "header with origins registered here; AC3 web chat answer with citations and guards; AC4 sixth OTP within an hour gets 429 with Retry-After and "
    f"no SMS; AC5 Playwright at 320 px with keyboard and axe in English and Hindi, plus the manual NVDA and TalkBack pass QA records for the release; AC6 no third-party requests, the header token "
    "inside the frame, the cookie set only in the top-level tab, the 'Continue in the patient app' fallback, and no OTP in bodies or logs. Done when: "
    "all six criteria pass in CI.", deps=[ui])

# ---------------------------------------------------------------- E03-S08
s = Story("E03-S08", sec="bot tokens, webhook secrets and inbound webhooks",
          doc="Telegram cut-over runbook and removal of TELEGRAM_BOT_TOKEN from .env.example")
en = s.t("INT", INTE, 6, "Enable and disable a tenant's Telegram bot in webhook mode",
    f"`{CHN}/infra/telegram.py` and {EP('POST /api/v1/channel-accounts/telegram', 'PATCH /api/v1/channel-accounts/{account_id}')}: store the bot "
    f"token encrypted, call `getMe` for the bot id (the {T('platform.channel_routes')} key), generate a 64-character secret and call `setWebhook` with "
    f"the tenant's gateway URL, `secret_token`, `allowed_updates` and `max_connections` (AC1); disabling calls `deleteWebhook`, disables the route and "
    f"writes audit `channel.telegram.disabled` (AC5). Done when: AC1 and AC5 pass against a fake Bot API in "
    f"`apps/backend/tests/integration/channels/test_telegram_account.py`.", acs=[1, 5], deps=[ref("E03-S01", "db"), "P2-S03-T01"], tag="enable")
gw = s.t("INT", INTE, 4, "Verify the secret header and deduplicate updates in the gateway",
    f"{EP('POST /v1/telegram/{channel_account_id}')}: constant-time compare of `X-Telegram-Bot-Api-Secret-Token`; missing or wrong returns 403, "
    f"stores nothing and records `security.webhook_secret_invalid` (AC2); `{{bot_id}}:{{update_id}}` is the provider event id in "
    f"{T('webhook_inbox')}, so a retried update is processed once (AC3). Done when: AC2 and AC3 pass in the gateway tests.",
    acs=[2, 3], deps=[en, "P4-S04-T02"], tag="gw")
be = s.t("BE", BE, 4, "Move Telegram handling into the channel adapter and keep tenant 1's users",
    f"Move rendering and sending from `apps/backend/src/clinic/bot/telegram_app.py` into `{CHN}/infra/telegram.py` (backend LLD 6.10), map inbound "
    f"updates to the message model, and resolve existing tenant-1 users by `telegram_user_id` to their account holder after E06-S01, so they see "
    f"upcoming appointments without re-registering (AC4). Done when: AC4 passes on a seeded Phase 1 copy.", acs=[4], deps=[gw, "E06-S01-T02"], tag="be")
ops = s.t("OPS", OPSE, 4, "Cut tenant 1 over from long polling to webhook mode",
    "Stop the polling process (`bot/__main__.py`, Phase 1 D-18), then call `setWebhook` for tenant 1's bot; remove the polling service from the ECS "
    "task definitions and add a CI check that fails if any entrypoint calls `run_polling` (AC1). Done when: staging runs with no polling process and "
    "updates arrive through the gateway.", acs=[1], deps=[be], tag="ops")
s.t("SEC", SECE, 3, "Review Telegram token storage and webhook secret handling",
    "Check token encryption, secret length and character set, constant-time compare, rotation, and that the bot token never reaches logs. Verifies "
    "CTL-28, CTL-29, CTL-40 and CTL-30. Done when: findings fixed with tests.", acs=[1, 2], deps=[gw])
s.t("DOC", OPSE, 2, "Write the Telegram cut-over runbook and update .env.example",
    "`docs/operations/runbook.md` (cut-over order, rollback, secret rotation) and remove `TELEGRAM_BOT_TOKEN` from `apps/backend/.env.example`. "
    "Done when: both updated.", acs=[1, 5], deps=[ops])
s.qa(6, "Automate: AC1 setWebhook with a 32+ character secret and no polling process; AC2 403 with nothing stored and the security event; AC3 retried "
    "update processed once; AC4 Phase 1 users keep their appointments; AC5 deleteWebhook, no updates accepted, audit. Done when: all five criteria "
    "pass in CI.", deps=[ops])

# ---------------------------------------------------------------- E03-S09
s = Story("E03-S09", sec="billing accuracy and tenant isolation of message usage", doc="message usage endpoint")
db = s.t("DB", DBA, 2, "Seed the WhatsApp and SMS meters",
    f"Platform revision: rows in {T('platform.features')} for meters `meter.whatsapp_message` (attributes category, billable, pricing type, purpose) "
    f"and `meter.sms_segment` (purpose), as in the data LLD 3.2 meter catalogue. Done when: the meters exist and the revision round-trips.", acs=[1, 4],
    deps=[ref("E05-S07", "db"), "P2-S07-T01"], tag="db")
mt = s.t("BE", BE, 6, "Meter WhatsApp messages by Meta's pricing object with the send's purpose, and SMS by segments",
    f"`{CHN}/app/metering.py` consumer of {EV('message.status_changed')}: a status carrying a `pricing` object writes one `meter.whatsapp_message` "
    f"usage event through `Metering.record_usage` with tenant, facility (the conversation's branch), category, billable flag, pricing type, the "
    f"purpose recorded on the send by P4-S07-T01's `Outbound.send` (for example `reminder`, `queue_update`, `journey`, `survey`; a reporting "
    f"attribute, never a second event or charge) and the message id as idempotency key (AC1); the meter trusts Meta's `billable` flag, so a "
    f"utility template inside an open window after 1 October 2026 with `pricing.type = regular` is billable utility (AC2); a repeated status leaves "
    f"one event (AC3); an SMS of 2 segments meters 2 `meter.sms_segment` against the provider message id (AC4). This consumer is the single writer of the usage event for a delivered "
    f"WhatsApp message (key `msg:<provider message id>`, meter `meter.whatsapp_message` with `attributes.purpose`); P4-S07-T03 calls it instead of "
    f"writing usage itself. Not "
    f"verified: current `pricing` field names. Done when: AC1-AC4 pass in `apps/backend/tests/integration/channels/test_message_metering.py`.",
    acs=[1, 2, 3, 4], deps=[db, ref("E05-S07", "be"), ref("E03-S02", "worker"), ref("E03-S06", "sms"), "P4-S07-T01"], tag="meter")
rc = s.t("INT", INTE, 6, "Reconcile monthly WhatsApp counts per category with Meta analytics",
    f"Monthly job per number: fetch Meta's analytics by category (or, where that endpoint is not available, read the hospital's Meta "
    f"billing export that operations upload through E05-S07-T04's provider-bill upload), compare with ledger counts, and open a reconciliation task for SlotSense "
    f"operations in {T('platform.support_tickets')} when any category differs by more than 1% (AC5). Not verified: the analytics endpoint and fields. "
    f"Done when: AC5 passes against recorded analytics responses and a sample billing export.", acs=[5], deps=[mt, ref("E05-S07", "recon")], tag="recon")
api = s.t("BE", BE, 2, "Return 404 for another tenant's message usage",
    f"{EP('GET /api/v1/tenant/usage/events/{usage_event_id}')} for the finance manager reads through RLS; another tenant's id returns 404 "
    f"{P('not_found')}, nothing changes and `security.cross_tenant_denied` is audited (AC6). Done when: AC6 passes with the service filter removed.",
    acs=[6], deps=[mt], tag="api")
s.t("SEC", SECE, 3, "Review message metering for double counting and isolation",
    "Check idempotency keys across WhatsApp and SMS, that pricing data is trusted only from verified webhooks, and cross-tenant reads. Verifies "
    "CTL-24, CTL-29 and CTL-16. Done when: findings fixed with tests.", acs=[3, 6], deps=[api])
s.t("DOC", BE, 1, "Document the message usage endpoint and meters",
    "`docs/api/staff-api.md`: usage event endpoint and the two meters. Done when: documented.", acs=[1, 6], deps=[api])
s.qa(6, "Automate: AC1 event fields from a pricing status, with the send's purpose and no second event; AC2 regular utility inside the window billable; AC3 duplicate status one event; AC4 two "
    "segments; AC5 2% difference opens a task, from analytics and from an uploaded billing export; AC6 cross-tenant 404 with RLS-only check. Done when: all six criteria pass in CI.",
    deps=[rc, api])

# ---------------------------------------------------------------- E03-S10
s = Story("E03-S10", sec="logo uploads, plan gating and tenant isolation of channel settings",
          doc="channel, branding and language tenant settings")
db = s.t("DB", DBA, 3, "Add channel switches and default language to tenant and branch settings",
    f"Settings document keys in {T('clinic_settings', 'branch_settings')} (P2-S06): `channels.whatsapp`, `channels.sms`, `channels.email`, "
    f"`channels.telegram`, `channels.web_chat`, `default_language`, validated by the settings schema, with defaults for existing tenants. Done when: "
    f"the revision round-trips and tenant 1 keeps its current channels.", acs=[1], deps=["P2-S06-T01"], tag="db")
be = s.t("BE", BE, 6, "Save channel settings with branch overrides, plan checks and a queued-message warning",
    f"{EP('PATCH /api/v1/tenant/settings', 'PATCH /api/v1/branches/{branch_id}/settings', 'GET /api/v1/branches/{branch_id}/settings')}: a branch "
    f"override is stored and the effective value per branch is returned (AC1); turning WhatsApp off returns the count of queued messages that will use "
    f"the fallback and saves only with confirmation (AC3); web chat without the plan entitlement returns 403 {P('feature_not_in_plan')} naming the "
    f"plan that includes it (AC4); every change writes audit `settings.channels.updated` with no phone number, OTP, token or clinical text (AC5). "
    f"Done when: AC1, AC3-AC5 pass in `apps/backend/tests/integration/channels/test_channel_settings.py`.",
    acs=[1, 3, 4, 5], deps=[db, "P2-S07-T02", "P2-S06-T03"], tag="be")
lg = s.t("BE", BE, 3, "Strip logo metadata and keep every rendered logo at most 200 KB in the shared branding upload",
    f"One logo rule for E03-S10 and E05-S06: PNG or SVG, at most 512 KB uploaded; E05-S06-T05 returns 413 {P('payload_too_large')} and 415 "
    f"{P('unsupported_media_type')}, which the console shows as field errors, stores nothing on refusal and sanitises SVGs. This task adds the shared "
    f"post-upload step: strip metadata from every logo and optimise it so the rendered file is at most 200 KB (AC2; frontend LLD 12.17). Done when: "
    f"AC2 passes, including a 500 KB PNG rendered at 200 KB or less with no metadata.", acs=[2], deps=[ref("E05-S06", "brand")], tag="logo")
fe = s.t("FE", FEE, 3, "Add channel settings client with effective values and confirmation",
    "Client for settings with If-Match; the queued-count confirmation round trip; `FEATURE_NOT_IN_PLAN` mapping. Done when: Vitest covers both flows.",
    acs=[3, 4], deps=[be], tag="fe")
ui = s.t("FE", UI, 6, "Build channel settings with branch overrides and effective values",
    "Channels section of `apps/web/app/(staff)/settings/channels/page.tsx` and branch overrides on `settings/branches/[branchId]`: switches per "
    "channel, default language, effective value per branch with source, confirmation dialog with the queued count. Done when: AC6 passes keyboard, "
    "contrast and axe checks in CI in English (staff Hindi from R2); NVDA and TalkBack are in QA's manual release pass.", acs=[1, 3, 6], deps=[fe], tag="ui")
s.t("SEC", SECE, 2, "Review channel settings for scope, entitlement and upload safety",
    "Check branch-scope writes, entitlement enforcement server-side, and the upload pipeline for the logo. Verifies CTL-03, CTL-15 and CTL-55. Done "
    "when: findings fixed with tests.", acs=[2, 4], deps=[lg])
s.t("DOC", BE, 2, "Document channel settings and branch overrides",
    "`docs/api/staff-api.md`: setting keys, override rules, the queued-count confirmation. Done when: documented.", acs=[1, 3], deps=[be])
s.qa(6, "Automate: AC1 Pune-only web chat and effective values; AC2 413 and 415 refusals with nothing stored, metadata stripped, a sanitised SVG and a rendered logo of at most 200 KB; AC3 12 queued messages shown and confirm "
    "required; AC4 plan refusal naming the plan; AC5 audit content; AC6 Playwright with axe, plus the manual NVDA and TalkBack pass QA records for the release. Done when: all six criteria pass in CI.",
    deps=[be, lg, ui])

# ---------------------------------------------------------------- E03-S11
s = Story("E03-S11", sec="Meta account webhooks and alerts that must carry no patient data",
          doc="runbook for quality drops and Meta outages")
q = s.t("BE", BE, 4, "Store quality rating and messaging tier changes and alert on a drop to low",
    f"Account-update webhooks processed by the `inbox-messaging` consumer update `quality_rating` and `messaging_tier` on {T('channel_accounts')}; a "
    f"drop to `low` alerts the tenant's admins and SlotSense operations within 5 minutes (AC1). Not verified: webhook field names. Done when: AC1 "
    f"passes with recorded payloads.", acs=[1], deps=[ref("E03-S02", "worker")], tag="quality")
br = s.t("BE", BE, 6, "Open a Meta circuit breaker on 5xx bursts, divert urgent messages to SMS and release the rest at the tenant's pace",
    f"`CallPolicy` for Meta sends (BE-31, P4-S05) with breaker state in Valkey: at 50% 5xx over 60 s (minimum 10 calls) it opens, pauses sending for "
    f"60 s, then probes half-open; time-critical messages switch to the E03-S06 SMS fallback and non-urgent ones wait instead of failing (AC3); on "
    f"close, queued messages go out at no more than the tenant's messaging limit (Valkey token bucket per number) and none twice, by idempotency key "
    f"(AC4). Done when: AC3 and AC4 pass with a fault-injecting Meta fake.", acs=[3, 4], deps=[q, ref("E03-S06", "be"), "P4-S05-T02"], tag="breaker")
ops = s.t("OPS", OPSE, 4, "Alert when more than 5% of a tenant's messages fail in a rolling hour",
    "A per-tenant failure-rate metric with error codes as dimensions through the ADOT collector and an alarm that fires above 5% in a rolling hour "
    "with the top 3 error codes and no patient data (AC2); terraform in `infrastructure/terraform/modules/observability/`. Done when: AC2 fires in "
    "staging with injected failures.", acs=[2], deps=[q, "P5-S04-T03"], tag="ops")
fe = s.t("FE", FEE, 2, "Add number-health client in the ops and staff consoles",
    "Queries for quality, tier and failure rate per channel account. Done when: Vitest covers the states.", acs=[1, 2], deps=[ops], tag="fe")
ui = s.t("FE", UI, 4, "Show number quality, messaging limit and failure rate",
    "Number health on `apps/web/app/(staff)/settings/channels/page.tsx` and a per-tenant list on an ops page `apps/ops/app/channels/page.tsx`, "
    "with text status and no patient data. Done when: renders and passes axe.", acs=[1, 2], deps=[fe], tag="ui")
s.t("SEC", SECE, 2, "Review alerts and the breaker path for data exposure and abuse",
    "Check alert payloads for personal data, that account webhooks are verified like message webhooks, and that the breaker cannot be forced open by "
    "one tenant for others. Verifies CTL-27, CTL-28 and CTL-58. Done when: findings fixed with tests.", acs=[2, 3], deps=[br])
s.t("DOC", OPSE, 2, "Write the runbook for quality drops and Meta outages",
    "`docs/operations/runbook.md`: acting on a `low` rating, reading the failure alarm, what the breaker does and how to watch queued messages. "
    "Done when: documented.", acs=[1, 3], deps=[br])
s.qa(4, "Automate: AC1 rating stored and alerts within 5 minutes; AC2 alarm at 5% with top 3 codes and no patient data; AC3 breaker opens, SMS for "
    "urgent and waiting for the rest; AC4 paced release with no duplicates. Done when: all four criteria pass in CI.", deps=[br, ui])
