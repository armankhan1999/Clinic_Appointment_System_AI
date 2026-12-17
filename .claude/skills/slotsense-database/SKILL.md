---
name: slotsense-database
description: PostgreSQL rules for SlotSense AI - Alembic migrations that are reversible and lock-safe (expand, backfill, contract; CREATE INDEX CONCURRENTLY; NOT VALID then VALIDATE), naming and types (UUIDv7, timestamptz UTC, integer paise), the RLS policy template, indexing and EXPLAIN review, N+1 avoidance, partitioning, pgvector halfvec, Supabase specifics (Postgres 17, pooler modes, prepared statements, EU platform logs so no personal data in SQL text), RDS/Aurora portability, data protection (field encryption, blind index, retention, erasure cascade) and the migration test commands. Use for ANY schema change, migration, query, index, RLS policy, data backfill, retention or database review.
when_to_use: '"migration", "alembic", "schema", "table", "column", "index", "query is slow", "EXPLAIN", "N+1", "RLS policy", "backfill", "partition", "pgvector", "embedding column", "Supabase", "pooler", "RDS", "retention", "erasure", "encryption at field level"'
---

# Database standards for SlotSense AI

Postgres is the system of record. Today: Supabase Postgres (dev project in Paris, moving to Mumbai
`ap-south-1`, where new projects get Postgres 17); CI uses a `pgvector/pgvector:0.8.2-pg17` container
(`.github/workflows/ci.yml:19-27`). The application must stay portable to Amazon RDS/Aurora PostgreSQL
(dedicated customer-managed-key tenants, and the open ADR-203 re-check), so use plain Postgres only.
LLD sections 1-5 (owner: LLD-data) are authoritative: 1 conventions, 2 topology, roles, RLS templates and
pooling, 3 tables (anchors `tbl-<name>`), 4 migration plan from Phase 1, 5 lifecycle and protection.

## How migrations run here (verified)

- Alembic in `apps/backend/migrations`, run as `clinic_migrator` against one schema chosen with
  `-x schema=...`; `env.py` rejects any schema other than the two configured ones and sets `search_path`
  (`migrations/env.py:17-30`). Offline SQL generation is refused (`env.py:42-43`).
- Files are `NNNN_short_description.py` with `revision = "NNNN"` and `down_revision` set
  (`versions/0003_login_failures.py:17-18`). DDL is written as SQL through `op.execute`; role names are
  validated with `_IDENTIFIER` before formatting (`0003_login_failures.py:22-32`).
- Every revision has a working `downgrade()`; `tests/integration/test_migrations.py` runs upgrade,
  downgrade to base, upgrade.
- Phase 2 (LLD 2.2, 2.3, 2.7; Proposed): schemas `clinic` (tenant data, kept), `platform` (shared cluster
  only), `agent_state` and `analytics`, each with a `_test` twin mapped by `schema_translate_map`; two
  Alembic branches, `tenant` (every cluster) and `platform` (shared cluster only); the migration session
  runs as `clinic_migrator` with `lock_timeout = '3s'` and `statement_timeout = '15min'`.
- Commands:

```powershell
cd apps/backend
uv run alembic -x schema=clinic_test upgrade head      # what CI runs (ci.yml:63-64)
uv run alembic -x schema=clinic_test downgrade -1      # check your downgrade
uv run alembic -x schema=clinic_test upgrade head
uv run pytest -q tests/integration/test_migrations.py tests/integration/test_schema.py
uv run pytest -q
```

In AWS, migrations run as a gated pre-deploy job before the new code rolls out (ADR-224), so every
migration must be safe with the **previous** code version still running.

## Migration rules (details and recipes in [references/migrations.md](references/migrations.md))

1. **Expand, backfill, contract** across releases. Never rename or drop a column or table in the release
   that stops using it. Dropping, renaming or deleting data needs the user's approval.
2. **No long locks.** Most `ALTER TABLE` forms take ACCESS EXCLUSIVE, and a lock is held until the end
   of the transaction. Use the lock-safe forms: `ADD COLUMN` nullable or with a non-volatile default (no
   rewrite); `CHECK`/`FOREIGN KEY` added `NOT VALID`, then `VALIDATE CONSTRAINT` (SHARE UPDATE EXCLUSIVE)
   **in a separate transaction**; `SET NOT NULL` after a validated `CHECK (col IS NOT NULL)`;
   `CREATE INDEX CONCURRENTLY` outside any transaction. Set `lock_timeout`.
3. **Backfills** run in batches outside the DDL migration (a worker job or a script), idempotent and
   resumable, per tenant with the tenant context set.
4. **Reversible:** `downgrade()` restores the previous schema; data-destroying downgrades are written
   explicitly and called out.
