# Operations runbook

How to run, check and recover the clinic system on the demo PC. Commands are PowerShell, run from the
repository root unless stated otherwise. Architecture: [`../architecture/README.md`](../architecture/README.md).

## Start and stop

```powershell
pwsh scripts/start.ps1 -WebPort 3100   # API + Telegram bot (with scheduler) + dashboard; waits until all answer
pwsh scripts/start.ps1 -NoBot          # API + dashboard only (no Telegram polling, no reminders)
pwsh scripts/start.ps1 -Rebuild        # force a fresh dashboard build
pwsh scripts/start.ps1 -Dev            # live development: dashboard via `next dev` (instant updates)
pwsh scripts/restart.ps1 -Part api     # restart only the API (or -Part bot) after backend changes
pwsh scripts/stop.ps1                  # stops every process start.ps1 started (whole process trees)
```

| Part | Address | Ready when |
|---|---|---|
| Dashboard | `http://localhost:<WebPort>` (3000 by default; this PC uses 3100) | `/login` answers 200 |
| Staff API | `http://127.0.0.1:<API_PORT>` (`.env`; this PC uses 8010) | `/readyz` answers 200 (database reachable) |
| Telegram bot | long polling | `logs\bot.out.log` contains `"scheduler_heartbeat"` (first reminder run, 15 s after start) |

`start.ps1` gives up after 120 s, stops whatever it started and names the part that failed. Logs:
`logs\<part>.out.log` (JSON lines) and `logs\<part>.err.log`; process ids in `logs\stack.pids`.

### Phase 2 process commands (backend LLD 6.8)

One codebase, one command per process, run from `apps\backend`. Each validates its own settings first and
exits 78 with `process_config_invalid` (variable names only, never values) when one is missing or malformed.
Every process answers `/healthz` (alive) and `/readyz` (200 `ready`; 503 `unavailable` when the database does not
answer within 5 s; 503 `draining` while the worker or scheduler shuts down). A container health check must ask
`/healthz`: `/readyz` also turns 503 during a database or queue outage, which a restart does not repair. On SIGTERM
a process accepts no new work, lets the requests or work in flight finish for up to 30 s, logs `process_stopped` and
exits 0 (P1-S03-T02). A worker or scheduler whose work is still running after 30 s logs `shutdown_incomplete` and
exits 1.

