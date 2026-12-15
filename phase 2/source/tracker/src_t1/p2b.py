"""P2 Multi-tenancy core: stories S06-S11."""

from common import BE_AGENT, DB_AGENT, OPS_AGENT, SEC_AGENT, UI, qa, story, t

story(
    "P2-S06",
    t("DB", "Create `branch_settings`, re-key `clinic_settings` to the tenant and add bounds checks in revision 0011",
      "The settings part of revision 0011 (data LLD 4.6; `branches` comes from E01-S01-T01 in the same revision): create `branch_settings` "
      "and move the `clinic_settings` key to `tenant_id` (unique index built concurrently, `pk_clinic_settings` replaced USING INDEX, "
      "`ck_clinic_settings_single_row` dropped, counts equal before and after); override columns are "
      "nullable (NULL means inherit the tenant value), CHECK constraints for cut-off 0-1,440 minutes and booking window 1-365 days "
      "(Proposed bounds) on both tables, index leading with `(tenant_id, branch_id)`, RLS template T1. Done when: out-of-range values "
      "are refused by the database as a second lock behind the API (P2-S06-AC3) and the cross-tenant fixture sees no other tenant's "
      "rows (P2-S06-AC4).",
      6, acs=[3, 4], deps=["E01-S01-T01"]),
    t("BE", "Resolve effective settings per branch with a 30-second cache invalidated on change",
      "`apps/backend/src/clinic/platform/app/tenant_settings.py`: `effective_settings(branch_id)` merges `clinic_settings` and "
      "`branch_settings` and returns each value with its source (`tenant` or `branch`); the cache from `services/clinic_settings.py:35-48` "
      "is keyed by tenant and branch, TTL 30 s, and dropped on `tenant.settings_changed`; the booking service reads the effective "
      "cut-off. Done when: Whitefield uses 120 then 60 minutes while other branches keep 120 (P2-S06-AC1) and every process sees a change "
      "within 30 s (P2-S06-AC5).",
      6, acs=[1, 5], deps=["T01", "P2-S04-T05"]),
    t("BE", "Expose tenant and branch settings endpoints with validation, scope and audit",
      "`GET`/`PATCH /api/v1/tenant/settings` and `GET`/`PATCH /api/v1/branches/{branch_id}/settings` (backend LLD 7.3; Phase 1 "
      "`/settings` kept as an alias) with ETag and If-Match; setting a field to null removes the override ('Reset to hospital default'); "
      "422 `VALIDATION_ERROR` naming every invalid field and writing nothing; a branch admin outside the branch or tenant gets 404; audit "
      "`settings.changed` with before and after values and outbox `tenant.settings_changed`. Done when: P2-S06-AC2 (values and source), "
      "AC3, AC4 and AC5 pass.",
      6, acs=[2, 3, 4, 5], deps=["T02", "P3-S05-T02"]),
    t("FE", "Wire the settings data layer with ETags and field errors",
      "TanStack Query hooks in `apps/web/features/settings/` for tenant and branch settings: tenant- and branch-prefixed query keys, "
      "If-Match on PATCH, 412 'changed by someone else', mapping of 422 `errors[]` to fields (`apps/web/lib/api/field-errors.ts`). Done "
      "when: Vitest tests cover success, 422 and 412 (P2-S06-AC3).",
      3, acs=[3], deps=["T03"]),
    t("FE", "Design the settings screens showing effective value, source and reset",
      "`/settings/general` and `/settings/branches/[branchId]` (frontend LLD 12.5) using `packages/ui`: each field shows its effective "
      "value and 'Hospital default' or 'This branch', a 'Reset to hospital default' action, labels on every control, the inherited or "
      "overridden state announced to screen readers, contrast at least 4.5:1. Done when: P2-S06-AC2 and the automated part of AC6 "
      "(labels, keyboard, contrast, axe) pass in CI.",
      6, acs=[2, 6], deps=["T04"], agent=UI),
    t("SEC", "Review settings authorization and tenant isolation",
      "Verifies CTL-15 (object and property authorization) and CTL-16 (RLS): branch admins cannot reach other branches or tenants, and "
      "emergency fields cannot be emptied. Done when: findings closed (P2-S06-AC4).",
      2, acs=[4], deps=["T03"]),
    t("DOC", "Document the settings endpoints and the override rule",
      "Update `docs/api/staff-api.md` with the settings endpoints, ETag rules and problem codes, and add the inherit and override "
      "behaviour to the admin guide. Done when: matches the OpenAPI document (P2-S06-AC2, AC3).",
      2, acs=[2, 3], deps=["T03"], agent=BE_AGENT),
    qa("Automate the tenant and branch settings acceptance tests",
       "`apps/backend/tests/integration/test_settings_overrides.py` with RLS on, plus `apps/web/tests/e2e/settings.spec.ts`: Whitefield "
       "cut-off before and after the override while Koramangala keeps 120 (AC1); screen shows value and source and reset removes the "
       "override (AC2); out-of-bounds values give 422 naming each field and change nothing (AC3); Whitefield admin editing Koramangala or "
       "another tenant gets 404 (AC4); audit row with before and after and the change visible in api and worker within 30 s (AC5); labels, "
       "keyboard walk, contrast and axe in CI, plus the manual NVDA and TalkBack pass recorded for each release (AC6). Done when: all "
       "pass and the manual pass is recorded.",
       8, deps=["T05", "T06", "T07"]),
)

