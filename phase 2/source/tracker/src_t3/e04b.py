"""E04 integration hub, stories S07-S12."""

from common import A11Y, A11Y_TEST, AUDIT, BEE, FEE, INTE, OPSE, PG, UI, XT, T, story

S07 = story(
    "E04-S07",
    T(
        "DB",
        "Record file identity on import runs",
        "Add `sync_runs.source_object_key` and `sync_runs.file_sha256` with `ck_sync_runs_file` (data LLD 3.14) in "
        "revision 0026 or the next free one so a repeated drop is traceable; row-level upserts use "
        "`connector_mappings.external_code` and `content_hash` (E04-S03-T01). Reversible. "
        "Done when: E04-S07-AC1 and AC3 runs are traceable to their file, covered by `test_migrations.py`.",
        2,
        [1, 3],
        ["E04-S03-T01"],
    ),
    T(
        "OPS",
        "Provision the per-tenant import prefix with encryption and least-privilege access",
        "Create `s3://<env>-imports/<tenant_id>/<connector_id>/inbox/` with SSE-KMS, a bucket policy allowing only the "
        "worker role to read and the upload path to write, lifecycle expiry for processed files, and the malware-scan "
        "hook used for uploads (ADR-211). Imports use this S3 prefix only; no SFTP endpoint is built until one in "
        "ap-south-1 is confirmed (E04-S07 notes). Terraform in `infrastructure/terraform/modules/imports/`. "
        "Done when: E04-S07-AC1 drops land in the tenant prefix and AC5 alerts route to the tenant admin in staging.",
        4,
        [1, 5],
        ["P1-S05-T01"],
        OPSE,
    ),
    T(
        "INT",
        "Build the CSV batch adapter with row validation, content-hash upserts and an error report",
        "Implement `apps/backend/src/clinic/integration/infra/adapters/csv_drop.py`: refuse files over 50 MB or not "
        "UTF-8 with a reason; validate each row against the mapped template (dates, department codes); upsert valid "
        "rows by source key (`connector_mappings.external_code`) and `content_hash` so the same file twice changes nothing; write an error report (row "
        "number, column, reason, no patient names) to the tenant's S3 prefix. "
        "Done when: E04-S07-AC2, AC3 and AC5 pass adapter tests with fixture files.",
        6,
        [2, 3, 5],
        ["T01", "T02", "E04-S12-T02"],
    ),
    T(
        "BE",
        "Pick up dropped files every 15 minutes, record runs and serve the error report",
        "In `apps/backend/src/clinic/integration/app/imports.py`: `connector.pull` lists new objects under the "
        "connector's inbox prefix every 15 minutes, starts one `sync_runs` row per file (trigger `import`, "
        "`source_object_key`, `file_sha256`) and runs the adapter on the `connector-sync` queue; a refused file ends "
        "the run `failed` with the reason and emits `connector.sync_failed` to alert the admin. Serve "
        "`GET /api/v1/sync-runs` (LLD 7.3) and `GET /api/v1/sync-runs/{sync_run_id}/error-report` returning a 5-minute "
        "presigned URL. "
        "Done when: E04-S07-AC1 (2,000 rows complete within 15 minutes of the drop), AC2 and AC5 pass "
        "`apps/backend/tests/integration/test_batch_import.py`.",
        4,
        [1, 2, 5],
        ["T03"],
    ),
    T(
        "INT",
        "Build the read-only database-view adapter and refuse unsafe SQL",
        "Implement `apps/backend/src/clinic/integration/infra/adapters/db_view.py`: connect with a read-only account "
        "over TLS or a private link, run only the saved parameterised SELECT; saving a mapping parses the statement and "
        "refuses anything but one SELECT without data-modifying clauses with `UNSAFE_SQL` (a SQL parser is a new "
        "dependency needing approval). "
        "Done when: E04-S07-AC4 passes adapter tests including DML, DDL and stacked statements.",
        6,
        [4],
        ["E04-S12-T02"],
    ),
    T(
        "FE",
        "Wire import runs, error-report download and the view-SQL save",
        "Add queries and mutations to `apps/web/features/integrations/api.ts` for runs with counts, the presigned error "
        "report, and saving the view SQL with `UNSAFE_SQL` mapping. "
        "Done when: Vitest covers E04-S07-AC2 and AC4 handling.",
        2,
        [2, 4],
        ["T04", "T05"],
        FEE,
    ),
    T(
        "FE",
        "Show import runs, error reports and the view-SQL editor on the connector page",
        "Add `apps/web/features/integrations/import-runs.tsx` and `view-sql-editor.tsx`: run history with counts and "
        "refusal reasons, error-report download, SQL editor with the unsafe-statement message; "
        f"{A11Y}. "
        "Done when: E04-S07-AC2, AC4 and AC5 are visible to a Hospital IT and integration admin.",
        6,
        [2, 4, 5],
        ["T06"],
        UI,
    ),
    T(
        "SEC",
        "Review file and database-view imports",
        "Review file size and encoding checks, malware scanning of dropped files, error reports free of patient names, "
        "the read-only account and parameterised SELECT, and SQL parsing bypasses. Verifies CTL-21, CTL-23 and CTL-55. "
        "Done when: E04-S07-AC2, AC4 and AC5 are confirmed with no open high finding.",
        3,
        [2, 4, 5],
        ["T03", "T05"],
    ),
    T(
        "DOC",
        "Document the CSV template and the database-view rules",
        "Write `docs/integration/batch-import-guide.md`: template columns, encoding and size limits, error report "
        "format, the read-only SELECT rule and `UNSAFE_SQL`. "
        "Done when: the guide covers E04-S07-AC1, AC2, AC4 and AC5.",
        1,
        [1, 2, 4, 5],
        ["T05"],
        INTE,
    ),
    T(
        "QA",
        "Automate batch import criteria",
        f"Integration tests ({PG}): 2,000 schedule rows dropped to the tenant's S3 prefix load within 15 minutes (AC1); 20 bad rows reported "
        "with row, column and reason and no names, others load (AC2); the same file twice changes nothing (AC3); DML "
        "and DDL refused, SELECT runs read-only (AC4); a 51 MB file and a Latin-1 file refused with alerts (AC5). "
        "Done when: E04-S07-AC1 to AC5 pass.",
        8,
        [1, 2, 3, 4, 5],
        ["T04", "T05"],
    ),
)

