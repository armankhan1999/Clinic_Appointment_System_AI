# Queues and dead-letter queues runbook

What each queue carries, how to read a message that ended in a dead-letter queue (DLQ), and when to put it back (P4-S02-AC1,
AC3). Design: backend LLD 8.4 and 8.7. The queue names and limits are fixed in
`apps/backend/src/clinic/shared/messaging/queue_table.py`.

Status: draft. P4-S02-T06 is done when this runbook has been reviewed. Values marked Proposed are not agreed yet.

**Rules**

- Never copy a message body into a ticket or a chat. Write down the queue, the message id, the attributes and the count.
- Never build a message by hand. Put a dead letter back, or replay its source row.
- Find and fix the cause first. A redriven message that fails again only comes back to the DLQ.

## What works today

Nothing here needs an operator yet, and there is no shared queue to look at:

| Part | Today | Comes with |
|---|---|---|
| Queues in AWS, their alarms and permissions | Not built | P4-S02-T01, T02 (decision D-70) |
| Queue adapter | `LocalQueue` only: messages live in the memory of one process, so no other process sees them and a restart loses them | The SQS adapter (decision D-70) |
| Outbox relay, which fills most queues | Runs in every worker that has `LOCAL_OBJECT_DIR`. It sends one message to each handler of the event; an event without a handler is marked published |  |
| Consumers | The worker runs the handlers in `SUBSCRIPTIONS` (`entrypoints/worker.py`) | Each feature's handler |
| Redrive and replay from the operations console | Not built | P4-S06-T01 |

The rest of this page describes the code that exists and the procedure for when those parts arrive.

## The outbox relay's log lines

The relay copies committed `outbox_events` rows to their queues. A row stays unpublished until every queue took it, so an
outage delays events and loses none. Nothing has to be replayed afterwards.

| Log line | Meaning | What to do |
|---|---|---|
| `outbox_lag` warning, then critical | Some tenant's oldest due event has waited over 60 s, then over 5 minutes. `outbox_lag_over` ends it | Look for the next lines. With none of them, the workers are stopped or too few |
| `outbox_queue_failing` | A queue did not take an event. `outbox_queue_recovered` ends it | Check the queue, its permissions and key |
| `outbox_relay_failing` | The database does not answer. `outbox_relay_recovered` ends it | Follow the database outage |
| `outbox_relay_tenant_failed` | One tenant's events could not be read or marked; repeated every 30 s while it lasts. Other tenants go on | Read `error` and `where` |
| `outbox_event_unsendable` | This release does not know the event, or it is too large; repeated every 5 minutes. The later events of the same appointment wait behind it | Deploy the release that knows it. Never delete the row |

The worker's `/readyz` shows the same: `outbox_relay.state`, `last_successful_pass` and `lag_over_seconds` (0, 60 or 300).

## What each queue does

In AWS a queue is named `<env>-<name>`, with `.fifo` at the end for a FIFO queue, and its DLQ has the same type. A queue keeps
a message 4 days and a DLQ 14 days. "Hidden for" is how long a received message stays hidden from other workers (the
visibility timeout). "Receives" is how often a message is tried before it goes to the DLQ.

| Queue | Work | Type and order | Hidden for | Receives |
|---|---|---|---|---|
| `inbox-messaging` | Incoming WhatsApp, Telegram, SMS and email webhooks | Standard | 60 s | 5 |
| `inbox-payments` | Incoming payment gateway webhooks | Standard | 60 s | 5 |
| `inbox-integration` | ABDM callbacks, hospital system and LiveKit events | Standard | 30 s | 5 |
| `agent-turns` | One assistant reply per patient message | FIFO, per conversation | 60 s | 2 |
| `events` | Domain events for every handler registered for the type | Standard | 60 s | 5 |
| `events-ordered` | Appointment, payment and refund events whose order matters | FIFO, per appointment or payment intent | 60 s | 5 |
| `notifications` | Messages to patients and staff | Standard | 60 s | 5 |
| `render` | Prescriptions, estimates and receipts as PDF | Standard | 300 s | 5 |
| `embeddings` | Knowledge base indexing | Standard | 900 s | 5 |
| `ai-batch` | AI work nobody waits for, such as call summaries | Standard | 300 s | 5 |
| `connector-sync` | Reads from and writes to the hospital's own system | FIFO, per resource | 120 s | 5 |
| `outbound-webhooks` | Signed deliveries to tenants' webhook addresses | Standard | 30 s | 12 |
| `metering` | Usage records for billing | Standard | 60 s | 5 |
| `exports` | CSV and audit exports, imports | Standard | 900 s | 5 |
| `erasure` | Erasure steps of one data rights request | FIFO, per request | 300 s | 5 |
| `jobs` | One scheduled job for one tenant | Standard | 900 s | 5 |