story(
    "P2-S07",
    t("DB", "Create the entitlement catalogue tables in R0",
      "Platform revision with `platform.features`, `platform.plans`, `platform.plan_features` and `platform.tenant_entitlements` "
      "(data LLD 3.2; the LLD places them in `p003`, R1, and this story needs them in R0) and `clinic.feature_switches` for tenant admin "
      "switches if not yet created by 0011. Seed the feature codes the runtime check uses (for example `F11` voice, `F10.regional`, "
      "`limit.branches`). Done when: the tables back P2-S07-AC1, AC3 and AC4.",
      6, acs=[1, 3, 4], deps=["P2-S01-T01"]),
    t("BE", "Build `Entitlements.require` and `limit` with a 60-second cache that fails safely",
      "`apps/backend/src/clinic/platform/app/entitlements.py` (ADR-227, backend LLD 6.11): resolves override, then pilot, then plan; "
      "cached per tenant for 60 s and dropped on `tenant.entitlements_changed`; when the database is unreachable and the cache is older "
      "than 10 minutes it fails closed for paid add-ons and open for features in every plan (compliance features are never gated). "
      "Raises 403 `FEATURE_NOT_IN_PLAN` with the feature name. Done when: P2-S07-AC1 "
      "and AC5 pass.",
      8, acs=[1, 5], deps=["T01"]),
    t("BE", "Declare an entitlement on every endpoint and enforce the branch plan limit",
      "`@endpoint(entitlement=...)` metadata in `apps/backend/src/clinic/shared/api/` with a route-table test that fails on a route "
      "without a declaration (backend LLD 6.2), and `Entitlements.limit('limit.branches')` checked in the org branch activation use "
      "case: a 4th branch on a 3-facility plan returns 409 `PLAN_LIMIT_REACHED` with reason `branches`, the limit and an upgrade-request "
      "link. One `Entitlements` per process, and the `tenant.entitlements_changed` consumer calls its `invalidate` (until then a change "
      "takes up to 60 s). Before any route enforces an entitlement, a reviewed and reversible data step creates the plans and plan features "
      "of the BRD's plan table and tenant 1's `tenant_entitlements` rows: a tenant without rows is refused every gated feature, and with "
      "no plans an outage also closes the compliance features. Done when: P2-S07-AC1 and AC4 pass, and a test proves that tenant 1 keeps "
      "every Phase 1 endpoint.",
      8, acs=[1, 4], deps=["T02", "E01-S01-T02"]),
    t("BE", "Report a feature switched off by the tenant's admin separately from 'not in plan'",
      "Entitlements returns state `off_by_admin` when the plan includes a feature but `clinic.feature_switches` (or "
      "`platform.tenant_controls.voice_enabled` for voice) turns it off; `GET /api/v1/auth/me` and `GET /api/v1/tenant` return per-feature "
      "state. The voice call entry point (E11-S01, R2) uses this state to skip the agent and follow the configured forwarding. Done when: "
      "a tenant with voice in plan but switched off reports `off_by_admin` (P2-S07-AC2).",
      4, acs=[2], deps=["T02"]),
    t("BE", "Let operations add an add-on that takes effect within 60 seconds",
      "`PUT /api/ops/v1/tenants/{tenant_id}/feature-overrides` (backend LLD 7.5, If-Match): writes `tenant_entitlements` rows with "
      "source `override`, audit `entitlement.changed` in `platform.platform_audit_log`, and `tenant.entitlements_changed` through "
      "`platform.platform_outbox_events` so caches refresh within 60 s. Done when: adding 'extra languages' makes the language selectable "
      "without a deploy and is audited (P2-S07-AC3).",
      4, acs=[3], deps=["T02", "P2-S01-T02"]),
    t("FE", "Mirror entitlements in the console with an entitlement gate",
      "Move `apps/web/components/gates.tsx` gates into `packages/ui` (or extend in place until the workspace exists) with an "
      "`EntitlementGate` fed by `/auth/me`: hides menus for features outside the plan (voice menu for the Clinic plan) and renders the "
      "`off_by_admin` state. Done when: Vitest tests cover hidden, available and switched-off states (P2-S07-AC1, AC2).",
      4, acs=[1, 2], deps=["T04"]),
    t("FE", "Design the 'Off by your admin' and plan-limit states",
      "Copy and visual state for 'Off by your admin', 'Not included in your hospital's plan' (frontend LLD 12.5 shared states) and the "
      "plan-limit message with the upgrade-request link, using `packages/ui` tokens. Done when: reviewed against the `slotsense-design` "
      "skill (P2-S07-AC2, AC4).",
      2, acs=[2, 4], deps=["T06"], agent=UI),
    t("DOC", "Document entitlement problem codes and the ops override endpoint",
      "Add `FEATURE_NOT_IN_PLAN`, `PLAN_LIMIT_REACHED` (with its `reason`) and the feature-overrides endpoint to `docs/api/staff-api.md` and "
      "`docs/api/ops-api.md`. Done when: matches OpenAPI (P2-S07-AC1, AC3, AC4).",
      2, acs=[1, 3, 4], deps=["T05"], agent=BE_AGENT),
    qa("Automate the entitlement acceptance tests",
       "`apps/backend/tests/integration/test_entitlements.py` and `apps/web/tests/e2e/entitlements.spec.ts`: Clinic-plan tenant gets 403 "
       "`FEATURE_NOT_IN_PLAN` naming the voice feature and the console hides the voice menu (AC1); Hospital-plan tenant with voice off "
       "reports `off_by_admin` and staff see 'Off by your admin' (AC2; the call-forwarding part is re-tested in E11-S01); the add-on "
       "becomes selectable within 60 s without a deploy and is audited (AC3); a 4th branch gives 409 `PLAN_LIMIT_REACHED` with reason, limit and link (AC4); with the "
       "database stopped and a cache older than 10 minutes, a paid add-on is refused and an every-plan feature allowed (AC5). Done when: "
       "all pass.",
       8, deps=["T03", "T05", "T07", "T08"]),
)

