"""P2 Multi-tenancy core: stories S01-S05.

Order note: data LLD 4.2 runs revision 0004 (tenant-1 stamp, P2-S05) before 0005-0009
(keys and RLS, P2-S04), so P2-S04's revisions depend on P2-S05-T01 at task level.
"""

from common import BE_AGENT, DB_AGENT, OPS_AGENT, SEC_AGENT, qa, story, t

story(
    "P2-S01",
    t("DB", "Create the platform migration branch and revision p001 with the tenant catalog",
      "Split Alembic into the `tenant` and `platform` histories (data LLD 4.9: `apps/backend/alembic.ini` named sections, Phase 1 "
      "revisions 0001-0003 moved to `apps/backend/migrations/tenant/versions/` with ids unchanged). Platform revision `p001` creates "
      "`platform.tenants` (UUIDv7 `id`, `slug` unique on `lower(slug)`, legal and display names, `status`, `tier`, `db_cluster_id`, "
      "`kms_key_arn`, default time zone), `platform.db_clusters`, `platform.tenant_domains`, `platform.channel_routes`, "
      "`platform.tenant_controls`, `platform.tenant_data_keys`, the T6 lookup functions (`resolve_channel_route`, "
      "`resolve_tenant_domain`, `tenant_runtime_config`, `list_active_tenants`; data LLD 2.5) and tenant 1 under its fixed id. Because "
      "this story audits in R0, also create `platform.platform_audit_log` and `platform.platform_outbox_events` here (data LLD places "
      "them in `p004`, R1). `status` has the CHECK values `onboarding`, `active`, `suspended`, `offboarding`, `closed` (data LLD 3.2, as "
      "P2-S01-AC3 now reads). Done when: the revision upgrades and downgrades cleanly and supports P2-S01-AC1, AC2 and AC3.",
      8, acs=[1, 2, 3], deps=["P1-S08-T02"]),
    t("BE", "Build the tenant catalog service and the ops tenant endpoints",
      "`apps/backend/src/clinic/platform/` (`domain/tenant.py` state machine, `app/tenant_catalog.py`, `api/ops.py`): `POST`/`GET /api/ops/v1/tenants`, "
      "`GET`/`PATCH /api/ops/v1/tenants/{tenant_id}` and the `suspend` and `resume` actions of backend LLD 7.5, plus `offboard` and `close` actions (not "
      "yet in LLD 7.5). Allowed transitions `onboarding -> active -> suspended -> active`, `active|suspended -> offboarding` and "
      "`offboarding -> closed`; any other, for example `closed -> active`, returns 409 `INVALID_TENANT_TRANSITION` and leaves the status "
      "unchanged. "
      "A duplicate slug in any letter case returns 409 `TENANT_SLUG_TAKEN` and writes nothing. Writes audit `tenant.created` and "
      "`tenant.status_changed` to `platform.platform_audit_log` with actor, request ID and IP, and emit `tenant.created` to "
      "`platform.platform_outbox_events`. Every ops endpoint requires a signed-in operator (P3-S08-T03), who is the audit actor. "
      "Done when: P2-S01-AC1, AC2, AC3 pass in `apps/backend/tests/integration/test_tenant_catalog.py`.",
      8, acs=[1, 2, 3], deps=["T01", "P3-S08-T03"]),
    t("BE", "Mount the ops API only on the ops host and log staff-origin attempts",
      "In `apps/backend/src/clinic/entrypoints/api.py`, mount the `/api/ops/v1` router only for requests whose Host is the ops host; any "
      "`/api/ops/...` or `/ops/tenants` path on the staff origin returns 404 and records a security event `security.ops_route_on_staff_"
      "origin` with route, IP and user agent. Done when: a staff session calling any ops tenant endpoint gets 404 and the event is "
      "logged (P2-S01-AC4).",
      3, acs=[4], deps=["T02"]),
    t("DB", "Lint the platform schema against a column allow-list",
      "`apps/backend/scripts/lint_platform_schema.py` with `apps/backend/migrations/platform/column_allowlist.yaml`, run in "
      "`.github/workflows/ci.yml` after migrations: fails if any `platform` table has a column outside the allow-list or a column whose "
      "name matches patient-data patterns (names, phone numbers, dates of birth). Staff work identities in `staff_sessions` and "
      "`staff_identity_index` are listed explicitly. Done when: a planted `phone` column fails CI and the real schema passes "
      "(P2-S01-AC5).",
      3, acs=[5], deps=["T01"]),
    t("SEC", "Review the tenant catalog, ops API exposure and platform schema",
      "Verifies CTL-14 (platform operator access model), CTL-15 (authorization on every endpoint) and CTL-42 (no patient data in the "
      "platform schema): ops routes unreachable from the staff origin, audit fields complete, allow-list complete. Done when: findings "
      "closed (P2-S01-AC1, AC4, AC5).",
      3, acs=[1, 4, 5], deps=["T03", "T04"]),
    t("DOC", "Document the ops tenant endpoints and their problem codes",
      "`docs/api/ops-api.md` (new): tenant endpoints, states and transitions, `TENANT_SLUG_TAKEN` and `INVALID_TENANT_TRANSITION`, audit "
      "actions. Done when: it matches the generated ops OpenAPI document (P2-S01-AC1, AC2, AC3).",
      2, acs=[1, 2, 3], deps=["T02"], agent=BE_AGENT),
    qa("Automate the tenant catalog acceptance tests",
       "`apps/backend/tests/integration/test_tenant_catalog.py` on Postgres with RLS on: creation stores a UUIDv7 id, status `onboarding` "
       "and an audit row with actor, request ID and IP (AC1); `Sunrise-Hospitals` after `sunrise-hospitals` gives 409 "
       "`TENANT_SLUG_TAKEN` with no row written (AC2); every allowed transition succeeds and `closed -> active` gives 409 "
       "`INVALID_TENANT_TRANSITION` with the status unchanged (AC3); a staff session calling `/api/ops/v1/tenants` on the staff origin gets 404 and the security event (AC4); the schema lint "
       "passes on the migrated schema and fails on a fixture migration with a patient column (AC5). Done when: all pass in CI.",
       6, deps=["T05", "T06"]),
)