S08 = story(
    "E04-S08",
    T(
        "DB",
        "Add rotation and approved-field columns to webhook subscriptions",
        "In the next free revision add `outbound_webhook_subscriptions.previous_secret_ct`, "
        "`previous_secret_expires_at`, `approved_fields_doc jsonb`, `fields_approved_by` (DPO staff user) and "
        "`fields_approved_at` with their CHECKs, as data LLD 3.14 now specifies. Reversible. "
        "Done when: E04-S08-AC3 and AC5 are storable, covered by `test_migrations.py`.",
        3,
        [3, 5],
        ["E04-S01-T01"],
    ),
    T(
        "BE",
        "Manage webhook subscriptions with SSRF checks, one-time secrets, rotation and DPO field approval",
        "In `apps/backend/src/clinic/integration/app/outbound_webhooks.py` serve the LLD 7.3 F4.hub endpoints "
        "(`/api/v1/webhook-subscriptions`, PATCH, DELETE, `rotate-secret`, deliveries, `redeliver`) plus "
        "`PUT /api/v1/webhook-subscriptions/{subscription_id}/approved-fields` (DPO role, step-up). Saving resolves the "
        "host and refuses non-HTTPS URLs, ports other than 443 or 8443, and private, loopback, link-local (including "
        "169.254.169.254), carrier-grade NAT, multicast or IPv6 unique-local addresses with "
        "`WEBHOOK_URL_NOT_ALLOWED`. The secret is returned once; rotation keeps the old secret for 24 hours. Audit "
        "action `integration.webhook_subscription.changed`. " + XT + " "
        "Done when: E04-S08-AC3, AC4, AC5 and AC6 pass `apps/backend/tests/integration/test_webhook_subscriptions.py`.",
        8,
        [3, 4, 5, 6],
        ["T01", "P3-S09-T01", "P2-S10-T02"],
    ),
    T(
        "INT",
        "Deliver signed webhooks with dual signatures, retries and rebinding-safe connections",
        "Implement the `outbound-webhooks` consumer: payload of ids and status only (BE-30 schema, `schema_version`), "
        "plus DPO-approved fields when present; headers `SlotSense-Webhook-Id`, `SlotSense-Webhook-Timestamp` and "
        "`SlotSense-Signature: v1=<hex HMAC-SHA256 of timestamp.body>`, with a second `v1=` value for the previous "
        "secret during the 24-hour window; 10 s timeout; retries with jitter over about 22 hours on the "
        "schedule of backend LLD 10.11 (the queue consumer's own backoff ends much sooner and does not follow it), then a "
        "`dead_letters` row and an alert to the tenant's IT admin; the host is re-resolved and re-checked at every "
        "delivery and the connection goes to the checked address with the original host for TLS. "
        "Done when: E04-S08-AC1 to AC5 pass delivery tests against a local receiver.",
        8,
        [1, 2, 3, 4, 5],
        ["T02", "E04-S09-T02", "P4-S01-T03"],
    ),
    T(
        "FE",
        "Wire subscription, rotation, approval and delivery-log calls",
        "Add the webhook calls to `apps/web/features/integrations/webhooks-api.ts` (secret shown once and dropped from "
        "memory after close, the `STEP_UP_REQUIRED` step-up flow, `WEBHOOK_URL_NOT_ALLOWED` mapping). "
        "Done when: Vitest covers E04-S08-AC3 and AC4 handling.",
        2,
        [3, 4],
        ["T02"],
        FEE,
    ),
    T(
        "FE",
        "Build the webhook subscriptions screen with delivery log and DPO approval",
        "Build `apps/web/app/(staff)/settings/integrations/webhooks/page.tsx`: create with event types, the secret "
        "shown once with a copy action, rotate, delivery attempts with status codes, and the DPO field-approval panel; "
        f"{A11Y}. "
        "Done when: E04-S08-AC1, AC3, AC4 and AC5 are usable by IT admin and DPO roles.",
        6,
        [1, 3, 4, 5],
        ["T04"],
        UI,
    ),
    T(
        "SEC",
        "Review outbound webhooks for SSRF, signing and data minimisation",
        "Review the SSRF guard at save and at delivery (DNS rebinding, redirects not followed), signature scheme and "
        "rotation, payload minimisation and the DPO approval path, and cross-tenant refusal. Verifies CTL-05, CTL-15, "
        "CTL-31 and CTL-42. "
        "Done when: E04-S08-AC1, AC4, AC5 and AC6 are confirmed with no open high finding.",
        4,
        [1, 4, 5, 6],
        ["T03"],
    ),
    T(
        "DOC",
        "Publish the outbound webhook guide with a verification snippet",
        "Write `docs/api/outbound-webhooks.md`: event names, payload schema, headers, signature verification snippet, "
        "5-minute timestamp tolerance, dedupe on `SlotSense-Webhook-Id`, retry schedule and secret rotation. "
        "Done when: the guide covers E04-S08-AC1 to AC3 and its snippet verifies a recorded delivery.",
        3,
        [1, 2, 3],
        ["T03"],
        INTE,
    ),
    T(
        "QA",
        "Automate outbound webhook criteria",
        f"Integration tests ({PG}) with a local receiver: signed POST on `appointment.created` (AC1); 5xx and 10 s "
        "timeouts retried then dead-lettered with an alert, using a fast test schedule (AC2); dual signatures during "
        "rotation then one (AC3); private and link-local URLs refused at save and a rebinding host refused at delivery "
        "(AC4); payload has ids and status only unless approved (AC5); cross-tenant case (AC6). "
        "Done when: E04-S08-AC1 to AC6 pass.",
        8,
        [1, 2, 3, 4, 5, 6],
        ["T03", "T05"],
    ),
)