story(
    "P2-S08",
    t("OPS", "Provision ElastiCache (Valkey) per environment with an unreachability alarm",
      "`infrastructure/terraform/modules/cache/`: Valkey replication group in the private-app subnets, TLS in transit, auth token in "
      "Secrets Manager, security group allowing only the ECS services; CloudWatch alarm within 5 minutes when it is unreachable. Done "
      "when: the alarm fires in a staging failover test (P2-S08-AC4).",
      6, acs=[4], deps=["P1-S02-T03", "P1-S07-T01"]),
    t("BE", "Build per-tenant token-bucket limits with problem details and rate-limit headers",
      "`apps/backend/src/clinic/shared/ratelimit.py` (backend LLD 6.7, 7.2): Valkey token buckets keyed by class, tenant and principal, "
      "limits read from the plan through `Entitlements.limit`, class declared per route in `@endpoint`; excess requests get 429 "
      "`RATE_LIMITED` with `Retry-After` and rate-limit headers. Done when: tenant A at 80 rps against a 50 rps limit gets 429s while "
      "tenant B's p95 stays within 10% (P2-S08-AC1).",
      8, acs=[1], deps=["T01", "P2-S07-T02"]),
    t("BE", "Move the per-patient message limit from process memory to Valkey",
      "Replace the in-process limiter in `apps/backend/src/clinic/agent/rate_limit.py:17-18` (20 messages per 60 s) with a Valkey bucket "
      "keyed by tenant and patient, used by every channel worker replica. Done when: the limit holds across several replicas "
      "(P2-S08-AC2).",
      4, acs=[2], deps=["T02"]),
    t("BE", "Hold inbound messages over quota in the inbox and send one 'busy' reply per patient",
      "In the inbox consumer: when a tenant's inbound quota is exhausted, messages stay in `webhook_inbox` (state unchanged, re-delivered "
      "with visibility delay) and are processed in arrival order as capacity frees; each waiting patient gets one 'We are busy and will "
      "reply shortly' message per backlog episode; nothing is dropped. Done when: P2-S08-AC3 passes.",
      6, acs=[3], deps=["T02", "P4-S04-T04"]),
    t("BE", "Fall back to a local limiter at 1/N of the tenant limit when Valkey is unreachable, except OTP and sign-in",
      "In `shared/ratelimit.py`: if Valkey fails, each process uses an in-memory bucket at the tenant limit divided by the replica count "
      "(from the ECS desired count published in SSM), emits a metric and logs once per minute; OTP and sign-in limit classes (O and A) "
      "fail closed with 503 `SERVICE_UNAVAILABLE` until Valkey is back; the unreachability alert fires within 5 minutes (P2-S08-T01). "
      "Done when: P2-S08-AC4 passes.",
      4, acs=[4], deps=["T02"]),
    t("BE", "Let an operator raise a tenant's limit until an expiry time",
      "Feature-override rows with `effective_to` for limit features through `PUT /api/ops/v1/tenants/{tenant_id}/feature-overrides`, "
      "effective within 60 s and ending at expiry, audited as `entitlement.changed`. Done when: P2-S08-AC5 passes.",
      3, acs=[5], deps=["T02", "P2-S07-T05"]),
    t("SEC", "Review rate limits as a tenant-isolation and abuse control",
      "Verifies CTL-02 (distributed rate limits per tenant and identity), CTL-03 (quotas) and CTL-26 (limits on sensitive business flows); "
      "checks key namespacing by tenant in Valkey (CTL-18). Done when: findings closed (P2-S08-AC1, AC4).",
      2, acs=[1, 4], deps=["T05"]),
    t("DOC", "Document rate-limit classes and headers in the API guide",
      "Rate-limit classes, headers, `Retry-After` and temporary raises in `docs/api/staff-api.md` and `docs/api/ops-api.md`. Done when: "
      "reviewed (P2-S08-AC1, AC5).",
      2, acs=[1, 5], deps=["T06"], agent=BE_AGENT),
    qa("Automate the quota and rate-limit acceptance tests",
       "`apps/backend/tests/integration/test_rate_limits.py` with a Valkey container and a k6 scenario in staging: 80 rps for 1 minute "
       "gives 429 with headers and tenant B's p95 within 10% (AC1); three worker replicas share the per-patient limit (AC2); inbound "
       "overflow keeps order, sends one busy message per patient and drops none (AC3); stopping Valkey switches to the 1/N local limiter, "
       "OTP and sign-in requests get 503 `SERVICE_UNAVAILABLE`, and the alarm fires within 5 minutes (AC4); a raise applies within 60 s, ends at expiry and is audited (AC5). Done when: all pass.",
       8, deps=["T03", "T04", "T07", "T08"]),
)

