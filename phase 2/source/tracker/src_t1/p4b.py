"""P4 Async and messaging backbone: stories S05-S08."""

from common import BE_AGENT, OPS_AGENT, UI, qa, story, t

story(
    "P4-S05",
    t("BE", "Build one outbound HTTP policy with timeouts and jittered retries",
      "`apps/backend/src/clinic/shared/http.py` (backend LLD 6.7): one `httpx.AsyncClient` per provider with explicit connect and read "
      "timeouts from configuration (for example 10 s, Proposed); up to 3 retries waiting about 1, 2 and 4 s with full jitter, honouring "
      "`Retry-After`, only for idempotent requests or provider-idempotent writes; 400, 401, 403 and 422 are never retried and the "
      "provider's error code is recorded; after the last retry the job returns to its queue with backoff. Bodies are never logged. Done "
      "when: P4-S05-AC1 and AC4 pass.",
      8, acs=[1, 4], deps=["P4-S02-T03"]),
    t("BE", "Add circuit breakers keyed by provider and tenant account with state-change telemetry",
      "In `shared/http.py`: a breaker per provider and, for tenant-owned endpoints (HIS, gateways), per tenant account; it opens when 50% "
      "of calls fail within 60 s (Proposed), fails fast with `provider_unavailable` to internal callers and 503 `PROVIDER_UNAVAILABLE` when an API caller sees it, "
      "and allows one probe every 30 s until a success closes it; each state change emits a metric and a log line with provider, tenant "
      "and state. Done when: P4-S05-AC2, AC3 and AC5 pass.",
      6, acs=[2, 3, 5], deps=["T01"]),
    qa("Automate the retry and circuit-breaker acceptance tests",
       "`apps/backend/tests/unit/test_http_policy.py` with `httpx.MockTransport` and a fixed clock: a timeout retries at about 1, 2 and 4 "
       "s with jitter, gives up after 3 and the job is re-queued with backoff (AC1); 50% failures in 60 s opens the breaker, the next call "
       "fails fast with `provider_unavailable` (503 `PROVIDER_UNAVAILABLE` through the API) and one probe per 30 s closes it on success (AC2); tenant A's HIS breaker open leaves tenant B's calls "
       "unaffected (AC3); 400, 401, 403 and 422 are not retried and the provider code is recorded (AC4); each transition emits the metric "
       "and log fields (AC5). Done when: all pass.",
       6, deps=["T02"]),
)

story(
    "P4-S06",
    t("BE", "Replay failed inbox events, outbox rows and dead letters for one tenant from the ops API",
      "`POST /api/ops/v1/tenants/{tenant_id}/replays` (not yet in backend LLD 7.5; requires an active access grant) taking event ids or a "
      "time range, a reason and a ticket ID: resets each selected `webhook_inbox`, `outbox_events` or `dead_letters` row so it is "
      "re-enqueued exactly once; handlers stay idempotent through `consumed_events`; a selection that spans two tenants is refused with "
      "422; audit `replay.started` records operator, tenant, range, reason and ticket ID in the tenant's `audit_log` and the platform "
      "audit log. Done when: P4-S06-AC1, AC3 and AC4 pass.",
      8, acs=[1, 3, 4], deps=["P4-S04-T04", "P4-S01-T04", "P3-S08-T05"]),
    t("BE", "Track replay progress and skip events already applied",
      "`GET /api/ops/v1/replays/{replay_id}` with succeeded, failed and skipped counts; replayed events whose idempotency key was already "
      "consumed are counted as skipped and change nothing; DLQ messages are copied into `dead_letters` (backend LLD 8.7) so they can be "
      "replayed from the source of truth. Done when: P4-S06-AC1 counts and AC2 pass.",
      4, acs=[1, 2], deps=["T01"]),
    t("OPS", "Grant the ops backend the queue redrive permission",
      "IAM for `sqs:StartMessageMoveTask` and DLQ read on the ops backend task role only, used by `POST /api/ops/v1/queues/{queue_name}/"
      "redrive` (backend LLD 7.5); CloudTrail records each redrive. Done when: redrive works from the ops role and is denied elsewhere "
      "(P4-S06-AC1).",
      2, acs=[1], deps=["P4-S02-T01"]),
    t("FE", "Wire the replay data layer and progress polling in `apps/ops`",
      "API hooks for creating a replay and polling its status every 2 s until done, with the `Idempotency-Key` on submit and the "
      "two-tenant refusal shown as a field error. Done when: Vitest tests cover submit, progress and refusal (P4-S06-AC1, AC4).",
      3, acs=[1, 4], deps=["T02", "P3-S08-T02"]),
    t("FE", "Design the replay screen in the operations console",
      "`apps/ops/app/tenants/[id]/replays/page.tsx` (new route, not in frontend LLD 12.7): choose source (inbox, outbox, dead letters), "
      "ids or time range, reason and ticket ID, confirmation with the message count, and the results with succeeded and failed counts. "
      "Done when: axe passes (P4-S06-AC1, AC3).",
      6, acs=[1, 3], deps=["T04"], agent=UI),
    t("SEC", "Review replay authorization and tenant scoping",
      "Verifies CTL-14 (operator access model) and CTL-29 (idempotent inbox and replay window): replay needs a grant, stays inside one "
      "tenant, and is audited. Done when: findings closed (P4-S06-AC3, AC4).",
      2, acs=[3, 4], deps=["T01"]),
    t("DOC", "Write the replay runbook",
      "`docs/operations/runbooks/replay-failed-messages.md`: when to redrive versus replay, choosing ranges, reading results, and the "
      "ticket and reason rules. Done when: reviewed by on-call (P4-S06-AC1, AC3).",
      2, acs=[1, 3], deps=["T02"], agent=OPS_AGENT),
    qa("Automate the replay acceptance tests",
       "`apps/backend/tests/integration/test_replay.py` and `apps/ops/tests/e2e/replay.spec.ts`: 120 failed inbox events for tenant A "
       "between 10:00 and 11:00 are re-enqueued once each and the screen shows succeeded and failed counts (AC1); an already processed "
       "event is skipped by its idempotency key with no side effect (AC2); the audit row has operator, tenant, range, reason and ticket ID "
       "(AC3); a selection spanning two tenants is refused (AC4). Done when: all pass.",
       8, deps=["T05", "T06", "T07"]),
)

