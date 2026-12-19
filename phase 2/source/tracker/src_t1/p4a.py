"""P4 Async and messaging backbone: stories S01-S04."""

from common import BE_AGENT, OPS_AGENT, qa, story, t

story(
    "P4-S01",
    t("DB", "Index unpublished outbox rows and add the due-tenant lookup function",
      "On `outbox_events` (born final in revision 0004): a partial index on unpublished rows leading with `tenant_id`, and a definer "
      "function returning only the ids of tenants with due, unpublished rows (no row content), as backend LLD 8.3 asks of section 3; "
      "`consumed_events` unique on (consumer, event_id). Done when: the relay's queries use index scans in `EXPLAIN` (P4-S01-AC2).",
      3, acs=[2], deps=["P2-S05-T01"]),
    t("BE", "Write domain events to the outbox in the business transaction",
      "`apps/backend/src/clinic/shared/outbox.py` (`DomainEvent`, `OutboxWriter.add`, backend LLD 6.6) used through the unit of work's writer: an `outbox_events` row with "
      "tenant ID, type (for example `appointment.booked`), version, ids-only payload, idempotency key (event id), FIFO group and "
      "traceparent; an event registry in `shared/events.py` with schema versions, and a test that fails on an unregistered type or a "
      "payload field outside the event's schema (no free-text clinical data). Done when: a booking commit has its outbox row and a "
      "rollback has none (P4-S01-AC1).",
      6, acs=[1], deps=["P2-S02-T01"]),
    t("BE", "Build the outbox relay that publishes in commit order per aggregate and survives SQS outages",
      "`apps/backend/src/clinic/shared/messaging/relay.py` in the worker (backend LLD 8.3): per cluster and per tenant, a transaction with "
      "the tenant's context and `pg_try_advisory_xact_lock` on the tenant's relay key, up to 100 rows `FOR UPDATE SKIP LOCKED` in id "
      "order, routed to queues by type, `MessageGroupId` and `MessageDeduplicationId` for FIFO, marked published in the same transaction; "
      "polling 200 ms when busy and 1 s when idle; relay-lag metric with a warning at 60 s and a page at 5 minutes; rows stay until "
      "published, so an outage loses nothing. Done when: P4-S01-AC2 and AC3 pass.",
      8, acs=[2, 3], deps=["T01", "T02", "P4-S02-T03"]),
    t("BE", "Make consumers idempotent with `consumed_events`",
      "Extend the consumer base (`shared/messaging/consumer.py`): each handler inserts (consumer, event_id) into `consumed_events` in its "
      "own unit of work and skips the work on conflict. Done when: a message republished after a relay crash between send and mark is "
      "ignored by its consumer (P4-S01-AC4).",
      3, acs=[4], deps=["T03", "P2-S03-T03"]),
    t("BE", "Move Phase 1 clinic notices onto the new outbox with unchanged behaviour",
      "`apps/backend/src/clinic/services/notifications.py` (lease loop and constants `:27-30`) writes through `OutboxWriter` and is "
      "delivered by the notifications consumer instead of the in-process drain. Done when: the Phase 1 E4-S4 tests in "
      "`tests/integration/test_notifications.py` pass unchanged (P4-S01-AC5).",
      6, acs=[5], deps=["T03", "T04"]),
    t("SEC", "Review outbox payloads and per-tenant relay context",
      "Verifies CTL-17 (tenant context fails closed) and CTL-42 (data minimisation): payloads carry ids, codes and times only; no relay "
      "transaction reads two tenants. Done when: findings closed (P4-S01-AC1, AC2).",
      2, acs=[1, 2], deps=["T03"]),
    qa("Automate the outbox acceptance tests",
       "`apps/backend/tests/integration/test_outbox.py` on Postgres with RLS and an SQS-compatible container at the adapter boundary "
       "(tool choice needs approval): commit writes the row and rollback leaves none (AC1); published in commit order per aggregate and "
       "relay lag p95 under 5 s in a load run (AC2); SQS unavailable for 10 minutes then restored publishes the backlog with nothing lost "
       "and the alert fired after 5 minutes (AC3); a crash injected after publish and before mark republishes with the same key and the "
       "consumer ignores it (AC4); Phase 1 E4-S4 tests pass (AC5). Done when: all pass.",
       8, deps=["T05", "T06"]),
)