story(
    "P2-S02",
    t("BE", "Build the shared tenant context and the unit of work that sets `app.tenant_id` per transaction",
      "`apps/backend/src/clinic/shared/tenancy.py` (`TenantContext`, `Actor`, ContextVar, `current_tenant()`) and "
      "`apps/backend/src/clinic/shared/db/` (`UnitOfWork` whose first statement is `select set_config('app.tenant_id', :t, true), "
      "set_config('app.actor', ...), set_config('app.request_id', ...)`, `DbRouter` with the pooled engine), as in backend LLD 6.3-6.4. A "
      "query without context makes `clinic.current_tenant_id()` raise SQLSTATE 42501 (data LLD 2.4), so the database raises an error "
      "instead of returning rows and rejects writes; the code path's `MissingTenantContext` and that error are rendered as 500 "
      "problem+json with code `TENANT_CONTEXT_MISSING` and no data, logged with the route. Done when: P2-S02-AC2 and AC3 pass.",
      8, acs=[2, 3], deps=["P2-S01-T01"]),
    t("BE", "Route every Phase 1 database path through the unit of work with tenant 1's context (code release N0)",
      "Change `apps/backend/src/clinic/api/routes_*.py`, `bot/`, `services/*.py`, `conversation/`, `scripts/seed.py` and "
      "`scripts/create_admin.py` to open a `UnitOfWork` with tenant 1's context until sessions and channel routes carry the tenant "
      "(data LLD 4.5, release N0); log `tenant_context_missing` with the route whenever a connection is used without context, which "
      "gate G2 counts. Done when: the Phase 1 suite passes and no `tenant_context_missing` event appears in a full run (P2-S02-AC3).",
      8, acs=[3], deps=["T01"]),
    t("DB", "Keep tenant context transaction-local on pooled connections",
      "In `shared/db/`: asyncpg statement cache off behind the transaction pooler (`DB_STATEMENT_CACHE_SIZE=0`), context only through "
      "`set_config(..., true)`, and a unit test that fails on any session-level `SET` or `set_config(..., false)` outside the "
      "checkpointer wrapper (data LLD 2.6). Done when: interleaved tenant A and B transactions on one pooled connection each see only "
      "their own rows (P2-S02-AC2).",
      3, acs=[2], deps=["T01"]),
    t("BE", "Take the tenant only from the session's active membership and ignore client-supplied tenant ids",
      "In `apps/backend/src/clinic/identity/api/deps.py`, build the staff `TenantContext` from the `platform.staff_sessions` row's active "
      "tenant and membership; an `X-Tenant-Id` header or any body field naming a tenant is ignored and records security event "
      "`tenant_override_attempt` with route and IP. Done when: P2-S02-AC1 passes.",
      4, acs=[1], deps=["T01", "P3-S01-T04"]),
    t("BE", "Switch the active tenant with a new session context, a new CSRF token and an audit row",
      "`POST /api/v1/auth/session/tenant` (backend LLD 7.3): checks an active membership in the target tenant, rotates the session token "
      "(new `clinic_session` cookie and new CSRF token), and writes audit `session.tenant_switched`. Done when: P2-S02-AC4 passes.",
      4, acs=[4], deps=["T04"]),
    t("BE", "Carry `tenant_id` and `request_id` on every log line and span",
      "In `apps/backend/src/clinic/observability.py` (moving to `shared/observability.py`): bind `tenant_id` from the `TenantContext` "
      "into structlog contextvars next to the existing `request_id` (`observability.py:21, :62-68`) and set the same attributes on the "
      "current OpenTelemetry span. Done when: every log line and span for a request carries both (P2-S02-AC5, NFR-OBS-1).",
      3, acs=[5], deps=["T01"]),
    t("FE", "Add the tenant switcher to the staff console",
      "In `apps/web` (frontend LLD 12.8): tenant switcher in the header and `/select-tenant` for users with several memberships, calling "
      "`POST /api/v1/auth/session/tenant`, then clearing the whole TanStack Query cache and reloading so no tenant A data stays on screen "
      "under tenant B. Done when: switching works from the console and a Vitest test asserts the cache is cleared (P2-S02-AC4).",
      4, acs=[4], deps=["T05"]),
    t("SEC", "Review tenant resolution and fail-closed context handling",
      "Verifies CTL-17 (tenant context fails closed), CTL-09 (server-side sessions) and CTL-15 (authorization). Confirms no code path "
      "builds a `TenantContext` from request input and that the override event fires. Done when: findings closed (P2-S02-AC1, AC3).",
      3, acs=[1, 3], deps=["T04"]),
    t("DOC", "Document the tenant switch endpoint and the missing-context error",
      "Add `POST /api/v1/auth/session/tenant` and problem code `TENANT_CONTEXT_MISSING` to `docs/api/staff-api.md`, including that any "
      "client-supplied tenant id is ignored. Done when: matches the OpenAPI document (P2-S02-AC1, AC3, AC4).",
      1, acs=[1, 3, 4], deps=["T05"], agent=BE_AGENT),
    qa("Automate the session-tenant acceptance tests",
       "`apps/backend/tests/integration/test_tenant_context.py` on Postgres with forced RLS: header and body naming tenant B are ignored, "
       "the transaction runs as A and `tenant_override_attempt` is logged (AC1); interleaved A and B requests over a single pooled "
       "connection see only their own rows and `app.tenant_id` is empty after commit (AC2); a read without context raises SQLSTATE 42501 "
       "instead of returning rows, a write is rejected, and the API answers 500 `TENANT_CONTEXT_MISSING` with no data (AC3); tenant switch rotates the cookie and CSRF "
       "token and writes `session.tenant_switched` (AC4, plus a Playwright check in `apps/web/tests/e2e/tenant-switch.spec.ts`); log and "
       "span capture asserts `tenant_id` and `request_id` (AC5). Done when: all pass in CI.",
       8, deps=["T06", "T07", "T08", "P2-S04-T05"]),
)