A failed message waits between tries: a random time up to 5 s, then up to 10 s, 20 s and so on, at most 15 minutes
(`outbound-webhooks`: 12 hours).

## Read a dead letter

Read the attributes, not the body. They hold ids and codes only.

| Attribute | Meaning |
|---|---|
| `tenant_id` | The tenant it belongs to. Missing or malformed only with `missing_tenant` |
| `event_type`, `schema_version` | What happened, for example `appointment.booked`, `1` |
| `dead_letter_reason` | Why it is here (next table) |
| `last_error_class` | The kind of the last error, for example `TimeoutError`. Never its text |

The log has the rest: search for the `message_id`. `queue_message_failed` is written at every failed try with the error's
kind and code location, `queue_message_dead_lettered` at the end, and `queue_message_missing_tenant` (critical) when the
tenant is wrong. Their `event_id` leads to the outbox row.

| `dead_letter_reason` | What happened | What to do |
|---|---|---|
| `missing_tenant` | The tenant is absent, malformed, or not the same in the attribute and the body. No handler ran and no data was read | Treat it as a security event ([`incident-response.md`](../incident-response.md)): find the sender. **Never redrive it** |
| `unsupported_version` | This release does not know the event type or version. Usual during a rollout or after a rollback | Deploy the release that knows it, then redrive |
| `payload_missing` | The event was too large for a message and its stored copy is not in the object store | Find out why the copy is gone. A redrive fails the same way unless the copy is back: replay the source row |
| `max_receives` with `last_error_class` | The handler that the attribute `handler` names failed every time; the event's other handlers are not affected. `UnknownHandlerError`: this release has no such handler, as after a rollback. `MalformedEnvelopeError`: the body is not an envelope, so find the sender instead | Fix the cause, then redrive |
| `max_receives` without `last_error_class` | No handler reported the last try: the worker crashed, or a deploy stopped it and the message had no receive left | Look for `shutdown_incomplete` and `queue_message_returned` in the log at that time. If a deploy was the cause, redrive |

## Decide: redrive, replay or leave

| Situation | Do |
|---|---|
| The cause is fixed and the message is still useful | Redrive |
| The message is older than the DLQ keeps it (14 days), or its stored copy is gone | Replay the source row (P4-S06-T07 has the steps) |
| It is too late to act: a reminder for a past appointment, a reply to an old chat | Leave it. Tell the branch if a person must act |
| `missing_tenant` | Leave it for the investigation |

Before a redrive, check three things:

1. **The cause is gone.** Redrive one message first and see it handled (`queue_message_handled`).
2. **A repeat is harmless.** An event whose work was committed is skipped (`queue_message_duplicate`). But a failed try may
   already have sent something to a provider. Before you redrive `notifications`, `outbound-webhooks` or `connector-sync`,
   check the business row.
3. **Order, on a FIFO queue.** When a message is dead-lettered, the later ones of its group go on without it. After a redrive
   it runs last, so its handler must read the current state. If it does not, replay instead.

## Redrive (once the queues are in AWS)

Not usable today. The operations console moves the messages through `POST /api/ops/v1/queues/{queue_name}/redrive`, which asks
the operator to sign in again (LLD 7.5, 8.7). It moves at most 500 messages per second. Back on the queue, a message starts a
new retention period.

1. Write down the queue, the reasons, the count and the ticket.
2. Redrive. Start with one message where the console allows it.
3. Watch the DLQ count and `queue_message_dead_lettered`. If messages come back, stop and look at `last_error_class` again.
4. Close the ticket with the number redriven, the number left and why.

## The worker does not consume

Ask its health port: `Invoke-RestMethod http://127.0.0.1:8082/readyz -SkipHttpErrorCheck`. The states are explained in
[the operations runbook](../runbook.md#phase-2-process-commands-backend-lld-68).

| You see | It means | Do |
|---|---|---|
| `paused` on every queue | The database does not answer. Receiving stops on purpose, so that the outage dead-letters nothing | Repair the database; receiving resumes by itself within about 5 s |
| `failing` | The queue service does not answer, or refuses the worker | Check the service and its permissions; `queue_poll_failing` names the kind of error |
| `polling` with an old `last_successful_poll` | Every poll loop of that queue is busy with a message | Find the slow handler; raise `WORKER_CONCURRENCY` only if the database can take the connections |
| No answer, exit code 78 | `worker_refused` or `process_config_invalid` in the log says which setting is wrong | Correct the setting |

Do not restart the worker for `paused` or `failing`: it recovers by itself.