story(
    "P2-S09",
    t("BE", "Fan out recurring jobs per tenant and skip optional patient-facing jobs for suspended tenants",
      "In the scheduler (`apps/backend/src/clinic/entrypoints/scheduler.py`, backend LLD 8.5): each registered job declares a category "
      "(`reminder`, `patient_facing` or `compliance`); the leader lists tenants through `platform.list_active_tenants()` (returning status), inserts "
      "one `platform.job_runs` row per (job, tenant, window) and enqueues it; suspended tenants get compliance jobs and reminders for appointments already booked, nothing else (D-72). Done when: "
      "P2-S09-AC3 passes.",
      6, acs=[3], deps=["P4-S03-T02", "P2-S03-T03"]),
    t("BE", "Isolate one tenant's job failure and retry it with backoff",
      "The job runner records each tenant run separately in `platform.job_runs`; a failure is retried with jittered backoff, alerts after "
      "3 failures and appears in the run report, while other tenants' runs complete. Done when: P2-S09-AC2 passes.",
      4, acs=[2], deps=["T01"]),
    t("BE", "Compute reminder due times in each branch's IANA time zone",
      "`apps/backend/src/clinic/engagement/app/reminders.py` (moved from `services/reminders.py`): 24-hour and 2-hour rules computed with "
      "the branch's zone through `shared/clock.py`, claimed by `reminders.enqueue_due` every minute and sent within 5 minutes of the due "
      "time; a test branch in `Asia/Dubai` proves the conversion. Done when: P2-S09-AC1 passes.",
      6, acs=[1], deps=["T01", "P4-S08-T01"]),
    t("OPS", "Publish job metrics and a jobs dashboard per job and tenant",
      "Worker emits duration, success and failure counts with `job_name` and `tenant_id` dimensions through OpenTelemetry; a CloudWatch "
      "dashboard in `infrastructure/terraform/modules/observability/` shows them per job and per tenant. Done when: P2-S09-AC4 holds.",
      4, acs=[4], deps=["T02", "P5-S01-T01"]),
    t("SEC", "Review per-tenant job context",
      "Verifies CTL-17 (tenant context fails closed): one transaction per tenant, no job reads two tenants, patients of a suspended tenant receive "
      "only reminders for appointments already booked (D-72). Done when: findings closed (P2-S09-AC2, AC3).",
      2, acs=[2, 3], deps=["T02"]),
    qa("Automate the per-tenant scheduling acceptance tests",
       "`apps/backend/tests/integration/test_tenant_jobs.py` with a fixed clock: reminders for Kolkata and Dubai branches sent within 5 "
       "minutes of due (AC1); tenant A's job raises, others complete, A retried and alerted after 3 failures and listed in the report "
       "(AC2); a suspended tenant gets retention and rights-timer jobs and its booked-appointment reminders but no survey or waitlist offer (AC3); dashboard widgets return per-job "
       "and per-tenant series (AC4). Done when: all pass.",
       8, deps=["T03", "T04", "T05"]),
)