story(
    "P2-S03",
    t("DB", "Add route-change approval to `channel_routes` and create `unrouted_webhooks`",
      "Platform revision (after `p001`): approval columns on `platform.channel_routes` (pending change, requested by, approved by a second "
      "operator, effective time) and `platform.unrouted_webhooks` (provider, routing key, event ID only; nothing about the sender, "
      "data LLD DATA-A-11; LLD places it in `p004`, needed in R0 here). Done when: the tables support P2-S03-AC2 and AC6.",
      4, acs=[2, 6], deps=["P2-S01-T01"]),
    t("BE", "Resolve the tenant from the receiving channel identity before any tenant table is read",
      "`apps/backend/src/clinic/channels/app/routing.py`: `resolve_channel(kind, external_key)` through "
      "`platform.resolve_channel_route` (ids and status only, cached at most 60 s) for WhatsApp phone number ID, Telegram bot, SMS "
      "sender ID and web-widget key; the gateway opens its unit of work with that tenant. No route: answer 200, record one "
      "`unrouted_webhooks` row with no body or sender data, increment `unrouted_messages`, alert above 10 in 5 minutes. Done when: "
      "P2-S03-AC1 and AC2 pass.",
      6, acs=[1, 2], deps=["T01", "P2-S02-T01"]),
    t("BE", "Carry `tenant_id` on every queued job and reject messages without it",
      "`apps/backend/src/clinic/shared/messaging/envelope.py` and `consumer.py`: every SQS message carries a `tenant_id` attribute copied "
      "from `outbox_events.tenant_id`; the consumer base opens one unit of work per job with that tenant; a message without the "
      "attribute is not passed to its handler, goes to the DLQ with reason `missing_tenant` and raises an alert. Done when: P2-S03-AC4 "
      "and AC5 pass.",
      6, acs=[4, 5], deps=["P2-S02-T01"]),
    t("BE", "Build assistant tool context from the channel tenant only",
      "In the agent tool layer (`apps/backend/src/clinic/agent/tools.py`, moving to `assistant/tools/`): `ToolContext` takes tenant and "
      "branch only from the inbound message's `TenantContext`; no tool parameter or model output can name a tenant; every tool query "
      "runs in that tenant's unit of work. Done when: a patient message naming another hospital leaves the tenant unchanged and tools "
      "return only that tenant's data (P2-S03-AC3).",
      3, acs=[3], deps=["T02"]),
    t("BE", "Require a second operator's approval for channel-route changes and apply them within 60 s",
      "Ops endpoints `POST /api/ops/v1/tenants/{tenant_id}/channel-routes` and `POST .../channel-routes/{route_id}/approve` (not yet in "
      "backend LLD 7.5): the requester cannot approve; the approved change becomes active and route caches expire within 60 s; audit "
      "`channel_route.changed` in `platform.platform_audit_log` with before and after values. Done when: P2-S03-AC6 passes.",
      6, acs=[6], deps=["T01", "P2-S01-T02"]),
    t("SEC", "Review channel binding and job tenant handling",
      "Verifies CTL-30 (channel and facility binding to a tenant), CTL-17 (tenant context fails closed) and CTL-48 (code-injected "
      "identity for tools); includes a prompt-injection review of the tool context. Done when: findings closed (P2-S03-AC1, AC3, AC4).",
      3, acs=[1, 3, 4], deps=["T03", "T04"]),
    t("DOC", "Document channel-route endpoints and the unrouted-message alert",
      "Add the channel-route request and approval endpoints to `docs/api/ops-api.md` and a runbook entry for the `unrouted_messages` "
      "alert (how to find the misconfigured route without any sender data). Done when: reviewed (P2-S03-AC2, AC6).",
      2, acs=[2, 6], deps=["T05"], agent=BE_AGENT),
    qa("Automate the channel and job tenant acceptance tests",
       "`apps/backend/tests/integration/test_channel_tenancy.py` with RLS on: a webhook for phone number ID `1234567890` produces an inbox "
       "row and job with tenant A before any tenant read (query spy) (AC1); an unknown identity gets 200, no sender data, the metric and "
       "the alert above 10 in 5 minutes (AC2); with a scripted model double, the 'I am from Sunrise Hospital' message keeps tenant A and "
       "tools return only A's rows (AC3); an SQS message without `tenant_id` reaches the DLQ with `missing_tenant` and an alert (AC4); a "
       "worker handling B after A sees only B's rows (AC5); a route change needs a second operator, applies within 60 s and is audited "
       "with before and after (AC6). Done when: all pass.",
       8, deps=["T05", "T06", "P4-S04-T02"]),
)

