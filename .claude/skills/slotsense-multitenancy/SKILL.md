---
name: slotsense-multitenancy
description: Non-negotiable tenant-isolation rules for SlotSense AI (pooled multi-tenancy, ADR-204/205) - tenant_id on every tenant table, FORCE row-level security, non-owner runtime roles without BYPASSRLS, set_config('app.tenant_id', ..., true) per transaction read by clinic.current_tenant_id() that fails closed, tenant resolved only from session, channel identity or job payload, tenant-scoped caches, queues, S3 keys, vectors, checkpoints, logs and metrics, plan entitlements and quotas, and the cross-tenant test pattern. Use for ANY change that stores, reads, caches, queues, files, searches, logs or meters data, and for every review.
when_to_use: '"tenant", "multi-tenant", "RLS", "row level security", "tenant_id", "isolation", "cross-tenant", "entitlement", "plan limit", "quota", "feature switch", "per-tenant setting", "noisy neighbour", "dedicated database"'
---

# Tenant isolation for SlotSense AI

A tenant is a hospital or a hospital chain (with branches). Patient data of one tenant must never be
readable, writable, searchable or inferable by another tenant, by any route: API, queue, cache, file,
vector search, AI context, log, metric or export. Tenant isolation is the top security risk of the
product (OWASP A01:2025 Broken Access Control; API1, API3, API5:2023).

## Where Phase 1 starts from (verified)

- Three least-privilege roles, none with BYPASSRLS: `clinic_migrator` owns the tables; `clinic_app` and
  `clinic_test_app` get DML only (`infrastructure/db/bootstrap.sql:9-30`; default privileges in
  `apps/backend/migrations/versions/0001_baseline.py`).
- RLS is ENABLED on every table but the policy is `app_access ... USING (true) WITH CHECK (true)`
  (`0001_baseline.py:370-374`, `0003_login_failures.py:47-50`), and no table is FORCED: there is no tenant
  yet. Phase 2 (P2) adds `tenant_id`, replaces these policies with tenant predicates, adds FORCE, and
  backfills the Phase 1 clinic as tenant 1 (LLD sections 2.5 and 4).

## The rules

1. **`tenant_id uuid not null` on every tenant table**, the first column of every index and unique
   constraint on that table, and part of every foreign key to another tenant table
   (`FOREIGN KEY (tenant_id, patient_id) REFERENCES patients (tenant_id, id)`), so a row can never point
   into another tenant. Platform-wide tables live in the `platform` schema and hold no patient data.
2. **RLS ENABLED and FORCED** on every tenant table, with a policy that compares `tenant_id` to the
   transaction's tenant setting in both `USING` and `WITH CHECK`. Template and the role model in
   [references/tenant-context-and-rls.md](references/tenant-context-and-rls.md).
3. **Runtime roles own nothing and have no BYPASSRLS.** `clinic_migrator` owns the tables and is bound by
   FORCE; `clinic_app`, `clinic_gateway`, `clinic_agent_state`, `clinic_analytics_ro`,
   `clinic_platform_ops` and `clinic_maintenance` each get only the grants their process needs (LLD 2.3).
   No code path, job, script or operator tool runs tenant queries as `postgres`, a superuser or a
   BYPASSRLS role.
4. **Tenant context per transaction.** The unit of work's first statement is
   `select set_config('app.tenant_id', :tenant_id, true), set_config('app.actor', :actor, true),
   set_config('app.request_id', :request_id, true)` with bound parameters (the transaction-local form of
   `SET LOCAL`, LLD 2.4 and 6.4). Policies read it through `clinic.current_tenant_id()`, which **raises
   SQLSTATE 42501** when the setting is missing or empty, so a forgotten context is a loud error, never a
   silent empty page or a leak. Never use the session-level form on a pooled connection; the one
   documented exception is the LangGraph checkpointer (see the reference).