story(
    "P2-S10",
    t("DB", "Seed two tenants and attack every tenant table as `clinic_app`",
      "`apps/backend/tests/isolation/` (new suite): fixtures seed tenants A and B with the same shape of data; a generator reads every "
      "table in `clinic` and `analytics` from `pg_class` and, with A's context, asserts `SELECT` returns no B rows, `UPDATE` and `DELETE` "
      "affect 0 rows and `INSERT` with B's `tenant_id` fails the RLS check (SQLSTATE 42501), plus the checkpointer cannot read B's "
      "thread. Done when: P2-S10-AC1 runs against the migrated schema.",
      8, acs=[1], deps=["P2-S04-T05"]),
    t("BE", "Attack every staff and patient endpoint with the other tenant's object ids",
      "`apps/backend/tests/isolation/test_endpoints.py`: reads the generated OpenAPI 3.1 documents, calls each staff and patient "
      "endpoint with A's session and B's object ids, and expects 404 (never 200 or 403); a coverage check walks the FastAPI route table "
      "and fails for any endpoint without a probe or a written exemption. Done when: P2-S10-AC2 holds for every existing route.",
      12, acs=[2], deps=["T01", "P2-S02-T04"]),
    t("BE", "Probe vector search, document downloads and queue jobs across tenants",
      "Pluggable probes in `apps/backend/tests/isolation/test_stores.py`: knowledge search in A's context returns no B chunks; a presigned "
      "URL request for B's document is refused; an SQS job for B handled in A's context is rejected. Probes are registered per store and "
      "switch on when the table or endpoint exists (knowledge chunks from revision 0020 in R1, documents from 0024 in R2); the queue "
      "probe runs from R0. Done when: P2-S10-AC3 holds for every store present.",
      6, acs=[3], deps=["T01", "P2-S03-T03"]),
    t("OPS", "Run the isolation suite on every pull request and fail on unscoped tables or routes",
      "New `isolation` job in `.github/workflows/ci.yml`: migrates a fresh Postgres 17 service, runs the tenancy lint (P2-S04) and the "
      "isolation suite, fails naming the table or route, keeps the report as a CI artifact and records the runtime (target under 10 "
      "minutes, Proposed). Done when: P2-S10-AC4 and AC5 hold.",
      4, acs=[4, 5], deps=["T02", "P2-S04-T06"]),
    t("SEC", "Review isolation suite coverage against the threat model",
      "Verifies CTL-16 (RLS), CTL-17 (context fails closed), CTL-18 (tenant-namespaced keys in every store) and CTL-15 (authorization), "
      "mapping each probe to its threat (`TH-` ids) and listing gaps. Done when: every tenant store has a probe or a dated gap ticket "
      "(P2-S10-AC2, AC3).",
      3, acs=[2, 3], deps=["T03"]),
    qa("Prove the isolation suite fails on real leaks",
       "Self-tests for the suite: a fixture table without a policy and a fixture endpoint that skips tenant scoping must each fail the "
       "build with the table or route named (AC1, AC2, AC4); the cross-store probes reject planted B objects (AC3); the CI job's "
       "duration and artifact retention are asserted (AC5). Done when: the suite fails on every planted leak and passes on the clean "
       "branch.",
       6, deps=["T04", "T05"]),
)