| Command | Today |
|---|---|
| `uv run python -m clinic.entrypoints.api` | The staff API; the same server as `python -m clinic.api` and `clinic-api` |
| `uv run python -m clinic.entrypoints.gateway` | Webhook gateway on `GATEWAY_PORT` (default 8000, so set another port next to the API); needs `META_APP_SECRETS` and `DB_GATEWAY_PASSWORD` (role `clinic_gateway`, which `/readyz` uses). Serves `/healthz` and `/readyz` only until the provider routes arrive (P4-S04-T02) |
| `uv run python -m clinic.entrypoints.worker [--queues <list>]` | With `LOCAL_OBJECT_DIR`: runs the outbox relay and consumes the queues of `--queues` or `WORKER_QUEUES`, by default every queue that has a handler, until SIGTERM. While queues live in its memory (decision D-70) it must consume every queue that has a handler, and only one worker may run. Without `LOCAL_OBJECT_DIR` and without a list: logs `process_has_no_work` (warning) and serves only its health port, `127.0.0.1:WORKER_HEALTH_PORT` (default 8082) |
| `uv run python -m clinic.entrypoints.scheduler` | Logs `process_has_no_work` (warning) and serves only its health port, `127.0.0.1:SCHEDULER_HEALTH_PORT` (default 8083), until SIGTERM: no leader lock or job schedule is built yet (Phase 1 reminders still run in the bot) |
| `uv run python -m clinic.entrypoints.migrate [--schema-set dev\|test]` | Upgrades the platform history, then the tenant history, to head (human-run; see [Database](#database)) |
| `uv run python -m clinic.entrypoints.erasure_replay` | One-off, after a database restore and before traffic: re-applies every erasure in the replay log; needs the worker's settings with `LOCAL_OBJECT_DIR` and `DB_MAINTENANCE_PASSWORD` (see [Erasures and restores](#erasures-and-restores)). Serves no health port |

While the worker runs (backend LLD 8.4):

- Its `/readyz` also reports each queue, whatever the status: `{"status": "ready", "queues": {"<name>":
  {"state": "polling", "last_successful_poll": "<UTC time>"}}}`. A poll that finds nothing also counts. States:
  `starting` (no poll yet), `polling`, `failing` (the queue cannot be polled; retried with backoff), `paused`
  (the database does not answer). It is `ready` only while the database answers and no queue is failing. An old
  time with the state `polling` means that every poll loop of that queue is busy with a message.
- When a message fails because the database does not answer, it stops receiving, so that a long outage does not
  use up the messages' receives and dead-letter them. It asks the database again every 5 s and goes on by itself.
- On SIGTERM it stops polling at once, idle polls included. A running handler gets 25 s and its message stays
  hidden from other workers; one that is still running then is rolled back and its message is available again
  at once. It exits 0 in both cases.

## First sign-in to the dashboard

Create your own admin account once (the password is typed twice and never shown):

```powershell
Set-Location apps/backend
uv run python scripts/create_admin.py --target dev --username owner --display-name "Clinic Owner"
```

On the dev PC an `owner` admin already exists; its password is in the git-ignored `logs/dashboard-login.txt` (change it, then delete the file). Further staff accounts are created in the dashboard (Admin → Staff accounts). The E2E test accounts
`e2e_admin` / `e2e_desk` exist in the dev schema; their passwords are only in the git-ignored
`apps/web/.env.local`.

## Secrets

To replace a password, key or token, on a schedule or after a leak, follow
[`runbooks/secrets-rotation.md`](runbooks/secrets-rotation.md). Stop the stack before changing a database password.

## Queues

What each queue carries, how to read a dead letter and when to put it back:
[`runbooks/queues-and-dlqs.md`](runbooks/queues-and-dlqs.md).

## Health checks

```powershell
Invoke-RestMethod http://127.0.0.1:8010/healthz   # {"status":"ok"}: the process is up
Invoke-RestMethod http://127.0.0.1:8010/readyz    # {"status":"ready"}: the database answers
```

## Log events worth watching

| Event | Level | Meaning | Action |
|---|---|---|---|
| `db_tls_unverified` | warning | Database TLS is encrypted but the server certificate is not verified | Install the Supabase CA and set `DB_SSL_ROOT_CERT` (blocker BLK-05) |
| `llm_retry` | warning | A Gemini call failed and is being sent once more (D-54, D-79). `reason` is `timeout`, `server_error`, `connection` or `rate_limited` | None for occasional lines; frequent → faster or paid model tier |
| `llm_unavailable` | warning | One Gemini call failed for good; the patient got the fallback reply with the clinic's phone number. `reason` adds `quota_exhausted` (daily quota), `rejected` (other 4xx) and `unexpected` (for example a failed credential exchange) | Check the provider, or the key for `rejected` |
| `agent_turn` with `outcome=llm_error` | info | One patient turn that ended without the model, with its `tenant_id`, `task` and `model`: count these per tenant | Rising for one tenant → its traffic; for all → the provider |
| `agent_budget_exhausted` | warning | A whole reply exceeded `AGENT_TURN_BUDGET_SECONDS` | As above, or database latency (R-LAT-01) |
| `grounding_failed` | warning | The model named a time or fee no tool returned; the reply was replaced | Review the prompt version if frequent |
| `emergency_redirected` | warning | An emergency phrase was answered with the emergency number (no model call) | Staff see the alert on the Today screen |
| `emergency_alert_escalated` | warning | Nobody acknowledged an emergency alert within `emergency.escalation_minutes` (default 2); the console marks it "Escalated" and audit `emergency_alert.escalated` is written. The SMS to the branch's escalation contacts is not connected yet | Phone the branch at once; check that its desk is signed in and sees the Today screen |
| `attention_stream_failed` | warning | The attention panel's live stream stopped on a database error; the page falls back to its 30 s refresh and the browser reconnects | None for occasional lines; frequent → database latency |
| `reminder_delivery_failed`, `notification_retry` | warning | Telegram delivery failed; retried | After 3 attempts the appointment is flagged "Needs a call" |
| `reminder_job_failed`, `outbox_job_failed` | error | One scheduler run failed; the next run continues | Read the error fields; check the database |
| `conversation_failed`, `telegram_handler_error` | error | Unexpected error while handling a message; the patient got a short apology | Investigate with the `request_id` |
| `readiness_failed` | warning | `/readyz` could not reach the database | Network or Supabase status |
| `shutdown_incomplete` | error | A worker or scheduler still had work running 30 s after SIGTERM; that work was cancelled and the process exited 1 (an unacknowledged message is delivered again) | Find the slow unit by `process`; check the database |
| `worker_refused` | error | The worker exited 78: a queue it was told to consume has no handler in this release, it leaves out a queue that has one, `LOCAL_OBJECT_DIR` is not set, or `WORKER_CONCURRENCY` is lower than the number of queues | Correct the setting that `reason` names |
| `worker_receiving_paused`, `worker_receiving_resumed` | error, info | The database stopped answering and the worker receives nothing until it does; logged once per outage | Network or Supabase status; no action on the queues |
| `queue_poll_failing`, `queue_poll_recovered` | error, info | A queue could not be polled, or a handled message not deleted; retried with up to 30 s between tries, logged once per outage | Check the queue service; `error` names the kind of failure |
| `queue_message_returned` | info | At shutdown a message went back to its queue unhandled; another worker takes it | None for occasional lines; many at each deploy → a handler is slower than 25 s |
| `queue_message_not_returned`, `queue_message_not_hidden` | error, warning | The queue did not answer at shutdown: the message comes back when its visibility timeout ends, or may be delivered twice | Check the queue service |
| `health_port_unavailable` | error | The worker or scheduler could not bind its health port and exited 1 | Another process holds the port: set `WORKER_HEALTH_PORT` or `SCHEDULER_HEALTH_PORT` |

Logs never contain chat text, names, phone numbers or secrets (redaction in `observability.py`).

## Slow assistant replies

The reply-latency alarm (E10-S03-AC4: p95 above 4 s for 10 minutes) is not wired yet; it needs the cloud
monitoring of P6-S01 and P6-S04. Until then, read the same signal from the logs.

1. `agent_turn_completed` carries `latency_ms`, `outcome` and `model` per patient turn, and `agent_runs.latency_ms`
   holds it per tenant. A few slow turns are normal; most turns of one tenant above 4 s is the alarm condition.
2. Tell the model from the rest: if `llm_retry`, `llm_unavailable` or `agent_budget_exhausted` lines rise with
   it, the model is slow; if `queue_message_returned`, `worker_receiving_paused` or `readiness_failed` rise, it is
   the queue or the database (check `/readyz` and the Supabase status).
3. If the model stays slow for one tenant, switch that tenant to menu mode: an admin turns the assistant off in
   Settings, AI assistant (`/settings/ai`). Within 60 s every model call of that tenant is refused and patients
   get the fixed menu with the staff button (guard `gate.ai_off`). Turn it back on once
   `agent_turn_completed` latencies are normal again.

## Harmful AI output reported by a hospital

E10-S10-AC4. Contain first, then investigate. Nothing here needs a deploy.

1. **Switch the tenant's AI off.** An admin of that hospital (or the hospital's own admin on the phone with
   us) opens Settings, AI assistant (`/settings/ai`) and switches it off with a reason; it asks for the second
   factor again. The call is `POST /api/v1/assistant/kill-switch`, audited as `ai.kill_switch_changed`. Other
   tenants are not affected.
2. **Confirm menu mode.** Within 60 s every model call of that tenant is refused: turns end on the menu with
   guard `gate.ai_off` and patients get the fixed menu with the staff button. Emergency
   phrases, Flows and "Talk to staff" keep working. Staff reply drafts return `AI_DISABLED`.
3. **Find the turn.** From the conversation the hospital names, read its `agent_runs` rows (tenant context
   set): `started_at`, `graph_name`, `model`, `guard_outcome`, `input_message_id`. The prompt version is the
   one the release runs (`CHAT_PROMPT` and `KNOWLEDGE_PROMPT` in `assistant/wiring.py`, each in
   `assistant/prompts/changes.toml` with its evaluation run). Not recorded yet: `agent_runs.prompt_version_id`
   and `langfuse_trace_id` stay empty until tracing is hosted (E10-S10-T02, deferred), so use the
   `request_id` of the turn's log lines.
4. **Roll back.** There is no per-tenant prompt pin: a tenant runs the release's prompt. Keep the tenant on
   menu mode, add the bad reply as an evaluation case (`eval_cases`), and ship the fix as a new prompt version
   through the evaluation gate. If the previous release did not show the fault, redeploy it for everyone.
5. **Record the incident** in [`incident-response.md`](incident-response.md): tenant, conversation id (never
   the text), times of report, switch-off and switch-on, the prompt version and the new eval case. Switch the
   AI back on only after the new version passes.

## Conversation checkpoints: prune and erasure

E10-S08-AC3, AC4. The assistant keeps each conversation's LangGraph checkpoints, redacted text only, in the
tenant schema for 30 days of handoff context (HLD RET-AI).

| Step | When | How | Re-run |
|---|---|---|---|
| `checkpoints.prune` | daily 02:40, per tenant, queue `compliance`, maintenance role | `assistant/app/retention.py` `prune_checkpoints`: threads idle 30 days, batches of 500, at most 20 batches (10,000 threads) a run; a busy thread is skipped, not waited on | Safe: a second run finds nothing more to delete; the rest of a big backlog goes the next night |
| Erasure of one conversation | inside the erasure request (E02-S07) | `delete_checkpoint_thread(session, thread_id)`, maintenance role, the tenant in context only | Safe: deleting a deleted thread changes nothing |

- Metric: `assistant_checkpoint_threads_pruned_total`; the run's count and any failure are in
  `platform.job_runs`, and a failed run is retried by the queue.
- The app role cannot call either function (permission denied, SQLSTATE 42501); only the maintenance role
  has EXECUTE (`tests/integration/test_tenant_policies.py`).
- The erasure job's `checkpoints` step calls the same function for each thread of the subject's
  conversations (see "Erasures and restores" below).

## Retention runs and legal holds

E02-S05. Revision 0055's functions do the work; `compliance/app/retention.py` runs them.

| Step | When | How | Re-run |
|---|---|---|---|
| Dry run | the DPO, `POST /retention-policies/dry-run` | `retention_preview` per saved rule (app role may call it) | Safe: counts only |
| `retention.apply` | daily 02:50, per tenant, queue `compliance`, maintenance role | enabled rules of `chat_messages`, `transcripts`, `security_log`; `retention_batch` 5,000 at a time; each batch commits with the run's counts and cursor; stops after 45 s (the job's transaction ends at 90 s) | Safe: purged rows are never selected again; the next run takes over the cursor of a run that failed or stopped early |