5. **Tenant resolved only from a trusted source:** the staff session (membership chosen at sign-in),
   the verified channel identity (the business WhatsApp number, the Telegram bot, the patient app's
   domain), the provider account of a verified webhook, or the job payload written by our own code.
   Never from a request body, query string, client header, Cognito attribute, URL a user typed, or model
   output. Resolution rules per entry point are in
   [references/tenant-context-and-rls.md](references/tenant-context-and-rls.md#resolving-the-tenant).
6. **Everything else is tenant-scoped too:** cache keys, queue messages, S3 keys, vector queries, LangGraph
   checkpoints, Langfuse traces, logs, metrics, rate limits, outbound webhooks, exports and document
   renders. Patterns in [references/tenant-scoped-resources.md](references/tenant-scoped-resources.md).
7. **Object-level authorization on top of RLS.** RLS stops cross-tenant access; the application service
   still checks permission plus branch and department scope for the object. An object of another tenant
   **and** an object outside the caller's branch or department scope inside the same tenant both answer
   404, so existence is never revealed (backlog `P2-S10-AC2`, `P2-S06-AC4`, `P3-S05-AC2`, `P3-S06-AC4`,
   `E01-S04-AC7`, `E13-S02-AC6`, `E19-S05-AC5`; LLD 7.2 agrees). A role that lacks the permission for the
   action answers 403 `forbidden` (`P3-S05-AC3`, `P3-S05-AC4`).
8. **Entitlements and quotas in the service layer** (ADR-227): plan -> features -> limits, checked before
   the work, mirrored (not enforced) in the UI, metered per tenant. Details in
   [references/entitlements-and-quotas.md](references/entitlements-and-quotas.md).
9. **Same code for pooled and dedicated tenants** (ADR-205): the tenant catalog routes a tenant to its
   database; no `if tenant == ...` branches anywhere.
10. **Per-tenant configuration, never per-customer code.** Settings live in tenant (and branch override)
    rows, validated by schema.

## Tests you must write

Every new read or write path gets a cross-tenant test with two tenants (A and B): A cannot read, list,
search, update, delete or reference B's objects through the API, the service, the repository, SQL under
the app role, the queue consumer, the cache, S3 presigning or vector search; and a statement without a
tenant context fails with SQLSTATE 42501. This is `NFR-SEC-6`
(`SlotSense-AI-Phase-2-Product-Backlog.html#NFR-SEC-6`: 0 cross-tenant reads or writes, CI fails on any
leak). Pattern and pytest sketch in [references/isolation-tests.md](references/isolation-tests.md).
Integration tests run against Postgres with RLS on, as the app role, never as the migrator.

## Review checklist

- [ ] New tables: `tenant_id uuid NOT NULL DEFAULT clinic.current_tenant_id()`, `UNIQUE (tenant_id, id)`,
      composite tenant FKs, ENABLE + FORCE RLS, the LLD 2.5 template named in the table spec, indexes and
      unique constraints leading with `tenant_id`; the CI catalog test passes.
- [ ] Every DB access goes through the unit of work that sets `app.tenant_id`; no raw engine use.
- [ ] The tenant comes from a trusted source (rule 5); nothing reads a tenant id from user input.
- [ ] Caches, messages, S3 keys, vectors, checkpoints, logs and metrics carry the tenant.
- [ ] Entitlement and quota checked; metering event emitted; rate limit is per tenant.
- [ ] Human-visible reference numbers are per tenant (no global sequence that leaks volume).
- [ ] Cross-tenant tests exist and pass; a no-tenant test exists.
- [ ] Platform-operator access, if any, is just-in-time, audited and visible to the tenant (ADR-225).

## Anti-patterns (reject in review)

- Filtering by `tenant_id` only in application code, with RLS off "for speed".
- A "system" or "admin" database role with BYPASSRLS used by workers, analytics or the ops console
  (operators reach a tenant only through an approved grant and the normal tenant path, LLD 2.4).
- `SET app.tenant_id` (session level), or formatting the tenant id into the SQL string.
- Reading the tenant from `X-Tenant-ID`, a body field, a JWT custom claim, or a subdomain without a
  verified mapping.
- Global caches keyed by entity id alone; SQS messages without `tenant_id`; S3 keys without the tenant
  prefix; vector searches without a tenant filter.
- Global sequences for visible numbers (Phase 1 `appointment_ref_seq`, `0001_baseline.py:42-46`, is
  global: it becomes per-tenant counters in `tenant_counters` before a second tenant exists, LLD 1.2).
- Per-tenant `if` branches, per-tenant forks of code, or per-tenant schemas created by hand.
- Logging tenant data (names, phones, clinical text) to "debug" an isolation issue.