story(
    "P4-S02",
    t("OPS", "Define the workload queues and their dead-letter queues in Terraform",
      "`infrastructure/terraform/modules/queues/`: the 16 queues of backend LLD 8.4 named `<env>-<name>`, each with a DLQ of the same "
      "type, SSE-KMS, 4-day source and 14-day DLQ retention, `maxReceiveCount` 5 (Proposed; exceptions `agent-turns` 2 and "
      "`outbound-webhooks` 12), FIFO for `agent-turns`, `events-ordered`, `connector-sync` and `erasure`; queue policies naming the task "
      "roles allowed to send and receive. Done when: P4-S02-AC1, AC2 (FIFO definition) and AC6 hold.",
      8, acs=[1, 2, 6], deps=["P1-S03-T03", "P1-S07-T01"]),
    t("OPS", "Alarm when a dead-letter queue holds a message for more than 5 minutes",
      "CloudWatch alarms per DLQ (oldest message age above 5 minutes) and per source queue (oldest-message budgets from backend LLD 8.4), "
      "notifying on-call with the queue name and message count. Done when: P4-S02-AC3 holds.",
      3, acs=[3], deps=["T01"]),
    t("BE", "Build producer and consumer helpers for versions, dead-lettering and large payloads",
      "In `apps/backend/src/clinic/shared/messaging/`: every message carries `schema_version`; a consumer receiving an unknown version "
      "sends it to its DLQ at once with reason `unsupported_version`; on the last allowed receive the handler sends the message to the "
      "DLQ itself with attributes `tenant_id`, `event_type` and `last_error_class`; payloads above 256 KB are stored in S3 under "
      "`<tenant_id>/` with SSE-KMS and the message carries only the object key; `events-ordered` uses group `tenant_id:appointment_id` followed by the handler's name. "
      "Done when: P4-S02-AC1, AC2, AC4 and AC5 pass.",
      8, acs=[1, 2, 4, 5], deps=["T01", "P2-S03-T03"]),
    t("OPS", "Create the large-payload bucket with tenant prefixes and SSE-KMS",
      "S3 bucket for message payloads with SSE-KMS, public access blocked, lifecycle expiry no sooner than 22 days "
      "(4 days in the source queue, 14 in its dead-letter queue and 4 more after a redrive, so no waiting message loses its payload), and a "
      "policy allowing only the producing and consuming task roles. Done when: P4-S02-AC5 holds.",
      2, acs=[5], deps=["T01"]),
    t("SEC", "Review queue policies and tenant-prefixed payload storage",
      "Verifies CTL-66 (least-privilege IAM) and CTL-18 (tenant-namespaced keys): only listed roles can send or receive, payload objects "
      "are prefixed by tenant. Done when: findings closed (P4-S02-AC5, AC6).",
      2, acs=[5, 6], deps=["T03", "T04"]),
    t("DOC", "Add the queue variables to `.env.example` and write the dead-letter runbook",
      "Add `SQS_QUEUE_URL_PREFIX`, `WORKER_QUEUES` and related variables from backend LLD 11.2 to `.env.example`; write "
      "`docs/operations/runbooks/queues-and-dlqs.md` (what each queue does, reading DLQ attributes, when to redrive). Done when: the "
      "`.env.example` check passes and the runbook is reviewed (P4-S02-AC1, AC3).",
      2, acs=[1, 3], deps=["T03"], agent=OPS_AGENT),
    qa("Automate the queue acceptance tests",
       "`apps/backend/tests/integration/test_queues.py` with an SQS-compatible container and `infrastructure/tests/test_queues.py` in dev: "
       "a message failing 5 times lands in the DLQ with tenant, type and last error (AC1); two events for one appointment are never "
       "processed out of order (AC2); a DLQ message older than 5 minutes notifies on-call (AC3); an unknown version goes to the DLQ with "
       "`unsupported_version` (AC4); a 300 KB payload is stored in S3 under the tenant prefix with SSE-KMS and the message holds a pointer "
       "(AC5); IAM simulation of an unlisted role sending or receiving is denied (AC6). Done when: all pass.",
       8, deps=["T02", "T05"]),
)