story(
    "P4-S07",
    t("BE", "Build the `notify` service that chooses the channel and respects consent and quiet hours",
      "`apps/backend/src/clinic/channels/app/outbound.py` `Outbound.send(message, purpose)` (backend LLD 6.9, 10.1): picks WhatsApp, then "
      "SMS, then email from the patient's preference and the tenant's channels; renders the approved template in the patient's language; "
      "checks consent through a `ConsentChecker` port in `apps/backend/src/clinic/shared/ports.py` (compliance binds `Consents.has_consent` over the `consent_records` ledger to it in E02-S02-T03, which depends on this service, so this task needs only the port; tests bind a fake at the port) and records skip reason `consent_withdrawn`; holds "
      "non-urgent messages in quiet hours (tenant setting, default 21:00-08:00 Proposed, in the branch's time zone) while emergency "
      "replies and same-day changes go at once; each attempt is a `notifications` row. Done when: P4-S07-AC2 and AC3 pass.",
      8, acs=[2, 3], deps=["P4-S01-T05", "P2-S06-T02", "P4-S08-T01"]),
    t("INT", "Fall back from WhatsApp to the tenant's DLT-registered SMS template on a permanent failure",
      "Single build owner of the WhatsApp-to-SMS permanent-failure fallback inside `notify`: map a permanent WhatsApp failure (for "
      "example the number is not on WhatsApp) from the status processing of E03-S02-T03 or the send response, then send the SMS version "
      "on the tenant's DLT-registered template (templates from E03-S04-T02) through the DLT-aware SMS port of E03-S06-T02 within 2 "
      "minutes; both attempts are recorded on `notifications`. E03-S06-T04 adds its further rules (undelivered after 30 minutes, "
      "unregistered template, email) on top of this task and should depend on it, not rebuild it. Done when: P4-S07-AC1 passes.",
      6, acs=[1], deps=["T01", "E03-S02-T03", "E03-S04-T02", "E03-S06-T02"]),
    t("BE", "Mark delivery from status webhooks and meter it through the single WhatsApp metering writer",
      "On a provider 'delivered' status (processed from the inbox) set the message `delivered` and pass the status to the WhatsApp "
      "metering writer of E03-S09-T02 (`apps/backend/src/clinic/channels/app/metering.py`), which is the single writer of the usage "
      "event: one `meter.whatsapp_message` row with the provider's pricing category and the send's `attributes.purpose` (never a second "
      "event or charge), idempotency key `msg:<provider message id>`. This task writes no usage itself; it supplies the purpose recorded "
      "by `Outbound.send` and the delivered status. Done when: P4-S07-AC4 passes (one usage event per delivered message even when the "
      "status arrives twice).",
      4, acs=[4], deps=["T01", "E03-S09-T02"]),
    t("BE", "Refuse to send when a template variable is missing",
      "Template rendering in `channels/app/templates.py` validates every variable before sending; a missing one sends nothing and "
      "returns `template_render_failed` naming the template and the variable to the calling feature, rendered as 422 "
      "`TEMPLATE_RENDER_FAILED` when an API caller sees it (backend LLD 11.1). Done when: "
      "P4-S07-AC5 passes.",
      3, acs=[5], deps=["T01"]),
    t("SEC", "Review consent checks, message content and channel fallback",
      "Verifies CTL-37 (patient message hygiene) and CTL-44 (consent ledger): no message bypasses consent, fallbacks reuse approved "
      "templates only, logs hold no message text or full phone numbers. Done when: findings closed (P4-S07-AC1, AC2, AC5).",
      3, acs=[1, 2, 5], deps=["T02", "T04"]),
    t("DOC", "Document quiet hours and channel fallback as tenant settings",
      "Admin guide and `docs/api/staff-api.md` entries for the quiet-hours setting, which messages count as urgent, and the fallback "
      "order. Done when: reviewed (P4-S07-AC1, AC3).",
      2, acs=[1, 3], deps=["T01"], agent=BE_AGENT),
    qa("Automate the notification service acceptance tests",
       "`apps/backend/tests/integration/test_notify.py` with WhatsApp and SMS adapter fakes at the provider boundary: a permanent WhatsApp "
       "failure sends the DLT SMS within 2 minutes and records both attempts (AC1); withdrawn consent sends nothing with "
       "`consent_withdrawn` (AC2); a 22:30 non-urgent message is held until 08:00 branch time while an emergency reply goes at once (AC3); "
       "a delivered status marks the message and the E03-S09-T02 writer leaves exactly one usage event with key `msg:<provider message id>` even when the status arrives twice (AC4); a missing variable "
       "sends nothing, the caller gets `template_render_failed` naming template and variable, and an API caller gets 422 "
       "`TEMPLATE_RENDER_FAILED` (AC5). Done when: all pass.",
       8, deps=["T03", "T05", "T06"]),
)