S09 = story(
    "E04-S09",
    T(
        "DB",
        "Add correlation, error class, hold and large-payload pointer to `dead_letters`",
        "Add `dead_letters.correlation_id`, `error_class` (CHECK: transient, permanent, schema, auth, mapping, "
        "patient_unmatched, malformed), `held_until`, `held_by` and `payload_object_key` (S3 pointer for payloads over "
        "the 256 KB SQS design limit), as data LLD 3.19 specifies, in revision 0004 if it has not shipped, otherwise the "
        "next free revision. Reversible. "
        "Done when: E04-S09-AC1 and AC5 are storable, covered by `test_migrations.py`.",
        2,
        [1, 5],
        ["E04-S01-T01"],
    ),
    T(
        "INT",
        "Classify connector failures and write dead letters with encrypted payload pointers",
        "In `apps/backend/src/clinic/integration/app/failures.py`: retryable errors (timeout, 5xx, 429) get 5 attempts "
        "with jitter; non-retryable 4xx (400, 401, 403, 422) go straight to `dead_letters` (source `connector`) with "
        "error class, attempt count, correlation id and the payload encrypted in `payload_ct` or in S3 under the "
        "tenant prefix with `payload_object_key`; the health page DLQ count reads these rows. "
        "Done when: E04-S09-AC1 and AC3 pass `apps/backend/tests/integration/test_integration_dead_letters.py`.",
        6,
        [1, 3],
        ["T01", "P4-S02-T03"],
    ),
    T(
        "BE",
        "List, view, replay, hold and discard dead letters with payload access control",
        "Serve `GET /api/v1/integration/dead-letters` (entity type, id, error and age; never names or phones), "
        "`GET /api/v1/integration/dead-letters/{dead_letter_id}/payload` (scope `integration.payload.read`, each view "
        "audited as `integration.payload.viewed`), `POST .../replay` (single or a selected batch; original idempotency "
        "key; already-applied messages acknowledged without a second write; result per message), `POST .../discard` "
        "and `POST .../hold`. " + AUDIT + " "
        "Done when: E04-S09-AC2 and AC4 pass `test_integration_dead_letters.py`.",
        6,
        [2, 4],
        ["T02", "P4-S06-T02"],
    ),
    T(
        "BE",
        "Purge dead letters older than 30 days unless held",
        "Register `integration_dead_letters.purge` (daily, per tenant; LLD 8.5) in "
        "`apps/backend/src/clinic/integration/jobs.py`: delete rows and S3 payloads older than 30 days where "
        "`held_until` is null or past, and write one summary audit entry with the count. "
        "Done when: E04-S09-AC5 passes with a frozen clock.",
        3,
        [5],
        ["T03"],
    ),
    T(
        "FE",
        "Wire dead-letter list, payload, replay and hold calls",
        "Add the dead-letter calls to `apps/web/features/integrations/api.ts` with per-message replay results and 403 "
        "mapping for payload access. "
        "Done when: Vitest covers E04-S09-AC2 and AC4 handling.",
        2,
        [2, 4],
        ["T03"],
        FEE,
    ),
    T(
        "FE",
        "Build the dead-letter tab with confirmed replay and per-message results",
        "Add `apps/web/features/integrations/dead-letters.tsx`: list with entity type, id, error and age; replay asks "
        "for confirmation with the message count and shows the result per message; payload view only for permitted "
        f"users; hold toggle; {A11Y}. "
        "Done when: E04-S09-AC2 and AC4 are usable by a Hospital IT and integration admin.",
        6,
        [2, 4],
        ["T05"],
        UI,
    ),
    T(
        "SEC",
        "Review dead-letter payload access and replay safety",
        "Review payload encryption, the payload-read scope and per-view audit, replay idempotency, and purge holds. "
        "Verifies CTL-15, CTL-24, CTL-39 and CTL-57. "
        "Done when: E04-S09-AC2 and AC4 are confirmed with no open high finding.",
        3,
        [2, 4],
        ["T03"],
    ),
    T(
        "DOC",
        "Document dead-letter endpoints and the replay procedure",
        "Add the dead-letter endpoints to `docs/api/staff-api.md` and the replay procedure after an HIS outage to "
        "`docs/operations/runbook.md`. "
        "Done when: the documents cover E04-S09-AC2, AC4 and AC5.",
        1,
        [2, 4, 5],
        ["T03"],
        BEE,
    ),
    T(
        "QA",
        "Automate retry, dead-letter and replay criteria",
        f"Integration tests ({PG}): 5 retryable failures produce a dead letter with all fields and the health count "
        "(AC1); replay of 30 messages with original keys, already-applied ones acknowledged once (AC2); a 400 goes "
        "straight to the dead letters (AC3); list without names, payload view gated and audited (AC4); purge at 30 days "
        "with a held row kept (AC5). "
        "Done when: E04-S09-AC1 to AC5 pass.",
        8,
        [1, 2, 3, 4, 5],
        ["T03", "T04", "T06"],
    ),
)