Reading a run report: `GET /retention-runs`, or `retention_runs` rows. `counts_doc` has `affected` per category,
`held_doc` the held records per hold id, `cursor_doc` the resume point (`null` when the run finished everything),
`error_code` the exception class of a failed run. Metrics: `retention_records_total{category}`,
`retention_runs_failed_total` (alarm on any increase; E02-S05-T03); the job's run and failure are also in
`platform.job_runs`, and the queue retries a failed run.

Resuming a failed run: nothing to do. The queue retries it; otherwise the next night's run starts from its
cursor. A run whose worker died stays `running` until the next run marks it `failed` (`INTERRUPTED`).

Placing a legal hold: the DPO, `POST /legal-holds` with the patient, insurance case or complaint and a reason.
It takes effect for the next batch: a batch in flight finishes first (the tenant's hold lock). Release with
`DELETE /legal-holds/{id}` and a reason; the row stays.

Only the maintenance role may run `retention_batch` (SQLSTATE 42501 for others); no function runs without a
tenant in context. Downgrading 0055 is refused while a released hold keeps its reason (rule M-12).

## Erasures and restores

E02-S06, E02-S07; data LLD 5.3, 5.4. The DPO approves an erasure request in the Data rights desk; the worker's
`compliance.erasure` handler (queue `erasure`, maintenance role) runs the stores in order, the database last,
then issues the certificate.

| Step | When | How | Re-run |
|---|---|---|---|
| The cascade | on approval, then each step's completion | `compliance/app/erasure.py`; one `erasure_steps` row per store; the subject's account is blocked and its sessions end when it starts | Safe: a final step is never run again; `erasure.progress` (every 5 minutes) re-drives a waiting job |
| Certificate | when every step is final | `compliance/app/certificates.py`: PDF at `<tenant>/erasure-certificates/<job id>`, a `documents` row of kind `erasure_certificate`, its SHA-256 in `erasure_jobs.certificate_sha256`; the job and the request become `completed` | Safe: a completed job is skipped |
| Replay entry | with the certificate | `<tenant>/erasure-replay/<job id>`: job id, approving DPO, completion time, the subject's hashes and the blind-index key version that made them (`hash_key_version`); no personal data | Written once per job |
| `erasure.replay` | after every restore, before traffic | `python -m clinic.entrypoints.erasure_replay` (below) | Safe: a person already erased changes no further |

Reading a job: `erasure_steps` per store has `status`, `attempts`, `error_code` and `evidence_doc` (the
inventory of opaque ids, the result, and `kept_for_holds`). A step failing 5 times logs
`erasure_step_needs_attention`; a job unfinished 24 hours after approval logs `erasure_overdue`
(`compliance_erasure_overdue_total`). Both reach the DPO and on-call.

### Restoring a database: replay the erasures first

A backup taken before an erasure still holds the person. Backups are kept 35 days, so every restore must
re-apply the erasures of that window before the database is used (E02-S06-AC4).

1. Restore into the target, and keep it out of service until step 4: no API, worker, scheduler or bot points
   at it. (The per-tenant read-only mode of data LLD 5.4, in `tenant_controls`, is not built yet.)
2. Make sure the worker's settings point at the restored database, and `LOCAL_OBJECT_DIR` at the live replay
   log (not a copy restored with the database): the entries written after the backup are the ones needed.
3. Run, from `apps/backend`, with the worker's environment:

   ```powershell
   uv run python -m clinic.entrypoints.erasure_replay
   ```

   It replays every tenant that has an entry in the replay log, whatever its status in the restored catalog
   (suspended and offboarding tenants too), as `clinic_maintenance`, one transaction per tenant. Exit 0:
   every entry replayed, or its person was never in this copy. Exit 1: a tenant or an entry failed; the log
   names the tenant, the job id and the error code (`erasure_replay_failed`, `erasure_replay_entry_failed`),
   never the person. Exit 78: a setting is missing. Codes that stop the restore:

   | Code | Meaning | What to do |
   |---|---|---|
   | `tenant_not_in_copy` | the log has entries for a tenant the restored catalog does not hold | Check the copy is the right one; a tenant whose offboarding finished needs its replay entries removed with its data |
   | `hash_key_missing` | nobody matched, and the copy lacks the blind-index key version the entry was hashed with | Restore the tenant's `tenant_data_keys` rows of that version (a backup older than a key rotation), then run again |
   | `hash_key_unknown` | nobody matched a version 1 entry, which does not name its key | Check by hand that the person is not in the copy, with the DPO |
   | `entry_unreadable` | the entry (named by its job id) is not JSON of version 1 or 2 | The audit entry `erasure.completed` of that request holds the same hashes and key version: rewrite the entry from it with the DPO, then run again |
4. Check the log line `erasure_replayed` per tenant: `entries` read, `matched` subjects (every erased person
   still has a pseudonymised row, so `matched` equals `entries` unless the backup predates the person),
   `absent` (matched nobody under the key that hashed them: the person was never in this copy) and `rows`
   changed. Fix any failure and run it again before the database goes back into service.
5. A restore taken before an approval brings back the request as undecided: the replay still erases the
   person, so tell the DPO, who closes the request from the certificate.

Not built yet: the S3 adapter (P1-S09), which keeps the replay log in the audit archive bucket under Object
Lock and erases every object version in Mumbai and in the `ap-south-2` replica. Today one local directory
(`LOCAL_OBJECT_DIR`, decision D-69) holds documents, certificates and the replay log, and a file has one
version. Not rehearsed yet: a real restore with this step (E02-S06-T06's staging rehearsal waits for the
staging environment).

## Waiting-hall screens

E13-S04. A branch admin pairs a TV in three steps; the TV never types anything.

1. Settings, Branches, the branch, Waiting-hall screens: name the screen and list its rooms (none shows the
   whole branch), then Create screen and Copy address.
2. Open the address (`/queue/display/{id}` on the dashboard's host) in the TV's browser, full screen. It shows a
   6-digit code and asks for a new one every 10 minutes.
3. Type that code in the screen's row and Pair screen. The TV shows the calls of its rooms within seconds.

A doctor's room is set on the doctor's page, Consultation rooms; Call next shows it. A token called before the
room was set has none, so it appears only on whole-branch screens.

Removing a screen (Remove screen) stops its TV within seconds: it then says the address is not in use. To reuse
the TV, create a new screen and pair it. A TV that says Reconnecting has had no data for 30 s: check its network;
it recovers by itself. "Cannot reach SlotSense AI" before pairing means the code request failed or was rate
limited (10 a minute per address); it tries again after 15 s.

## Known issues on this PC

| Symptom | Cause | Fix |
|---|---|---|
| `Failed to spawn: pytest … An Application Control policy has blocked this file (os error 4551)` | Windows Application Control blocks some console-script launchers (`pytest.exe`, `pip-audit.exe`; since 2026-11-10 also `clinic-api.exe`) | `uv run python -m pytest …`, `uv run python -m pip_audit`; `start.ps1` and `restart.ps1` start the API and bot as `python -m clinic.api` / `python -m clinic.bot` |
| Port 3000 or 8000 already in use | Other programs on this PC | `-WebPort 3100`; `API_PORT=8010` in `.env` (rebuild the dashboard after changing it) |
| `EADDRINUSE` after stopping a background run, or tests failing with 401s | A stopped shell left its `node`/`python` child running (it may also keep truncating `clinic_test`) | Find it: `Get-CimInstance Win32_Process -Filter "Name='node.exe' OR Name='python.exe'"`; stop only that PID |
| Bot replies "Sorry, I can't answer right now…" | Gemini slower than `LLM_TIMEOUT_SECONDS` per call, or the whole reply over `AGENT_TURN_BUDGET_SECONDS` | Provider latency (R-GEM-02); measured 11–37 s per minimal call on 2026-11-04 afternoon |
| Every bot reply is the fallback; logs show `llm_unavailable … reason=quota_exhausted` | Gemini free-tier daily quota used up (500 requests per day per model, QUOTA-01); evaluation runs count against the same quota | Wait for the reset (midnight Pacific time; `retryDelay` in the 429), or use a paid tier; run evaluations in their own Google Cloud project (limits are per project, not per key). Check each model's free limit in AI Studio before switching: `gemini-3.5-flash` allows only 20/day |
| Dashboard shows an error and the dashboard log has `Failed to proxy … ECONNRESET` | Before D-48 the API closed idle connections after 5 s, the same time the dashboard proxy reused them | Fixed (API keep-alive 65 s). If it returns, check `KEEP_ALIVE_SECONDS` in `apps/backend/src/clinic/entrypoints/startup.py` is still longer than the proxy's idle time |
| Slow dashboard actions (booking ≈ 6 s) | Database in `eu-west-3`, ~128 ms per round trip (R-LAT-01) | Host the API next to the database, or move the project to `ap-south-1` |

## Database

- Schemas: `clinic` (dev, used by the running app) and `clinic_test` (tests, truncated by every test run);
  `platform` (tenant catalog, no patient data) and its twin `platform_test`. Never point tests at `clinic` or
  `platform`.
- Migrations: two histories, run platform first: `uv run alembic --name platform -x schema_set=dev upgrade
  head`, then `--name tenant` (and both with `schema_set=test`); reversible (`downgrade -1`). The Phase 1 form
  `uv run alembic -x schema=clinic upgrade head` still runs the tenant history, and
  `uv run python -m clinic.entrypoints.migrate --schema-set dev` runs both upgrades in order. The platform downgrade of p001
  stops when it would delete rows it did not create; `-x allow_data_loss=p001` overrides it only with an
  approved change record.
- Releases R0.1 to R0.3 (tenant 1), their gates and rollback, and a migration that stopped part way or answers
  `refused: the ... stopped part way`: [`runbooks/tenancy-migration.md`](runbooks/tenancy-migration.md).
- After any migration: `uv run python scripts/lint_platform_schema.py --schema-set dev` (no patient data in
  the platform schema; P2-S01-AC5).
- Account holders (revision 0013 and the job `backfill_account_holders`; E06-S01, data LLD 4.4). Order: the
  migration job (`python -m clinic.entrypoints.migrate`) runs both histories to head, then the job, as the
  runtime role under each tenant's context, in batches of 5,000 patients. A re-run does only what is left.
  The job's `backfill_done` log line carries counts only: `patients_sealed`, `holders_completed`,
  `holders_created`, `numbers_taken` (the number already has a holder from a web sign-in; the desk binds the
  person) and `unreadable` (a Phase 1 value that is not E.164). A failed tenant exits 1; run the job again.
  Checks after it (E06-S01-AC1): live patients with a number or a Telegram ID = holders with a `self` link plus
  `numbers_taken`; no anonymised patient has a holder; the appointment fingerprint is unchanged
  (`migrations/tenant/fingerprint.py`, as `scripts/rollback_proof.py` takes it). The staging rehearsal at 10 times tenant 1's rows (E06-S01-AC5: under 5 minutes,
  no lock on `appointments` over 1 s) waits for the staging environment (E06-S01-T04).
  Downgrade of 0013: allowed only while the new tables hold backfilled rows alone (every holder and link id is
  a patient id, version 1); it stops with counts otherwise (rule M-12), and `-x allow_data_loss=0013` needs an
  approved change record. Dual write: until the contract revision that drops `patients.phone` and
  `patients.telegram_user_id`, adding a holder's own person also writes them to that person's row. The
  contract runs at least 7 days after the release that reads only `account_holders`, after a dump of
  `patients` to the backup bucket. The release checklist's Migrations gate covers it.
- Role settings (`log_statement`, timeouts) apply to new connections only: after changing them, restart the
  API and the bot so pooled connections are replaced.
- Demo data: `uv run python scripts/seed.py --target dev` (idempotent; refuses `ENV=production`).
- Plan of the dev hospital (tenant 1). Revision p009 gives it the Clinic plan; on 24 Dec 2026 the dev database
  moved it to Hospital chain, so every Phase 2 screen can be tested (owner's choice). Until the operations
  console changes plans, change it as `clinic_migrator` (the table owner) in one transaction. Rows are never
  deleted (the `guard_tenant_entitlement` trigger refuses): the current plan rows end and the new plan's rows
  start. Revert by running the same with `clinic` as the plan. Check that the counts match the plan's
  `plan_features` before committing:

  ```sql
  update platform.tenant_entitlements set effective_to = now()
   where tenant_id = '00000000-0000-7000-8000-000000000001' and source = 'plan' and effective_to is null;
  insert into platform.tenant_entitlements (tenant_id, feature_id, source, enabled, limit_value)
  select '00000000-0000-7000-8000-000000000001', pf.feature_id, 'plan', pf.enabled, pf.limit_value
    from platform.plan_features pf join platform.plans p on p.id = pf.plan_id
   where p.code = 'hospital_chain' and p.status = 'active';
  ```
- Patient app address of the dev hospital: `ranchi.localhost` (kind `patient_web`, status `active`, added on
  24 Dec 2026 as `clinic_migrator`), so the patient app opens at `http://ranchi.localhost:3400/en`
  (apps/patient/README.md). Remove it with
  `delete from platform.tenant_domains where host = 'ranchi.localhost';`.

## Tests and evaluation

```powershell
Set-Location apps/backend
uv run python -m pytest                       # unit + integration; ~26 min against eu-west-3, ~22 s in CI
uv run python -m pytest -m eval tests/integration/test_agent_eval.py   # 38 scenarios, real Gemini, ~20 min
Set-Location ../web
npm run lint; npx tsc --noEmit; npm run test  # dashboard checks
npx playwright test                            # E2E: needs the running stack and E2E_* in .env.local
```

Integration, live and evaluation runs share `clinic_test`: run one at a time. The evaluation report lands in
`apps/backend/reports/` (git-ignored); copy the ones you keep into `docs/testing/`.

## Releases

All work happens on `dev`, or on a short-lived branch merged into `dev` once checks pass. Never commit to,
merge into or push `main`; push `dev` only when asked (project `CLAUDE.md`, Git). GitHub Actions runs the backend
(lint, types, migrations, tests, pip-audit) and dashboard (lint, types, tests, build, npm audit) jobs on every
push and pull request.
