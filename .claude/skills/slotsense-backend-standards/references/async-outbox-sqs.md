# Outbox, SQS consumers and the scheduler (ADR-208, ADR-209, LLD section 8)

LLD 8.1-8.7 is authoritative: event catalogue (anchors `evt-<aggregate>_<verb>`), the relay, the queue
table (anchors `q-<queue>`), scheduled jobs, live updates and the failure policy.

## The outbox

Phase 1 precedent (`docs/architecture/hld-lld.md` B7.2, `services/notifications.py`): writers insert
`notifications` rows in the same transaction as the change; a job leases up to 20 due rows with
`FOR UPDATE SKIP LOCKED`, pushes `next_attempt_at` forward, sends with no transaction open, then records
the outcome; delivery is at least once.

Phase 2 generalises this (LLD 6.6, 8.1, 8.3):

1. The use case writes the change, the audit row (`uow.audit`) and one `outbox_events` row per domain
   event (`uow.outbox.add(event, fifo_group=..., not_before=...)`) in one transaction. Nothing reaches SQS
   unless a row recording it committed first.
2. The relay loop in `worker` (`shared/messaging/relay.py`, `entrypoints/relaying.py`) takes one tenant's
   advisory lock, reads its due rows in id order, sends one message to each handler subscribed to the event
   type (relay-side fan-out, no SNS: Proposed BE-05), and marks the rows published in that transaction. A crash
   between send and mark re-publishes: delivery is at least once. A row that cannot be sent holds back the
   later rows of its aggregate and group only. Never move `next_attempt_at` on a failure: the lag alert
   reads it.
3. After commit, the relay also publishes ids-only notices to Valkey `t:<tenant>:<topic>` for the SSE
   streams that staff screens listen to (LLD 8.6, frontend 12.12).

## Event names and envelope (LLD 8.1-8.2)

Names are `<aggregate>.<past-tense verb>` (`appointment.booked`, `payment.captured`, `session.revoked`);
the LLD anchor replaces the dot with an underscore (`evt-appointment_booked`). The SSE event names staff
screens receive (`appointment.changed`, `queue.token_changed`, `session.ended`, ...) are a separate,
smaller set mapped from domain events in LLD 8.6; do not publish SSE names as domain events.

```json
{
  "event_id": "0193f6c2-7b1e-7c4a-9d0e-2f5a1c3b8e47",
  "type": "appointment.booked",
  "version": 1,
  "tenant_id": "0193f0aa-1c2d-7e3f-8a9b-0c1d2e3f4a5b",
  "occurred_at": "2027-01-14T04:31:07.120Z",
  "aggregate": {"type": "appointment", "id": "0193f6c2-7b1d-7aa0-8c11-5e2f3a4b6c7d"},
  "request_id": "01JF0Q8W7C5X2N9T4V6B3K1M0H",
  "traceparent": "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01",
  "payload": {"appointment_id": "...", "branch_id": "...", "doctor_id": "...", "start": "2027-01-15T05:00:00Z"}
}
```

- Payloads carry ids, codes and times only, never names, phones or clinical text; the handler re-reads
  what it needs inside its own tenant unit of work.
- A new payload shape is a new `version`; consumers accept the current and previous version during a
  rollout. Every event type is registered in the catalogue; a test fails on an unregistered type (LLD 6.2).
- Design for **256 KB** messages: the SQS Developer Guide says 1 MiB but the General Reference still says
  256 KB, so larger payloads go to S3 under the tenant prefix with a pointer.
  Sources: https://docs.aws.amazon.com/AWSSimpleQueueService/latest/SQSDeveloperGuide/quotas-messages.html,
  https://docs.aws.amazon.com/general/latest/gr/sqs-service.html (`phase 2/source/research/cloud-aws-vertex.md` Q3)

## SQS facts to design with (research notes, verified 12 December 2026)

Source: `phase 2/source/research/cloud-aws-vertex.md` Q3 and the SQS pages cited there.

- Retention default 4 days, maximum 14 days. Visibility timeout default 30 s, maximum 12 hours. Delay up
  to 15 minutes. Long-poll wait up to 20 seconds.
- FIFO high-throughput mode: Mumbai 9,000 TPS non-batched (90,000 messages/s batched); Hyderabad 2,400
  TPS (24,000 batched). Size the DR plan for Hyderabad's lower limits.
- A DLQ must be in the same account and Region as its source queue; on redrive, standard queues keep the
  original enqueue timestamp, FIFO queues reset it.
- Redrive with `StartMessageMoveTask`; at most 500 messages/s; a task runs at most 36 hours.

## Queues (LLD 8.4; values Proposed, tuned from load tests)