S10 = story(
    "E04-S10",
    T(
        "BE",
        "Compute connector health, evaluate thresholds every minute and show test-connection details",
        "Add `apps/backend/src/clinic/integration/app/health.py`: per connector `healthy`, `degraded` or `down` from "
        "last successful sync, lag (`sync_runs.lag_seconds`), 1-hour and 24-hour error rates, DLQ count and breaker "
        "state, refreshed by a one-minute evaluation and served with `GET /api/v1/connectors` and "
        "`GET /api/v1/connectors/{connector_id}` at p95 under 1 s; lag over 15 minutes or a breaker open for 5 minutes "
        "changes the status and emits `connector.sync_failed` (email to the tenant admin, alert to SlotSense "
        "operations); `connector.recovered` on recovery. The test-connection result carries round-trip time and the "
        "HIS version string, and on failure the error class only, never credentials or stack traces. " + XT + " "
        "Done when: E04-S10-AC1 to AC4 pass `apps/backend/tests/integration/test_connector_health.py`.",
        6,
        [1, 2, 3, 4],
        ["E04-S09-T02", "E04-S01-T02"],
    ),
    T(
        "OPS",
        "Publish connector health metrics and alarms with runbook links",
        "Emit per-tenant connector metrics (lag, error rate, DLQ depth, breaker state) through OpenTelemetry to "
        "CloudWatch, and add alarms for degraded and down states routed to SlotSense operations with severity, owner "
        "and runbook URL (P5-S04 rule). Terraform in `infrastructure/terraform/modules/observability/`. "
        "Done when: E04-S10-AC2 alarms fire in staging when a connector is forced to lag.",
        4,
        [2],
        ["P5-S04-T02"],
        OPSE,
    ),
    T(
        "FE",
        "Wire health data and the test-connection action",
        "Add health fields and the test mutation to `apps/web/features/integrations/api.ts` with background refresh. "
        "Done when: Vitest covers E04-S10-AC1 and AC3 data shapes.",
        2,
        [1, 3],
        ["T01"],
        FEE,
    ),
    T(
        "FE",
        "Build the connector health view",
        "Add `apps/web/features/integrations/connector-health.tsx`: status as text and icon, last success, lag, error "
        "rates, DLQ count, breaker state, master-of settings, and Test connection with round-trip time and HIS "
        f"version or the error class; {A11Y}. "
        "Done when: E04-S10-AC1, AC3 and AC5 are met on desktop and tablet projects.",
        6,
        [1, 3, 5],
        ["T03"],
        UI,
    ),
    T(
        "SEC",
        "Review health and test-connection output",
        "Review that health and test output never expose credentials, endpoints' secrets or stack traces, and that "
        "health data is tenant-isolated. Verifies CTL-15, CTL-16 and CTL-27. "
        "Done when: E04-S10-AC3 and AC4 are confirmed with no open high finding.",
        2,
        [3, 4],
        ["T01"],
    ),
    T(
        "DOC",
        "Document connector health states and the alert runbook",
        "Add health fields and states to `docs/api/staff-api.md` and a degraded or down connector runbook to "
        "`docs/operations/runbook.md`. "
        "Done when: the documents cover E04-S10-AC1 and AC2.",
        1,
        [1, 2],
        ["T01", "T02"],
        INTE,
    ),
    T(
        "QA",
        "Automate connector health criteria",
        f"Integration tests ({PG}): health fields and a p95 under 1 s measurement (AC1); forced lag and breaker states "
        "change status and alert (AC2); test-connection success and failure output (AC3); cross-tenant case (AC4). "
        f"Playwright `apps/web/tests/e2e/connector-health.spec.ts` with {A11Y_TEST} (AC5). "
        "Done when: E04-S10-AC1 to AC5 pass.",
        6,
        [1, 2, 3, 4, 5],
        ["T01", "T04"],
    ),
)