story(
    "P4-S03",
    t("BE", "Run the worker with long polling and graceful shutdown",
      "`apps/backend/src/clinic/entrypoints/worker.py --queues <list>`: SQS long polling per queue with bounded concurrency, the relay "
      "loop, a health port reporting the last successful poll; on SIGTERM it stops polling, extends visibility for messages it can finish "
      "or returns the rest within 30 s, and exits cleanly. While the database is unreachable it stops receiving and resumes when the database "
      "answers: five receives last about 75 s, so a longer outage would otherwise dead-letter every message in flight. Done when: "
      "P4-S03-AC3 passes.",
      6, acs=[3], deps=["P4-S02-T03"]),
    t("BE", "Run the scheduler as a single leader under a Postgres advisory lock",
      "`apps/backend/src/clinic/entrypoints/scheduler.py` (backend LLD 8.5): a dedicated direct connection calls `pg_try_advisory_lock` "
      "on a fixed key every 10 s; the leader ticks every 30 s and inserts `platform.job_runs` rows keyed (job_name, tenant_id, "
      "window_start) `ON CONFLICT DO NOTHING`, enqueuing only rows it inserted, so no job instance runs twice; heartbeat recorded each "
      "tick. Creates `platform.job_runs` in R0 (data LLD places it in `p004`, R1). Done when: P4-S03-AC1 and AC2 pass.",
      8, acs=[1, 2], deps=["P2-S01-T01", "T01"]),
    t("BE", "Move Phase 1 reminders and the outbox drain from the bot process to the scheduler",
      "Remove the JobQueue jobs from `apps/backend/src/clinic/bot/telegram_app.py:161-185` (reminders every 300 s, outbox drain every "
      "60 s) and register them as scheduler jobs run by workers. Done when: the bot runs no jobs and the Phase 1 E4-S1 and E4-S2 tests in "
      "`tests/integration/test_reminders.py` pass (P4-S03-AC4).",
      6, acs=[4], deps=["T02"]),
    t("OPS", "Configure the scheduler service for overlap during deploys and alarm on a missing heartbeat",
      "In the `ecs-service` module: scheduler desired count 1 with deployment minimum healthy 0 and maximum 200 so two tasks can overlap "
      "and the lock keeps one leader; CloudWatch alarm when no tick is recorded for 3 minutes. Done when: P4-S03-AC5 holds and a "
      "replacement task takes over within 60 s (P4-S03-AC2).",
      3, acs=[2, 5], deps=["T02"]),
    t("DOC", "Update the runbook for the worker and the scheduler leader",
      "Replace the bot-job sections of `docs/operations/runbook.md` with the worker and scheduler: how leadership works, what a missing "
      "heartbeat means and how to recover. Done when: reviewed by on-call (P4-S03-AC2, AC4, AC5).",
      1, acs=[2, 4, 5], deps=["T04"], agent=OPS_AGENT),
    qa("Automate the worker and scheduler acceptance tests",
       "`apps/backend/tests/integration/test_scheduler_leader.py` and `test_worker_shutdown.py`: two scheduler instances, exactly one "
       "leader and the other retrying every 10 s (AC1); killing the leader's session hands over within 60 s and a duplicate window is "
       "not run (AC2); SIGTERM during processing finishes or returns messages within 30 s and exits cleanly (AC3); bot process runs no "
       "jobs and E4-S1/E4-S2 tests pass (AC4); stopping ticks for 3 minutes fires the alert (AC5). Done when: all pass.",
       8, deps=["T03", "T04"]),
)