Sixteen queues in `ap-south-1`, named `<env>-<name>` (`.fifo` at the end for FIFO), each with a DLQ of the
same type; in code they are `QUEUES` in `shared/messaging/queue_table.py`: `inbox-messaging`,
`inbox-payments`, `inbox-integration`, `agent-turns` (FIFO, group `tenant_id:conversation_id`), `events`,
`events-ordered` (FIFO, group `tenant_id:appointment_id` or `tenant_id:payment_intent_id`: the
`appointment.*`, `payment.*` and `refund.processed` events whose order matters), `notifications`, `render`,
`embeddings`, `ai-batch`, `connector-sync` (FIFO, group `connector_id:resource_type:resource_id`),
`outbound-webhooks`, `metering`, `exports`, `erasure` (FIFO, group `tenant_id:rights_request_id`), `jobs`.
Source queues keep messages 4 days, DLQs 14 days. Each queue
has its own visibility timeout and `maxReceiveCount` in the LLD table; use those, not a global default.
Worker groups (`edge`, `agent`, `heavy`, `default`) are separate ECS services with different `--queues`
lists, so a WhatsApp flood never delays payment confirmations.

**To handle an event**, write `async def handler(envelope, uow)` and add a
`Subscription(name="<context>.<what it does>", queue=..., events=(SCHEMA, ...), handler=handler)`
(`shared/messaging/subscriptions.py`) to `SUBSCRIPTIONS` in `entrypoints/worker.py`. Several handlers may share
a queue: each gets its own message, unit of work, retries and dead letter, and on a FIFO queue its own group
(`<group>:<handler>`). The queue must be one of the event's `queues`. Never rename a handler. Operators use
`docs/operations/runbooks/queues-and-dlqs.md`.

## Consumer rules (LLD 8.1, 8.7)

1. Long-poll; process; **delete the message only after the unit of work commits**.
2. Idempotency: insert `(consumer, event_id)` into `consumed_events` in the handler's own unit of work and
   skip the work on conflict (Proposed). Duplicates (redelivery, relay republish) are acknowledged and
   deleted without side effects.
3. Tenant: open the unit of work from `envelope.tenant_id`; a tenant that is not active sends the message
   to the DLQ with reason `tenant_inactive`; an entity not found under that tenant is a permanent failure
   (logged with ids only).
4. Failure classes: **retryable** (provider 5xx or 429, timeout, open breaker, serialization failure,
   lock timeout): leave the message and set visibility to full jitter over
   `min(cap, base * 2^(receive_count - 1))`, base 5 s, cap 15 min (outbound webhooks: cap 12 h).
   **Permanent** (provider validation error, missing row, suspended tenant): record the outcome on the
   business row, log the class, delete. **Poison**: fails until `maxReceiveCount`, then the DLQ; on the
   last receive the handler runs its compensation (fallback reply, handoff, failed-delivery mark).
5. Long handlers extend visibility with `ChangeMessageVisibility`. FIFO head-of-line blocking is bounded:
   an agent turn blocks only its own conversation.
6. Alarms on the age of the oldest message per queue (inbox 30 s, `agent-turns` 10 s, `notifications`
   120 s, others 15 min), on any DLQ message and on consumer error rate (LLD 8.4).
7. Redrive through the ops API at no more than 500 messages/s; a message older than DLQ retention is
   replayed by resetting its source row (outbox, inbox, job run), never by hand-made SQS messages.
8. Every consumer span carries `tenant_id`, `event_id`, `event_type`, `queue` and `receive_count` and
   continues the producer's trace from `traceparent`.
9. Not decided: the SQS client library (no AWS SDK in `apps/backend/pyproject.toml` today). Raise it as a
   dependency decision before adding one.

## Webhook gateway (ADR-209, LLD 7.6)

The `gateway` process reads the raw body with a size cap, verifies the signature on those exact bytes,
resolves the tenant from a routing key, inserts one `webhook_inbox` row per provider event with
`ON CONFLICT DO NOTHING` on `(provider, provider_event_id)`, tries to enqueue a pointer (0.5 s budget) and
answers. The `inbox.sweep` job re-enqueues rows still `received` after 60 s, so the acknowledgement never
waits on SQS. It never calls a provider inline. Provider specifics are in `slotsense-integrations`.

## Scheduler (LLD 8.5, Proposed BE-06)

- Two scheduler tasks; each holds one dedicated direct or session-mode connection and calls
  `pg_try_advisory_lock` on a fixed key every 10 seconds; the holder leads. A session advisory lock does
  not survive transaction pooling (https://supabase.com/docs/guides/database/connecting-to-postgres).
- The leader ticks every 30 seconds, lists active tenants with `platform.list_active_tenants()` and, for
  each due `(job, tenant, window)`, inserts a `platform.job_runs` row with a unique key and
  `ON CONFLICT DO NOTHING`; only an inserted row becomes a message on `jobs`, so a leader change cannot run
  a window twice. Workers run each job in one transaction per tenant.
- Time-zone aware: schedules are written in the tenant's or branch's local time and evaluated in UTC with
  that IANA zone (`zoneinfo`; Phase 1 validates `CLINIC_TIMEZONE`, `config.py:68-75`). Reminder due times
  are computed when the appointment is booked and stored in UTC. Phase 1 claims reminders by a unique key
  so each is sent at most once (`hld-lld.md` A5 item 5); keep that.