S11 = story(
    "E04-S11",
    T(
        "DB",
        "Seed the connector meters in the feature catalogue",
        "Platform data revision adding the `platform.features` rows of the data LLD 3.2 meter catalogue: "
        "`meter.his_connector_setup` (sum) and `meter.his_connector_month` (max), kind `meter`, unit `connector`, "
        "`billable` true; prices stay in the E05 price book. Reversible. "
        "Done when: E04-S11-AC1 meters exist, covered by `test_migrations.py`.",
        2,
        [1],
        ["E05-S07-T01"],
    ),
    T(
        "BE",
        "Write setup-fee and monthly connector usage events idempotently, production only",
        "In `apps/backend/src/clinic/integration/app/metering.py`: when a production connector first becomes `active`, "
        "record through `platform.contracts.Metering.record_usage` one setup event (idempotency key "
        "`connector_setup:<connector_id>`) and one monthly event (`connector_month:<connector_id>:<YYYY-MM>`); a monthly "
        "job on the 1st records the month for each production connector that is active; disable and re-enable within "
        "a month add nothing; sandbox connectors record nothing. "
        "Done when: E04-S11-AC1 to AC3 pass `apps/backend/tests/integration/test_connector_metering.py`.",
        6,
        [1, 2, 3],
        ["T01", "E04-S01-T02"],
    ),
    T(
        "BE",
        "List connectors on the invoice preview without credentials",
        "Expose connector usage lines to the E05 invoice preview through `integration.contracts.Connectors`: type, "
        "branch and state per connector, never credential fields. "
        "Done when: E04-S11-AC4 passes `test_connector_metering.py::test_invoice_preview` for 4 production connectors.",
        3,
        [4],
        ["T02", "E05-S09-T07"],
    ),
    T(
        "SEC",
        "Review connector metering for billing integrity",
        "Review idempotency keys, production-only metering, and that invoice lines carry no credential data. Verifies "
        "CTL-03 and CTL-24. "
        "Done when: E04-S11-AC1, AC2 and AC4 are confirmed with no open high finding.",
        2,
        [1, 2, 4],
        ["T02", "T03"],
    ),
    T(
        "QA",
        "Automate connector metering criteria",
        f"Integration tests ({PG}): first production activation writes one setup and one monthly event (AC1); disable "
        "and re-enable in a month gives one monthly unit and no second setup fee (AC2); sandbox writes nothing (AC3); "
        "invoice preview lists 4 connectors with type, branch and state only (AC4). "
        "Done when: E04-S11-AC1 to AC4 pass.",
        4,
        [1, 2, 3, 4],
        ["T03"],
    ),
)