story(
    "P2-S11",
    t("OPS", "Provision dedicated databases: Supabase projects or RDS/Aurora with a customer-managed key",
      "`infrastructure/terraform/modules/dedicated-db/`: a dedicated Supabase project option and an Amazon RDS for PostgreSQL or Aurora "
      "PostgreSQL option in `ap-south-1` encrypted with the chain's customer-managed KMS key, both bootstrapped with `bootstrap.sql` and "
      "`bootstrap_phase2.sql`, DSN in Secrets Manager, registered in `platform.db_clusters`. Done when: a test cluster is reachable over "
      "the private network (P2-S11-AC1, AC3).",
      8, acs=[1, 3], deps=["P2-S04-T04", "P1-S08-T01"]),
    t("BE", "Route each tenant to its cluster through an engine registry",
      "`apps/backend/src/clinic/shared/db/router.py`: one AsyncEngine per cluster built lazily from the secret named in "
      "`platform.db_clusters`; `TenantContext.db_route` comes from `platform.tenants.db_cluster_id`; per-pool connection metrics labelled "
      "by cluster. Done when: every request and job for tenant C uses C's pool and never the pooled database (P2-S11-AC1).",
      8, acs=[1], deps=["T01"]),
    t("OPS", "Apply migrations to the pooled cluster and every dedicated cluster, stopping on any failure",
      "Extend the `migrate` job: platform branch on the shared cluster, then the tenant branch on the shared cluster and on every cluster "
      "in `platform.db_clusters` (at most four in parallel, Proposed), stopping the deploy at the first failure; contract revisions wait "
      "until every cluster is at the previous tenant head (data LLD 4.9). Done when: P2-S11-AC2 passes.",
      6, acs=[2], deps=["T01", "P1-S06-T03"]),
    t("DB", "Script the move of a pooled tenant to a dedicated database",
      "`apps/backend/scripts/tenant_move.py` following data LLD 2.7: set `tenant_controls.read_only_mode`, copy each table in foreign-key "
      "order through staging tables and `INSERT ... SELECT` under the tenant's context (COPY FROM does not work on forced-RLS tables), "
      "include `agent_state` rows by thread prefix, compare counts and fingerprints, switch `tenants.db_cluster_id` with audit "
      "`tenant.route_switched`, clear read-only, and schedule deletion from the shared cluster after 7 days; re-wrap data keys under the "
      "customer key. Done when: the write freeze stays within 30 minutes (Proposed) with matching counts and checksums (P2-S11-AC4).",
      12, acs=[4], deps=["T02"]),
    t("BE", "Fail safe when a chain disables its customer-managed key",
      "When KMS decrypt of a tenant's data keys or documents fails with a disabled-key error: stop that tenant's processing, reply on its "
      "channels with the hospital-phone fallback, keep other tenants unaffected, and alert on-call with the tenant id. Done when: "
      "P2-S11-AC3 passes.",
      6, acs=[3], deps=["T02"]),
    t("SEC", "Review the dedicated option's key and isolation controls",
      "Verifies CTL-20 (dedicated silo tenant option) and CTL-41 (key management), including key policies that let the chain disable "
      "the key and our roles' minimum permissions. Done when: findings closed (P2-S11-AC3).",
      3, acs=[3], deps=["T05"]),
    t("DOC", "Write the dedicated-tenant move runbook",
      "`docs/operations/runbooks/dedicated-tenant-move.md`: provisioning, move steps, freeze window, verification, rollback and key "
      "disablement behaviour. Done when: used in the staging rehearsal (P2-S11-AC4).",
      2, acs=[4], deps=["T04"], agent=DB_AGENT),
    qa("Automate the dedicated-database acceptance tests",
       "`apps/backend/tests/integration/test_dedicated_routing.py` with two Postgres containers and a staging rehearsal: requests and jobs "
       "for C hit only C's pool by pool metrics (AC1); a release migrates both clusters and a forced failure on one stops the deploy "
       "(AC2); disabling C's test KMS key makes C's decrypt fail, C replies with the phone fallback, another tenant is unaffected and the "
       "alert fires (AC3); a timed move shows a freeze under 30 minutes, equal fingerprints and an audited switch (AC4). Done when: all "
       "pass.",
       8, deps=["T03", "T06", "T07"]),
)