story(
    "P2-S05",
    t("DB", "Write revision 0004: tenant 1 from `clinic_settings`, `tenant_id` on every table, fingerprint guard",
      "`apps/backend/migrations/tenant/versions/0004_tenant_foundation.py` (data LLD 4.3): fingerprint the 15 Phase 1 tables with the "
      "helper from P1-S08; create `organisations` (tenant 1 row from `clinic_settings`: name, kind) and `tenant_counters` (seeded from "
      "`appointment_ref_seq`), the `clinic.current_tenant_id()` helper and the kernel tables born final (`outbox_events`, "
      "`idempotency_keys`, `webhook_inbox`, `consumed_events`, `scheduled_jobs`, `dead_letters`); add `tenant_id` with the constant "
      "tenant-1 default to the 15 tables and `version` to the 8 mutable ones (data LLD 1.7; no `CHECK (version >= 1)` on Phase 1 "
      "tables), both metadata-only with no UPDATE, so `audit_log`'s append-only trigger is untouched; "
      "fingerprint again and roll back unless counts and hashes are unchanged and no row has another tenant; print the JSON report. "
      "Working downgrade (rule M-12). Done when: P2-S05-AC1 and AC2 hold on a copy of the Phase 1 database.",
      8, acs=[1, 2], deps=["P1-S08-T03", "P2-S01-T01"]),
    t("DB", "Make backfills resumable and keep reads serving during the run",
      "Set `transaction_per_migration=True` in `apps/backend/migrations/env.py` (rule M-2) so an interrupted run resumes from the failed "
      "revision, and add `apps/backend/migrations/tenant/batching.py`: keyset batches of 5,000 rows by primary key with an `IS NULL` or "
      "`NOT EXISTS` guard, one commit per batch, progress logged as counts, for the backfills whose values differ per row (0012, 0013). "
      "`tenant_id` itself needs no batches: the constant default of revision 0004 gives every existing row tenant 1's ID with no row "
      "rewrite (data LLD 4.3). Done when: a re-run of 0004 after an interruption leaves every row on tenant 1 with no rewrite, a killed "
      "and re-run per-row backfill has no duplicate or skipped rows, and reads continue throughout (P2-S05-AC3).",
      4, acs=[3], deps=["T01"]),
    t("DB", "Prove the rollback restores schema and data and that Phase 1 still starts",
      "`apps/backend/scripts/rollback_proof.py` (data LLD 4.3): fingerprint F0 at 0003, upgrade to 0006, F1, downgrade to 0003, F2; "
      "assert F0 = F1 = F2 per table; start the Phase 1 application version and check `/readyz`. Done when: P2-S05-AC5 holds on a "
      "staging copy and the report is stored with the migration run.",
      4, acs=[5], deps=["T01", "P2-S04-T03"]),
    t("OPS", "Compare the Phase 1 suite and the 38-scenario eval with a same-day baseline",
      "Pipeline step in `.github/workflows/deploy.yml` (staging): before the R0.1 migration run the Phase 1 backend suite and the "
      "38-scenario eval (`apps/backend/tests/integration/test_agent_eval.py`) to record a baseline, rerun both after the backfill, "
      "fail on any new failure, and store the fingerprint report and both results with the migration run. Done when: P2-S05-AC2 and AC4 "
      "are evidenced by the stored artifacts.",
      4, acs=[2, 4], deps=["T01", "P1-S06-T03"]),
    t("SEC", "Review the backfill for isolation and personal data in reports",
      "Verifies CTL-16 (FORCE RLS with a non-owner role), CTL-17 (context fails closed) and CTL-23 (no personal data in database "
      "metadata or logs): the tenant-1 constant default ends at revision 0009, and reports contain counts and hashes only. Done when: "
      "findings closed (P2-S05-AC1, AC2).",
      2, acs=[1, 2], deps=["T01"]),
    t("DOC", "Write the tenancy migration runbook for releases R0.1 to R0.3",
      "`docs/operations/runbooks/tenancy-migration.md`: steps, gates G1-G3 and rollback for each release step from data LLD 4.2, how to "
      "read the fingerprint report and when a downgrade is refused. Done when: used in the staging rehearsal (P2-S05-AC5).",
      2, acs=[5], deps=["T03"], agent=DB_AGENT),
    qa("Automate the tenant-1 backfill acceptance tests",
       "Extend `apps/backend/tests/integration/test_migrations.py`: seed Phase 1 data at 0003 (`scripts/seed.py --target test`), upgrade "
       "to 0004 and assert tenant 1's `organisations` row matches `clinic_settings` and every row has tenant 1 (AC1); fingerprints equal "
       "and the report is emitted (AC2); interrupt revision 0004, rerun it and assert every row carries tenant 1 with no row rewritten "
       "(`xmin` unchanged), then kill a per-row backfill on the batch helper after three batches, rerun, and compare counts, all with "
       "concurrent reads succeeding (AC3); check the stored baseline comparison from the staging run (AC4); downgrade restores fingerprints and the Phase "
       "1 version passes `/readyz` (AC5). Done when: all pass.",
       8, deps=["T02", "T03", "T04"]),
)