S12 = story(
    "E04-S12",
    T(
        "DB",
        "Add mapping versions and the platform code-system store",
        "In the next free revision add `connectors.mapping_version integer not null default 1`; in the platform branch "
        "create `platform.code_system_versions` (`system`, `version`, `released_on`, `licence_ref`, `status` loading, "
        "active or retired, one active per system) and `platform.code_system_concepts` as data LLD 3.14 specifies "
        "(platform revision p004), and add `connector_mappings.validation_status` (`validated`, `unvalidated`) and "
        "`code_system_version` (not in data LLD 3.14). Reversible. "
        "Done when: E04-S12-AC4 and AC5 data is storable, covered by `test_migrations.py`.",
        4,
        [4, 5],
        ["E04-S01-T01"],
    ),
    T(
        "BE",
        "Validate mappings, block activation on unmapped codes, enforce master-of rules and schedule minimums",
        "In `apps/backend/src/clinic/integration/app/mappings.py` serve `GET` and `PUT /api/v1/connectors/"
        "{connector_id}/mappings` (If-Match) for department and visit-type codes. Codes seen in the last 30 days of HIS "
        "data (recorded per sync run) must be mapped or explicitly ignored before activation, else "
        "`MAPPING_INCOMPLETE` listing them. `masters_doc` per entity (slots, patients, bills) is saved with the "
        "connector and enforced through `integration.contracts.Connectors.master_of`, which the scheduling, patients "
        "and payments services call before any write of an HIS-master entity; the setting appears on the health page. "
        "`schedule_doc` below the plan minimum returns `SYNC_INTERVAL_TOO_SHORT` stating the minimum. "
        "Done when: E04-S12-AC1, AC2 and AC3 pass `apps/backend/tests/integration/test_connector_mappings.py`.",
        8,
        [1, 2, 3],
        ["T01", "E04-S01-T02", "E01-S03-T01"],
    ),
    T(
        "BE",
        "Dry-run mapping changes on the last 100 records and validate clinical codes",
        "Add `POST /api/v1/connectors/{connector_id}/mappings/dry-run`: applies the proposed mapping to the last 100 "
        "synced records and returns before and after values (codes and ids only); the change applies only on "
        "confirmation, bumps `mapping_version` and writes audit `integration.mapping.updated`. SNOMED CT, ICD-10 and "
        "LOINC codes are validated against the active code-system release (one per system, used by every tenant) "
        "and unknown codes are "
        "rejected; when that code system is not loaded because its licence is not confirmed, the codes are stored as "
        "the HIS sends them with `validation_status` `unvalidated` and the API says so. "
        + AUDIT + " "
        "Done when: E04-S12-AC4 and AC5 pass `test_connector_mappings.py`.",
        6,
        [4, 5],
        ["T02"],
    ),
    T(
        "INT",
        "Load code-system releases and collect observed HIS codes per sync run",
        "Add a loader job for SNOMED CT (India release), ICD-10 and LOINC files into the platform code-system tables "
        "that refuses to load or activate a release without `licence_ref` (licence terms for multi-tenant SaaS use "
        "are Not verified, so none is loaded until confirmed), and record the distinct department "
        "and visit-type codes each sync run sees in `sync_runs.counts_doc` for the 30-day check. "
        "Done when: E04-S12-AC1 observed codes and AC5 code versions are available in staging.",
        4,
        [1, 5],
        ["T01", "E04-S03-T04"],
    ),
    T(
        "FE",
        "Wire mapping, masters, schedule and dry-run calls",
        "Add the mapping calls to `apps/web/features/integrations/mappings-api.ts` with If-Match, `MAPPING_INCOMPLETE`, "
        "`SYNC_INTERVAL_TOO_SHORT` and code-validation error mapping. "
        "Done when: Vitest covers E04-S12-AC1, AC3 and AC5 mappings.",
        3,
        [1, 3, 5],
        ["T02", "T03"],
        FEE,
    ),
    T(
        "FE",
        "Build the mapping editor with unmapped codes, masters, schedule and dry-run review",
        "Build `apps/web/features/integrations/mapping-editor.tsx` on the connector page: unmapped code list with map "
        "or ignore, master-of choices per entity, sync schedule with the stated minimum, the dry-run before and after "
        "table that must be confirmed, and a notice on codes stored `unvalidated` because their code system is not "
        f"loaded; {A11Y}. "
        "Done when: E04-S12-AC1 to AC6 are met on desktop and tablet projects.",
        12,
        [1, 2, 3, 4, 5, 6],
        ["T05"],
        UI,
    ),
    T(
        "SEC",
        "Review mapping dry runs and master-of enforcement",
        "Review that dry runs return codes and ids only (no patient demographics), master-of enforcement cannot be "
        "bypassed by any context writing an HIS-master entity, and mapping changes are audited. Verifies CTL-15, CTL-42 "
        "and CTL-57. "
        "Done when: E04-S12-AC2 and AC4 are confirmed with no open high finding.",
        2,
        [2, 4],
        ["T03"],
    ),
    T(
        "DOC",
        "Document mapping, master-of and schedule settings",
        "Add the mapping endpoints, master-of settings and schedule minimums to `docs/api/staff-api.md` and "
        "`docs/integration/his-adapter-guide.md`. "
        "Done when: the documents cover E04-S12-AC1 to AC5.",
        1,
        [1, 2, 3, 4, 5],
        ["T03"],
        INTE,
    ),
    T(
        "QA",
        "Automate mapping criteria",
        f"Integration tests ({PG}): activation blocked by unmapped codes until mapped or ignored (AC1); with HIS master "
        "for slots, patients and bills no direct SlotSense write happens (AC2); a 2-minute schedule refused with the "
        "minimum (AC3); dry run on 100 records then confirmed change with version audited (AC4); unknown SNOMED, "
        "ICD-10 and LOINC codes rejected for a loaded version, and codes of an unloaded (licence-unconfirmed) system "
        "stored as sent, marked `unvalidated` and flagged on the page (AC5). Playwright `apps/web/tests/e2e/connector-mapping.spec.ts` with "
        f"{A11Y_TEST} (AC6). "
        "Done when: E04-S12-AC1 to AC6 pass.",
        8,
        [1, 2, 3, 4, 5, 6],
        ["T03", "T06"],
    ),
)

TASKS = S07 + S08 + S09 + S10 + S11 + S12