5. **Every new tenant table** follows `slotsense-multitenancy`: `tenant_id`, composite tenant foreign
   keys, ENABLE + FORCE RLS, the tenant policy, indexes leading with `tenant_id`.

## Naming and types (details in [references/schema-conventions.md](references/schema-conventions.md))

- Constraint and index names follow Phase 1 (`db/models.py:36-42`, `versions/0001_baseline.py`):
  `pk_<table>`, `fk_<table>_<column>` (a composite tenant FK is named after its non-tenant column),
  `uq_<table>_<cols>`, `ck_<table>_<rule>`, `ix_<table>_<cols>`, `ux_<table>_<purpose>` for partial or
  expression unique indexes, `ex_<table>_<purpose>` for exclusion constraints. Column suffixes:
  `_at`, `_date`, `_paise`, `_micros`, `_ct` (encrypted), `_bidx` (blind index), `_hash`, `_last4`.
- New primary keys: UUIDv7 generated in the application (`uuid.uuid7()`); existing keys stay (ADR-229).
- Time: `timestamptz`, stored in UTC; the tenant's IANA zone for display and scheduling.
- Money: `bigint` paise with a `_paise` suffix, `currency char(3) NOT NULL DEFAULT 'INR'` with
  `CHECK (currency = 'INR')`, and `CHECK (... >= 0)` where negative is meaningless; provider costs below a
  paisa as `bigint` `_micros`; tax rates as basis points (LLD 1.4).
- Enumerations: `text` with a `CHECK (... IN (...))`, as Phase 1 does; text length bounded by `CHECK`.
- Every mutable table has `version integer NOT NULL DEFAULT 1`; updates are conditional on it (ETag).
- **Double booking:** keep Phase 1's defence in depth (row lock, `ux_appt_doctor_start_booked` and
  `ex_appt_no_overlap`, `0001_baseline.py:221-227`, both `WHERE status = 'booked'`), and widen the
  predicate to every slot-occupying status (booked, pending payment, HIS hold) through an expand/contract
  migration (`phase 2/source/KNOWN-CONFLICTS.md` item 5; status names from the LLD section 3 enum).

## Queries and performance (details in [references/query-performance.md](references/query-performance.md))

- Review every new query with `EXPLAIN (ANALYZE, BUFFERS)` on realistic volume and several tenants; attach
  the plan to the hand-off for anything on a hot path.
- Index the columns RLS and the query filter on, leading with `tenant_id`; add the explicit tenant filter.
- No N+1: load related rows in one query (`selectinload`, joins, `= ANY(:ids)`); count queries in tests
  for list endpoints.
- Keyset pagination; no unbounded `SELECT`; the app role's `statement_timeout` is 10 s
  (`infrastructure/db/bootstrap.sql:33`).
- Append-heavy tables (audit, usage events, messages, webhook inbox) get a partitioning decision up front.
- pgvector: `halfvec` with HNSW, model and version stored with every vector, tenant filter on every search.

## Supabase and portability (details in [references/supabase-and-portability.md](references/supabase-and-portability.md))

- **No personal data in SQL text**: Supabase platform logs, including pgaudit output, are stored in the EU.
  Parameterised queries only; no names or phones in identifiers, comments or `application_name`; keep
  `log_statement` off for app roles; no pgaudit on tables with personal data.
- Pooler modes: transaction mode (6543) does not support prepared statements or session state; session
  mode or direct (5432) for migrations, `pg_dump`, advisory locks and LISTEN/NOTIFY.
- Plain Postgres only: no Supabase Auth, Storage, Realtime, Data API, Edge Functions or Vault in the
  application path; extensions limited to those both Supabase and RDS ship.

## Data protection (details in [references/data-protection.md](references/data-protection.md))

- Field-level envelope encryption with KMS for the most sensitive fields (ADR-212); an HMAC blind index for
  fields you must search by exact value (phone).
- Every table has a retention class; erasure cascades to vectors, checkpoints, traces, S3 objects and
  caches; Aadhaar numbers are never stored.
- The audit log is append-only with a per-tenant hash chain (ADR-225).

## Review checklist

- [ ] Migration is expand-only (or a contract step whose expand shipped earlier), lock-safe, has
      `lock_timeout`, and passes upgrade/downgrade/upgrade.
- [ ] Naming, types, CHECKs, NOT NULLs and foreign keys as above; tenant rules and the LLD 2.8 catalogue
      test met; the table spec names its RLS template (T1-T6).
- [ ] Indexes support the RLS predicate and the query; EXPLAIN reviewed; no N+1.
- [ ] No personal data in SQL text, identifiers, comments or logs.
- [ ] Retention class and erasure path defined for new personal data.
- [ ] Works on plain Postgres 17 (RDS/Aurora) without Supabase-only features.
