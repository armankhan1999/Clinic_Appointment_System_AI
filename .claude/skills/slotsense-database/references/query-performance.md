# Query performance, partitioning and pgvector

## Reviewing a query

1. Seed realistic volume across several tenants (one large, several small) in the `clinic_test` schema or
   a scratch database; never run heavy experiments on a shared database.
2. Run `EXPLAIN (ANALYZE, BUFFERS)` as the app role inside a tenant transaction, so RLS is in the plan.
3. Look for: sequential scans on large tables, `Rows Removed by Filter` in the thousands, nested loops over
   large inputs, sorts spilling to disk, the RLS predicate evaluated per row.
4. Fix with an index that matches the filter and the sort (leading with `tenant_id`), a rewritten query,
   or a denormalised read model; then re-run and attach before/after plans to the hand-off.
5. Hot queries (slot search, inbox, appointment list) are also guarded by the CI plan test: index scans
   with the tenant predicate, no sequential scan on tables above 10,000 rows (LLD 2.8). Targets:
   `NFR-PERF-1` (reads p95 < 300 ms) and `NFR-SCAL-1` (200 tenants, 5 million appointments a year pooled,
   sizing Proposed).

Supabase's RLS performance guidance (https://supabase.com/docs/guides/database/postgres/row-level-security-performance,
fetched 12 December 2026), in priority order: index the policy columns; call functions through
`(select ...)` so they run once per statement; name roles with `TO`; also filter explicitly in the query;
avoid joins inside policies; use security-definer functions for lookups. Its example shows a sequential
scan with RLS at 171.033 ms against an indexed lookup at 0.046 ms (not a controlled benchmark).

## Indexing rules

- Composite indexes lead with `tenant_id`, then equality columns, then the range or sort column:
  `(tenant_id, doctor_id, start_time)`.
- Partial indexes for hot subsets (Phase 1: `ix_appointments_booked_start_time ... WHERE status = 'booked'`,
  `ix_notifications_pending_next_attempt_at ... WHERE status = 'pending'`).
- Every foreign key column used in joins or cascades is indexed.
- Do not add an index without a query that needs it; every index slows writes.
- Create indexes `CONCURRENTLY` on existing tables (`migrations.md`).

## N+1 and round trips

- One query per list, not one per row: `selectinload`/`joinedload` in SQLAlchemy, or a second query with
  `WHERE id = ANY(:ids)`; batch lookups in tools and workers.
- The Mumbai database will be close to the app, but every round trip still counts against the 300 ms read
  budget; measure round trips in the live check rather than assuming them.
- Integration tests for list endpoints assert the number of statements (count with an SQLAlchemy event
  listener) so an N+1 regression fails CI.

## Pagination and limits

- Keyset pagination on `(sort_key, id)`; no `OFFSET` on large tables; no `count(*)` per page.
- Every list has a maximum `limit`. Exports and analytics run as background jobs, not in a request.
- The app role's `statement_timeout` is 10 s (`infrastructure/db/bootstrap.sql:33`); a request query near
  that limit is a design problem, not a timeout to raise.

## Partitioning

Decide at table creation for append-heavy, time-ordered tables: `audit_log`, usage events, message
records, `webhook_inbox`, outbox history.

- Range partitioning by time (monthly is the usual start); retention becomes dropping or detaching old
  partitions instead of large deletes.
- Indexes and unique constraints on a partitioned table must include the partition key; plan unique
  keys accordingly (`(tenant_id, event_id, occurred_at)`).
- `pg_partman` 5.3.1 is in the Supabase Postgres image `17.12.0.007`
  (https://raw.githubusercontent.com/supabase/postgres/17.12.0.007/nix/ext/versions.json). Not verified:
  its availability on RDS/Aurora in Mumbai; if portability matters, manage partitions from the scheduler.

## pgvector (ADR-215)

Facts (pgvector README fetched 12 December 2026; Supabase versions from `phase 2/source/research/data-ai-infra.md`):

- Supabase ships pgvector **0.8.2** (image `17.12.0.007`); upstream is 1.0.0. Not verified: the version a
  new Mumbai project installs; check with `select extversion from pg_extension where extname = 'vector';`.
- HNSW index limits: `vector` up to 2,000 dimensions, `halfvec` up to 4,000.
  Source: https://supabase.com/docs/guides/ai/vector-indexes
- `halfvec` opclasses follow the `halfvec_l2_ops` pattern ("and similar with the other distance
  functions"); example `CREATE INDEX ON items USING hnsw ((embedding::halfvec(3)) halfvec_l2_ops);`.
  `hnsw.ef_search` default 40. Source: https://github.com/pgvector/pgvector/blob/master/README.md
- Iterative index scans are on by default for HNSW only in pgvector 1.0; on 0.8.x enable them
  (`SET LOCAL hnsw.iterative_scan = strict_order;`, name from the README) so filtered searches still return
  enough rows. `hnsw.max_scan_tuples` default 20,000. Not verified: `relaxed_order` for HNSW on 0.8.2.
- Filtering guidance from the README: few distinct filter values -> partial indexes; many -> partitioning.

Rules:

- Store embeddings as `halfvec(<dims>)` with columns for `embedding_model` and `embedding_version`, so an
  index can be rebuilt when the model changes (`text-embedding-005` retires 1 April 2027).
- Every vector search runs in a tenant transaction and filters by `tenant_id`; for large tenants consider a
  partial index per tenant or partitioning by tenant.
- Combine with Postgres full-text search and fuse by reciprocal rank (ADR-215); prices, slots and fees never
  come from retrieval, only from SQL tools.
- Build HNSW indexes `CONCURRENTLY`; they are memory-hungry, so schedule large builds off-peak.