story(
    "P4-S08",
    t("BE", "Compute due times from UTC instants and the branch's IANA time zone",
      "`apps/backend/src/clinic/shared/clock.py` (backend LLD 6.7): `Clock` protocol, `FixedClock` for tests, and helpers converting "
      "between UTC and a branch's zone; due times are stored in UTC and the scheduler fires them within 1 minute. Done when: a 10:00 "
      "`Asia/Kolkata` appointment (04:30 UTC) has its 2-hour reminder due at 02:30 UTC and sent between 08:00 and 08:01 local "
      "(P4-S08-AC1).",
      4, acs=[1], deps=["P4-S03-T02"]),
    t("BE", "Fire one-off timers from `scheduled_jobs` once, oldest first, after downtime",
      "`scheduled_jobs` rows (job kind, subject, `due_at` UTC, unique idempotency key per tenant) written in the same transaction as the "
      "business change; job `timers.fire_due` every minute sends due rows oldest first and marks them fired, so items that fell due "
      "during scheduler downtime fire once on recovery. Recurring reminders are claimed by `reminders.enqueue_due` instead (the backlog "
      "places them in `scheduled_jobs`; backend LLD 8.5 and data LLD keep them in `reminders`, flagged). Done when: P4-S08-AC2 passes.",
      6, acs=[2], deps=["T01"]),
    t("BE", "Skip holidays and weekly offs for business-day timers but never for calendar-hour timers",
      "Business-day arithmetic in `shared/clock.py` using the tenant's `holidays` (P4-S08-T06) and weekly offs for timers "
      "such as the internal rights-request target; calendar-hour timers (CERT-In 6 hours, DPDP 72 hours) never skip. Done when: "
      "P4-S08-AC3 passes.",
      4, acs=[3], deps=["T01", "T06"]),
    t("BE", "Recompute pending timers when a branch changes its time zone, with audit",
      "In the branch update use case: recompute pending `scheduled_jobs` rows and unsent reminders for that branch in the same "
      "transaction and write audit `branch.timezone_changed`. Done when: P4-S08-AC4 passes.",
      3, acs=[4], deps=["T02", "E01-S01-T02"]),
    qa("Automate the time-zone scheduling acceptance tests",
       "`apps/backend/tests/integration/test_timers.py` with a fixed clock: the Kolkata reminder is due at 02:30 UTC and sent in the "
       "08:00-08:01 local window (AC1); timers due while the scheduler was stopped fire once, oldest first (AC2); a business-day timer "
       "skips a configured holiday and weekly off while a 6-hour CERT-In timer does not (AC3); changing a branch zone recomputes pending "
       "rows and writes the audit row (AC4). Done when: all pass.",
       6, deps=["T03", "T04"]),
    t("DB", "Create the tenant holiday calendar the business-day timers read",
      "Added in the update pass (no task in any part created it): `holidays` born final with RLS template T1 and an index leading "
      "with `tenant_id` (data LLD 3.4 lists it in the org context of revision 0011), one row per holiday with tenant, optional branch, local "
      "date and name, plus the weekly-off days on `branch_settings`; reversible. E01-S08 and E19-S08 read it later. Done when: the tenancy "
      "lint and the cross-tenant suite pass for the table and P4-S08-AC3 has its storage.",
      3, acs=[3], deps=["E01-S01-T01", "P2-S06-T01"]),
)