story(
    "P2-S04",
    t("BE", "Recognise old and new constraint names before keys change (rule M-10)",
      "`apps/backend/src/clinic/services/booking.py:31` (`DOUBLE_BOOKING_CONSTRAINTS`) and `services/admin.py:340, :490` map both the "
      "Phase 1 names and the per-tenant names to 'slot taken' and 'already used'; the explicit `WHERE tenant_id = :tenant` is added "
      "to every ORM query centrally by the unit of work's filter (`shared/db/tenant_filter.py`, release N0; data LLD 2.8, backend "
      "LLD 6.4), not per repository. Ships one release before revision 0005. Done when: duplicates under either name return "
      "409, never 500 (P2-S04-AC3, AC4).",
      4, acs=[3, 4], deps=["P2-S02-T02"]),
    t("DB", "Write revision 0005: tenant keys, NOT NULL and per-tenant natural keys",
      "`0005_tenant_keys.py` (data LLD 4.3-4.4): `uq_<table>_tenant_id_id` built concurrently and attached; `tenant_id` NOT NULL by the "
      "CHECK route; per-tenant keys for `patients.phone`, `patients.telegram_user_id`, `appointments.ref`, `clinic_info.topic` and "
      "lower(`staff_users.username`). Phone and Telegram uniqueness on `patients` is per tenant only until the family model: E06's "
      "revision 0013 puts it on `account_holders` (per tenant and record group, on the phone blind index) and contract 0027 drops "
      "`ux_patients_tenant_phone` so family members can share a number (data LLD 4.4). Also rebuild the double-booking guard "
      "`ux_appt_doctor_start_booked` with `tenant_id` leading, same name and `status = 'booked'` predicate, so P2-S04-AC4 holds in R0; "
      "revision 0018 (R1) later replaces it with `ux_appointments_slot_active` over every slot-occupying status (data LLD 4.7). Also "
      "give two kernel tables of revision 0004 what it left out (data LLD 3.17): `uq_scheduled_jobs_tenant_id_id (tenant_id, id)` "
      "(rule M-11), built concurrently and attached, and `ix_consumed_events_tenant_id_consumed_at (tenant_id, consumed_at)`, built "
      "concurrently, the tenant-leading index the lint of T06 requires. Done when: P2-S04-AC3 (per-tenant keys) and AC4 hold.",
      8, acs=[3, 4], deps=["T01", "P2-S05-T01"]),
    t("DB", "Write revision 0006: composite tenant foreign keys and root keys to `organisations`",
      "`0006_tenant_fks.py`: the 18 Phase 1 foreign keys replaced by composite `(tenant_id, <column>)` keys (added NOT VALID, validated, "
      "renamed to the old names), root tables referencing `organisations (tenant_id)`; working downgrade. Revision 0004 creates "
      "tenant 1's `organisations` row and `appointment` counter only where Phase 1 data already exists, so `scripts/seed.py` inserts "
      "both when they are missing (a database migrated from empty and then seeded: dev, CI, the `_test` schemas); without them the "
      "seed fails on the new root keys (data LLD 4.3). Done when: the catalog test finds every foreign key to a tenant table includes "
      "`tenant_id` (P2-S04-AC1) and `scripts/seed.py --target test` succeeds on a database built from empty.",
      6, acs=[1], deps=["T02"]),
    t("DB", "Add the Phase 2 database roles and revision 0007 tenant policies",
      "`infrastructure/db/bootstrap_phase2.sql` (data LLD 2.3: `clinic_gateway`, `clinic_agent_state`, `clinic_analytics_ro`, "
      "`clinic_platform_ops`, `clinic_maintenance`, all `NOBYPASSRLS`, with their timeouts and `log_statement = 'none'`, and login passwords generated by `scripts/db_role_passwords.py` as for `clinic_app` (the gateway refuses to start without `DB_GATEWAY_PASSWORD`, P1-S03-T02); USAGE on "
      "schema `clinic` for `clinic_gateway`, `clinic_agent_state` and `clinic_maintenance`, and on `clinic_test` for their test "
      "twins, which the current file does not grant) and revision `0007_tenant_policies.py` creating policy `tenant_isolation` "
      "(template T1: `USING` and `WITH CHECK tenant_id = (select clinic.current_tenant_id())`) beside the Phase 1 `app_access` policy. "
      "0007 also covers the roles that did not exist at revision 0004 (`0004_tenant_foundation.py:404-419`): EXECUTE on "
      "`clinic.current_tenant_id()` for `clinic_agent_state` and `clinic_analytics_ro`, the eight `tenant_isolation` policies of 0004 "
      "widened to the full T1 role list, and `clinic_maintenance` given the DML of `clinic_app` (default privileges for "
      "`clinic_migrator`'s tables and grants on the existing ones; data LLD 2.3-2.5, 4.5). `clinic_app` keeps DML-only grants and "
      "owns nothing (`0001_baseline.py:355-363`). The `tenant_directory` migrator read policy is created in 0006, not here. From the "
      "security reviews of 0004-0006: the runtime roles keep only the `organisations` and `tenant_counters` privileges data LLD 2.3 "
      "lists (no DELETE on either; no INSERT on `organisations`), tenant 1's organisation row is seeded through `clinic_maintenance`, "
      "and the role-ownership test covers every runtime role, not only `clinic_app`. Done when: P2-S04-AC1 policy shape and AC2 role "
      "checks hold.",
      6, acs=[1, 2], deps=["T03"]),
    t("DB", "Write revisions 0008 and 0009: drop permissive policies and force RLS",
      "`0008` drops `app_access` (switch); `0009` sets `FORCE ROW LEVEL SECURITY` on every `clinic` table and `tenant_id` default "
      "`clinic.current_tenant_id()` on the 15 Phase 1 tables. Both downgrades restore the Phase 1 policies and constraints without losing "
      "rows and refuse when the cluster holds more than one tenant (rule M-12); `audit_log` keeps its append-only trigger. Done when: "
      "P2-S04-AC1 holds and the downgrade on a staging copy restores Phase 1 behaviour (P2-S04-AC6).",
      6, acs=[1, 6], deps=["T04", "P2-S02-T02"]),
    t("DB", "Build the tenancy schema and index lint used by CI",
      "`apps/backend/scripts/lint_tenancy.py` run in CI after migrations (data LLD 2.8 catalog test): every `clinic` and `analytics` "
      "table has `tenant_id uuid NOT NULL`, RLS enabled and forced, `tenant_isolation` with the template expression for USING and WITH "
      "CHECK, and an index whose first column is `tenant_id`; `clinic_app` has `NOBYPASSRLS`, owns nothing and has DML-only grants; "
      "definer functions set `search_path = ''`; the T6 exception list matches. Output names each failing table. Done when: P2-S04-AC1, "
      "AC2 and AC4 are enforced in CI.",
      6, acs=[1, 2, 4], deps=["T05"]),
    t("DB", "Replay the Phase 1 query set to compare latency with the new policies",
      "`apps/backend/scripts/query_replay.py`: replays the Phase 1 query set (captured from the integration suite and the API "
      "harness) against a staging copy with 10 times tenant 1's rows before and after 0009, reporting p95 per query and `EXPLAIN` plans "
      "for the hottest queries (index scans with the tenant predicate). Done when: p95 is no more than 10% slower than the Phase 1 "
      "baseline (Proposed) and NFR-PERF-1 holds (P2-S04-AC5).",
      4, acs=[5], deps=["T05"]),
    t("SEC", "Review row-level security, roles and definer functions",
      "Verifies CTL-16 (FORCE RLS with a non-owner application role), CTL-17 (tenant context fails closed) and CTL-23 (parameterised "
      "SQL). Reviews every policy expression, the T6 exceptions and grants of the new roles. Done when: findings closed (P2-S04-AC1, "
      "AC2).",
      3, acs=[1, 2], deps=["T06"]),
    qa("Automate the tenant column and RLS acceptance tests",
       "`apps/backend/tests/integration/test_rls_catalog.py` and `test_migrations.py`: lint passes on the migrated schema and fails on a "
       "fixture table missing a policy (AC1); role attribute, ownership and grant checks (AC2); two tenants can each hold the same phone, "
       "Telegram id, reference, topic and user name (AC3, R0 part); a second AC3 test asserts that after revisions 0013 and 0027 (E06, "
       "R1) uniqueness holds on `account_holders` and two family members can share a phone, and is skipped with that reason until those "
       "revisions exist (AC3, family-model part); index lint including the tenant-leading double-booking guard (AC4); query "
       "replay report within 10% (AC5); downgrade of 0009-0005 on a staging copy restores Phase 1 policies and constraints with equal "
       "fingerprints, and refuses with two tenants (AC6). Done when: all pass.",
       8, deps=["T06", "T07", "T08", "T10"]),
    t("BE", "Allocate appointment references per tenant: tenant 1 from the Phase 1 sequence, other tenants from `tenant_counters`",
      "Data LLD 4.3 (reference numbers during the switch) and 4.2 (row R0.1): one allocation function in the shared kernel "
      "(`apps/backend/src/clinic/shared/db/counters.py`; `tenant_counters` belongs to the shared context, data LLD 3.4) used by every "
      "path that inserts `appointments` (`services/booking.py:240` book, `:430` reschedule, `scripts/seed.py:218`), so no insert relies "
      "on the column default. Tenant 1 keeps drawing `format_appointment_ref(nextval('appointment_ref_seq'))`, the same source as the "
      "Phase 1 default, so the previous release and this one never issue the same number; every other tenant takes `UPDATE "
      "tenant_counters SET next_value = next_value + 1 WHERE tenant_id = :tenant AND counter = 'appointment' RETURNING prefix, "
      "next_value - 1` inside the booking transaction and formats it like Phase 1 (prefix, hyphen, at least six digits). A missing "
      "counter row fails the booking and is never inserted here (onboarding creates it, E05-S01-T02); `ux_appointments_tenant_ref` "
      "(revision 0005) stays the backstop. Needed before the onboarding service may create a second tenant (gate G3, data LLD 4.2). "
      "Done when: P2-S04-AC3 holds for references in `apps/backend/tests/integration/test_appointment_refs.py`: a second tenant's first "
      "booking gets `APT-000001` while tenant 1 continues its Phase 1 series, and 20 concurrent bookings in each tenant get distinct "
      "numbers with no gap in the second tenant's series.",
      6, acs=[3], deps=["T02", "P2-S05-T01", "P2-S02-T02"]),
    t("BE", "Prepare the release before contract 0029: no insert uses the reference default and no code uses `clinic_settings.id`",
      "The release that precedes contract 0029 (data LLD 4.6 row 0029: it runs after every Phase 1 path uses the counters; rule M-1: a "
      "contract removes only what no running code uses). Remove the `server_default` of `Appointment.ref` "
      "(`apps/backend/src/clinic/db/models.py:224`) so every insert takes its number from the allocator of T10; key the `ClinicSettings` "
      "model by `tenant_id` (revision 0011, P2-S06-T01), replace the id-1 reads and writes (`services/admin.py:366, :373`, "
      "`services/clinic_settings.py:56`, `scripts/seed.py:124-125`) and drop `id` from the model. Open point for the solution "
      "architect before this task starts: data LLD 4.3 and 4.6 say that 0029 re-seeds tenant 1's counter and switches tenant 1 to it, "
      "but not how the running release follows that switch without issuing a number twice or failing once the sequence is gone; the "
      "chosen mechanism goes into data LLD 4.3 and is built here. Done when: the backend suite passes against the current schema and "
      "against a test schema without the `appointments.ref` default, `appointment_ref_seq`, `format_appointment_ref` and "
      "`clinic_settings.id` (P2-S04-AC6: the contract step waits for this release).",
      4, acs=[3, 6], deps=["T10", "P2-S06-T01", "P2-S06-T02", "P2-S06-T03"]),
    t("DB", "Write contract revision 0029: tenant 1 onto its counter, then drop the reference sequence and `clinic_settings.id`",
      "Tenant revision `0029` with `PHASE = \"contract\"` (data LLD 4.3, 4.6 row 0029; Phase D in 4.2): after the pre-contract logical "
      "dump of `tenant_counters`, `appointments` and `clinic_settings` to S3 (rule M-12), re-seed tenant 1's `appointment` counter "
      "(insert the row when it is missing: a database that was empty at 0004 and seeded later has none) from the next value of `appointment_ref_seq` (as revision 0004 did) and switch tenant 1 to it by the mechanism T11 fixed; drop "
      "the `appointments.ref` default, `appointment_ref_seq` and `format_appointment_ref`; drop `clinic_settings.id`. The migration "
      "gate (P1-S06-T03) holds it until the release of T11 has run for 7 days. Downgrade restores structure: the sequence re-created "
      "at the counter's value, the function, the default and the `id` column (rule M-12; values come from the dump). Done when: "
      "P2-S04-AC6 holds for this contract and `apps/backend/tests/integration/test_migrations.py` proves the round trip: after the "
      "upgrade tenant 1's next booking continues its series with no number reused, and after the downgrade the restored default "
      "issues the next number.",
      4, acs=[3, 6], deps=["T11", "P2-S06-T01"]),
)
