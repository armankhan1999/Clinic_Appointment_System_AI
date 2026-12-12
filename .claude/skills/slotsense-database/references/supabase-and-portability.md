# Supabase specifics and RDS/Aurora portability

Facts from the data and AI infrastructure research (verified 12 December 2026); URLs per item.

## Supabase facts

| Fact | Source |
|---|---|
| `ap-south-1` (Mumbai) is a project region; a project's region cannot be changed after creation; pick the specific region, not "APAC" | https://supabase.com/docs/guides/platform/regions |
| New projects default to Postgres 17 | https://supabase.com/changelog/46080-self-hosted-supabase-upgrading-from-pg-15-to-17-breaking-change |
| Moving Paris -> Mumbai = new project plus CLI dump/restore; not carried: Storage objects, Edge Functions, Auth settings and keys, Realtime settings, add-ons, compute/disk, SSL enforcement, network restrictions, replicas, log drains; copy the Vault root key first | https://supabase.com/docs/guides/platform/migrating-within-supabase/backup-restore |
| Platform logs (including pgaudit output) are ingested and stored in EU data centres | https://supabase.com/legal/privacy-resources/data-residency-and-transfers-faq |
| No customer-managed keys documented (AES-256 at rest with Supabase-managed keys) | https://supabase.com/security |
| PITR about $100/$200/$400 per month for 7/14/28 days; enabling PITR stops daily backups; restores cause downtime; backups stay in the project's region | https://supabase.com/docs/guides/platform/backups |
| Read replicas can be placed in other regions; pin them to `ap-south-1` | https://supabase.com/docs/guides/platform/read-replicas/getting-started |
| PrivateLink on Team and Enterprise only; Postgres only (5432 direct, 6543 dedicated pooler); VPC in the same region | https://supabase.com/docs/guides/platform/privatelink |
| HIPAA projects require PITR, SSL enforcement, network restrictions, connection logging and MFA | https://supabase.com/docs/guides/platform/hipaa-projects |
| Extensions in image `17.12.0.007`: vector 0.8.2, pg_cron 1.6.4, supabase_vault 0.3.2, pgaudit 17.1, pgsodium 3.1.8, pg_net 0.20.4, pgmq 1.5.1, pg_partman 5.3.1 | https://raw.githubusercontent.com/supabase/postgres/17.12.0.007/nix/ext/versions.json |
| pgaudit is configurable per role only; `pgaudit.log_parameter` is not supported | https://supabase.com/docs/guides/database/extensions/pgaudit |

## Connection modes

Source: https://supabase.com/docs/guides/database/connecting-to-postgres

| Method | Port | Use for |
|---|---|---|
| Direct | 5432 | Migrations, `pg_dump`, long-lived servers (IPv6 unless the IPv4 add-on; over PrivateLink in AWS) |
| Supavisor session mode | 5432 | Phase 1 today (`DB_HOST` pooler, D-23; asyncpg through the session pooler, D-25); session state allowed |
| Supavisor transaction mode | 6543 | High connection counts; **no prepared statements, no LISTEN/NOTIFY, no session state** |
| Dedicated pooler (PgBouncer, transaction mode) | 6543 | Pro and above; prepared statements supported on PgBouncer 1.21+ |

If the app moves to transaction mode, disable statement caching in both layers and verify against the
pooler before relying on it:

- asyncpg `statement_cache_size=0` (connect argument; `asyncpg/connection.py` in the installed 0.32.0).
- SQLAlchemy asyncpg dialect `prepared_statement_cache_size=0`; for PgBouncer, unique statement names via
  `prepared_statement_name_func` and `NullPool` (`sqlalchemy/dialects/postgresql/asyncpg.py:122-156` in the
  installed 2.1.6).

`SET LOCAL` / `set_config(..., true)` are transaction-scoped and safe in transaction mode; session-level
`SET`, advisory locks held across transactions and `LISTEN` are not.

Phase 2 plan (LLD 2.6 and 6.4, Proposed): `api`, `gateway` and `worker` connect over AWS PrivateLink to
the dedicated pooler on 6543 with the asyncpg statement cache off until a load test shows it is safe; the
scheduler's leader lock, the LangGraph checkpointer (psycopg 3, autocommit) and Alembic use direct
connections on 5432; reports use `clinic_analytics_ro` on a read replica pinned to `ap-south-1` when the
plan has one. Keep the sum of pool sizes at or below 80% of the compute size's maximum connections. Not
verified (LLD): whether asyncpg's named statements work on the dedicated PgBouncer, and whether
SQLAlchemy's own prepared-statement cache must also be disabled there; test before switching.

Phase 1 connection details (`apps/backend/src/clinic/db/session.py`): TLS `verify-full` with the Supabase CA
required in production (lines 19-34), `hide_parameters=True` so SQL errors never carry bound values
(56-57), `application_name = "clinic-<role>"` (49), pool 5 + 5 overflow, recycle 1800 s (64).

## No personal data in SQL text

Because platform logs leave India:

- Bound parameters only. Never format values into SQL, DDL, comments, identifiers, `application_name` or
  `SET` statements.
- Every role gets `log_statement = 'none'` (LLD 2.3; whether the project owner may set it per role on
  Supabase is Not verified); no pgaudit on tables with personal data; slow-query logging thresholds must
  not capture parameters.
- Our authoritative audit trail is the `audit_log` table in our database plus application logs in
  CloudWatch Mumbai (CERT-In logs live there).
- Record "Supabase platform logs in the EU" in the sub-processor register as a residency risk (ADR-203
  re-check is open with the user).

## Portability to RDS/Aurora PostgreSQL

Needed for customer-managed-key tenants and if the user moves production off Supabase.

- Use only: Postgres SQL, Alembic migrations, extensions both platforms ship (pgvector, pg_trgm, pgcrypto,
  btree_gist today; pg_cron optional). Not verified: the exact extension versions on RDS in Mumbai; check
  before depending on a version-specific feature.
- Do not use in the application path: Supabase Auth (`auth.*` functions, `auth.uid()` in policies),
  Storage, Realtime, Data API (PostgREST), Edge Functions, Vault/pgsodium, `pg_net`, `pgmq`.
- Roles, grants and policies are created by our bootstrap SQL and migrations, never by dashboard clicks.
- Connection strings and TLS settings come from configuration; no Supabase host names in code (the
  `role.<project_ref>` username form is already optional, `config.py:23-24`, `config.py:111-121`).
