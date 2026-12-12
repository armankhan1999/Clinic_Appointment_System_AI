# Tenant context and row-level security

LLD section 2 (owner: LLD-data) is authoritative for roles, grants, the tenant helper, the six policy
templates and pooling: 2.3 roles, 2.4 tenant context, 2.5 templates T1-T6, 2.6 connections, 2.7
dedicated-tenant routing, 2.8 isolation suite. This file explains the mechanics and the traps.

## How Postgres RLS behaves (PostgreSQL 17 docs, fetched 12 December 2026)

Source: https://www.postgresql.org/docs/17/ddl-rowsecurity.html

- "Table owners normally bypass row security as well, though a table owner can choose to be subject to
  row security with ALTER TABLE ... FORCE ROW LEVEL SECURITY."
- "Superusers and roles with the BYPASSRLS attribute always bypass the row security system when
  accessing a table."
- "If no policy exists for the table, a default-deny policy is used, meaning that no rows are visible or
  can be modified."
- A policy with only `USING` "implicitly provides a WITH CHECK clause identical to its USING clause".
  We write both explicitly so reviews can see the write rule.
- "When multiple policies apply to a given query, they are combined using either OR (for permissive
  policies, which are the default) or using AND (for restrictive policies)." A second permissive policy
  widens access: review every policy on a table together.

`set_config(name, value, is_local)`: "If is_local is true, the new value will only apply during the
current transaction." `current_setting(name, missing_ok)` returns NULL instead of an error when
`missing_ok` is true and the setting does not exist. Source:
https://www.postgresql.org/docs/17/functions-admin.html

## Role model (LLD 2.3)

| Role | Status | Used by | Notes |
|---|---|---|---|
| `postgres` (RDS: master user) | exists | one-time bootstrap only | Has BYPASSRLS on Supabase; never in an application secret |
| `clinic_migrator` | exists | Alembic pre-deploy job | Owns tables; no BYPASSRLS, so FORCE binds it; listed in T1 policies so data migrations work one tenant at a time with the context set |
| `clinic_app` | exists | `api`, `worker`, `scheduler`, `voice-agent` | DML through default privileges; INSERT and SELECT only on append-only tables |
| `clinic_gateway` | new | `gateway` | INSERT on `webhook_inbox` and `platform.unrouted_webhooks`, EXECUTE on route lookups, nothing else; `statement_timeout = '2s'` |
| `clinic_agent_state` | new | LangGraph checkpointer | DML on `agent_state` tables only |
| `clinic_analytics_ro` | new | reports and exports | SELECT on `analytics`; `default_transaction_read_only = on` |
| `clinic_platform_ops` | new | `apps/ops` backend | `platform` tables only; no privilege on `clinic` or `agent_state` |
| `clinic_maintenance` | new | scheduler jobs: retention, erasure, partitions, audit sealing, KPI roll-ups | Tenant-scoped DML plus EXECUTE on reviewed maintenance functions |
| `clinic_test_*` | `clinic_test_app` exists | tests | Same rights as the twin, on the `_test` schemas only |

Phase 1 creates its three roles with `nosuperuser nocreatedb nocreaterole nobypassrls noinherit`
(`infrastructure/db/bootstrap.sql:14-16`) and sets `statement_timeout = 10s` and
`idle_in_transaction_session_timeout = 30s` for the app roles (`bootstrap.sql:33-36`). The new roles are
created the same way by the Phase 2 bootstrap (LLD 2.3). Every role gets `log_statement = 'none'`
(whether the project owner may set it per role on Supabase is Not verified in the LLD).

## The helper and the T1 policy

```sql
-- LLD 2.4: fails loudly when no tenant is set
CREATE FUNCTION clinic.current_tenant_id() RETURNS uuid
  LANGUAGE plpgsql STABLE PARALLEL SAFE SET search_path = ''
AS $$
DECLARE
  raw text := current_setting('app.tenant_id', true);  -- NULL if never set in this session
BEGIN
  -- After one SET LOCAL ends, the setting reads as '' (not NULL) for the rest of the session.
  IF raw IS NULL OR raw = '' THEN
    RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'tenant context is not set';
  END IF;
  RETURN raw::uuid;
END
$$;

-- LLD 2.5, template T1 (every table in clinic and analytics)
ALTER TABLE clinic.appointments ENABLE ROW LEVEL SECURITY;
ALTER TABLE clinic.appointments FORCE ROW LEVEL SECURITY;   -- binds the owner too
CREATE POLICY tenant_isolation ON clinic.appointments
  AS PERMISSIVE FOR ALL
  TO clinic_app, clinic_gateway, clinic_maintenance, clinic_analytics_ro, clinic_migrator
  USING (tenant_id = (SELECT clinic.current_tenant_id()))
  WITH CHECK (tenant_id = (SELECT clinic.current_tenant_id()));
```

- A missing context raises 42501 instead of returning nothing: the bug reaches logs and the error budget,
  and an insert relying on the column default `clinic.current_tenant_id()` cannot slip through.