story(
    "P4-S04",
    t("INT", "Verify provider signatures on the raw body and record failures as security events",
      "`apps/backend/src/clinic/shared/webhooks/verify.py` with a provider registry: Meta `X-Hub-Signature-256` (HMAC-SHA256 with the App "
      "Secret) and Razorpay `X-Razorpay-Signature` (HMAC-SHA256 with the webhook secret) to start, constant-time compare, old and new "
      "secret accepted during rotation, body size cap; a missing or invalid signature returns 401, stores no payload and logs "
      "`security.webhook_signature_invalid` with provider and source IP; an alert rule fires above 20 failures in 5 minutes from one "
      "source. Other providers' verifiers come with their stories (Telegram, ABDM, SMS and HIS details are Not verified in the backlog). "
      "Done when: P4-S04-AC4 passes.",
      6, acs=[4]),
    t("BE", "Run the gateway that stores each provider event once and answers within 2 seconds",
      "`apps/backend/src/clinic/entrypoints/gateway.py` on the hooks host (backend LLD 7.6): verify, resolve the tenant (P2-S03), insert "
      "one `webhook_inbox` row per provider event (provider, event ID, tenant, received time, body sealed with the tenant's data key) with "
      "`ON CONFLICT (provider, provider_event_id) DO NOTHING` as `clinic_gateway`, try-send a pointer to the inbox queue with a 0.5 s "
      "timeout, and answer 200; a duplicate is acknowledged and not enqueued; if the database is unavailable answer 503 with nothing "
      "half-written. Done when: P4-S04-AC1, AC2 and AC5 pass with p99 acknowledgement under 2 s (NFR-PERF-5).",
      8, acs=[1, 2, 5], deps=["T01", "T03", "P2-S03-T02", "P4-S02-T03"]),
    t("BE", "Build per-tenant envelope encryption for stored payloads",
      "`apps/backend/src/clinic/shared/crypto.py` (backend LLD 6.7, ADR-212): data keys from KMS `GenerateDataKey` wrapped by the "
      "tenant's KMS key and stored in `platform.tenant_data_keys`, plaintext keys cached at most 5 minutes and 10,000 uses (Proposed), "
      "AES-256-GCM with associated data `tenant_id|table|column|row_id`; tenant KMS key created at tenant creation. The `cryptography` "
      "package is a new dependency to approve. Done when: a body sealed for tenant A fails to decrypt as tenant B (P4-S04-AC1).",
      8, acs=[1], deps=["P2-S01-T02"]),
    t("BE", "Process inbox events asynchronously, sweep stuck rows and keep failures replayable",
      "Inbox processing state machine on `webhook_inbox` (`received`, `processed`, `failed` with error class) driven by the inbox queue "
      "consumers; job `inbox.sweep` re-enqueues rows still `received` after 60 s; when retries are exhausted the row is `failed`, stays "
      "replayable (P4-S06) and is counted per tenant through `GET /api/v1/integration/inbox-failures` (not yet in backend LLD 7.3), which "
      "the integration health page (E04-S10, R2) will show. Done when: P4-S04-AC6 passes.",
      6, acs=[6], deps=["T02", "P4-S03-T01"]),
    t("BE", "Keep deduplication records at least 8 days",
      "Job `webhook_inbox.purge` (daily) removes processed rows only when older than 8 days (Proposed; longer than Meta's 7-day retry "
      "window). Done when: P4-S04-AC3 passes.",
      2, acs=[3], deps=["T04"]),
    t("SEC", "Review webhook verification, storage and acknowledgement",
      "Verifies CTL-28 (inbound webhook signature verification) and CTL-29 (replay window and idempotent webhook inbox); checks raw-body "
      "handling, size caps and that failure paths store nothing. Done when: findings closed (P4-S04-AC1, AC2, AC4).",
      3, acs=[1, 2, 4], deps=["T02"]),
    t("DOC", "Document the webhook endpoints, verification and retry behaviour",
      "`docs/api/webhooks.md`: endpoints on the hooks host, signature schemes, acknowledgement and retry semantics, dedupe window. Done "
      "when: matches the gateway OpenAPI document (P4-S04-AC1, AC3).",
      2, acs=[1, 3], deps=["T05"], agent=BE_AGENT),
    qa("Automate the webhook inbox acceptance tests",
       "`apps/backend/tests/integration/test_webhook_inbox.py` with RLS on: a valid Meta webhook writes an encrypted inbox row and returns "
       "200, p99 under 2 s in a short load run (AC1); a repeated event ID returns 200 and is not enqueued (AC2); dedupe rows survive 8 "
       "days and are then removed (AC3); a bad signature returns 401, stores nothing, logs the event and 21 failures in 5 minutes alert "
       "(AC4); with the database stopped the gateway returns 503 and leaves no partial row (AC5); an always-failing handler marks the row "
       "`failed`, it is replayable and counted for the tenant (AC6). Done when: all pass.",
       8, deps=["T05", "T06", "T07"]),
)