- Wrapping the call in `(SELECT ...)` lets Postgres evaluate it once per statement (an initPlan) instead
  of per row; Supabase lists this as an RLS performance rule, with indexing the policy columns, naming
  roles with `TO`, and adding the same filter in the query
  (https://supabase.com/docs/guides/database/postgres/row-level-security-performance;
  `phase 2/source/research/data-ai-infra.md` 1g).
- The other templates: T2 platform rows that belong to a tenant (tenant reads, `ops_all` for operators),
  T3 platform reference data (`runtime_read`), T4 agent state keyed by thread prefix
  (`split_part(thread_id, ':', 1)`), T5 append-only overlay (revoke UPDATE/DELETE plus a reject trigger),
  T6 lookups before the tenant is known. Each table spec in LLD section 3 names its template.
- In Alembic migrations, role names come from `config.attributes["app_role"]` and are checked against
  `^[a-z_][a-z0-9_]{0,62}$` before they are formatted into DDL (`0003_login_failures.py:22-32`). Keep that
  guard; never format other input into DDL.
- Replace the Phase 1 `app_access ... USING (true)` policy in the same migration that adds the tenant
  policy, or the permissive OR keeps every row visible.

## Setting the tenant per transaction (LLD 6.4)

```python
from sqlalchemy import text

SET_CONTEXT = text(
    "select set_config('app.tenant_id', :tenant_id, true),"
    " set_config('app.actor', :actor, true),"
    " set_config('app.request_id', :request_id, true)"
)
# Executed by shared.db.UnitOfWork right after session.begin(), before any other statement.
```

- Transaction-local settings revert at commit or rollback, so they are safe on pooled connections,
  including transaction-mode poolers. A session-level `SET` would leak the tenant to the next borrower;
  it is forbidden by review and by a test (LLD 6.4).
- Services receive a tenant-bound unit of work; they never open sessions from a bare engine.
- Repositories also add `WHERE tenant_id = :tenant_id`: the planner uses the tenant-leading index and
  partition pruning works. RLS remains the guarantee.

## The two documented exceptions

1. **T6 lookup tables are enabled but not forced** (`platform.channel_routes`, tenant domains, staff
   session lookups, the tenant catalog). They hold no tenant data and must be read before a tenant is
   known; runtime roles get no table privilege, only `SECURITY DEFINER` functions with
   `SET search_path = ''` that return the one matching row (`resolve_channel_route`, `resolve_tenant_domain`,
   `resolve_staff_session`, `list_active_tenants`, ...). The CI catalog test lists these tables by name
   (LLD 2.5, 2.8).
2. **The LangGraph checkpointer** needs autocommit, so a transaction-local setting would vanish. It uses a
   dedicated direct or session-mode connection and one wrapper that sets
   `set_config('app.tenant_id', $1, false)` at checkout for one agent turn and resets it to `''` on return;
   a test asserts a returned connection has no tenant (LLD 2.6). Nothing else uses the session form.

## Resolving the tenant

LLD 6.3 is authoritative for each entry point.

| Entry point | Trusted source of the tenant | Never from |
|---|---|---|
| Staff API (`apps/web`) | Session row found by the SHA-256 of the cookie token; it carries the active tenant and branch | Cognito attributes, headers, body |
| Patient API (`apps/patient`) | `Host` matched to a verified `tenant_domains` row; the OTP session must belong to the same tenant | Query string, body |
| Ops API (`apps/ops`) | None by default; a tenant only under `/tenants/{tenant_id}/...` with an approved, unexpired `operator_access_grants` row | Anything else |
| WhatsApp webhook | `metadata.phone_number_id` looked up in `channel_routes` after the signature check; unknown numbers go to `platform.unrouted_webhooks` | Message text |
| Telegram webhook | `{channel_account_id}` path segment plus that account's secret token | Message text |
| Payment webhook | `{gateway_account_id}` path segment plus the signature with that account's webhook secret | Payment notes or metadata |
| ABDM callback | `X-HIP-ID` matched to a branch's HFR id | Body fields |
| HIS / OIE webhook | `{connector_id}` path segment plus the connector's HMAC | Message content |
| Voice | Dialled number (DID) looked up in `channel_routes`; a signed call-context token to the internal API | Caller input |
| Worker and scheduler jobs | `tenant_id` in the envelope our relay copied from `outbox_events.tenant_id`; the handler re-reads state in its own unit of work | Anything recomputed from content |
| AI tools | The tool context built from the session or channel (Phase 1 `ToolContext` pattern) | Model output |

## Platform-wide work

- Cross-tenant jobs (billing roll-ups, retention, KPI refresh) list tenants through
  `platform.list_active_tenants()` and run one transaction per tenant with that tenant's context. No job
  reads two tenants in one transaction (LLD 2.4, 8.5).
- Platform operators never get a cross-tenant SQL path: an approved grant makes the ops backend call the
  normal tenant path with `app.actor = 'operator:<id>'`, and every row it touches is audited into that
  tenant's log (ADR-225).
- Dedicated tenants (ADR-205, LLD 2.7): `platform.tenants.db_cluster_id` points at `platform.db_clusters`
  (provider, kind, a Secrets Manager ARN for the DSN); the app keeps one engine per cluster; no transaction
  spans two clusters; the same tenant-branch migrations run on every cluster.
