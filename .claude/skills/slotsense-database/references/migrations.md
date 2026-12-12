# Lock-safe, reversible migrations

PostgreSQL behaviour below is quoted from the PostgreSQL 17 docs, fetched 12 December 2026:
https://www.postgresql.org/docs/17/sql-altertable.html and
https://www.postgresql.org/docs/17/sql-createindex.html

## What takes which lock

- "An ACCESS EXCLUSIVE lock is acquired unless explicitly noted." ACCESS EXCLUSIVE "conflicts with locks
  of all modes", so it blocks reads and writes while the statement waits and runs, and it queues behind
  any long transaction already holding a lock on the table.
- "Once acquired, a lock is normally held until the end of the transaction"
  (https://www.postgresql.org/docs/17/explicit-locking.html). So a cheap ACCESS EXCLUSIVE step followed by
  a long scan **in the same transaction** keeps the strong lock for the whole scan. Split them.
- `ADD CONSTRAINT ... NOT VALID` skips the scan ("can be committed immediately"); `NOT VALID` is allowed
  only for foreign key and CHECK constraints, and "foreign key constraints on partitioned tables may not
  be declared NOT VALID at present". `ADD FOREIGN KEY` takes SHARE ROW EXCLUSIVE on both tables; most
  other `ADD table_constraint` forms take ACCESS EXCLUSIVE.
- `VALIDATE CONSTRAINT` "acquires a SHARE UPDATE EXCLUSIVE lock" (reads and writes continue).
- `SET NOT NULL` skips its full-table scan "if a valid CHECK constraint exists (and is not dropped in the
  same command) which proves no NULL can exist".
- A regular `CREATE INDEX` blocks inserts, updates and deletes until the build finishes;
  `CREATE INDEX CONCURRENTLY` does not, but cannot run inside a transaction block.
- `ADD COLUMN` with no default or a non-volatile default needs no table rewrite; a volatile default or a
  column type change rewrites the table and its indexes.

## Always set a lock timeout

The migration session runs with `lock_timeout = '3s'` and `statement_timeout = '15min'` (LLD 2.3,
Proposed). If a revision needs it explicitly, put this at the top of `upgrade()`, so a migration that
cannot get its lock fails fast instead of queueing every request behind it:

```python
op.execute("SET LOCAL lock_timeout = '3s'")
```

If it times out, retry the deploy later; never raise the timeout to "make it pass" in production.

## Recipes

Alembic runs each revision in a transaction (`apps/backend/migrations/env.py:29-30`). For the steps that
must not share a transaction, either put them in consecutive revisions (simplest, and each is reversible
on its own) or wrap the long step in `op.get_context().autocommit_block()`.

### Add a column

```python
op.execute("ALTER TABLE appointments ADD COLUMN branch_id uuid")              # nullable: no rewrite
op.execute("ALTER TABLE appointments ADD COLUMN channel text NOT NULL DEFAULT 'staff'")  # constant default: no rewrite
```

### Make a column NOT NULL without a long scan under ACCESS EXCLUSIVE

After the backfill has filled every row:

```python
# revision A: short ACCESS EXCLUSIVE, no scan
op.execute("ALTER TABLE appointments ADD CONSTRAINT ck_appointments_branch_id_not_null "
           "CHECK (branch_id IS NOT NULL) NOT VALID")

# revision B (separate transaction): the scan runs under SHARE UPDATE EXCLUSIVE
op.execute("ALTER TABLE appointments VALIDATE CONSTRAINT ck_appointments_branch_id_not_null")

# revision C: SET NOT NULL skips the scan because the CHECK is valid; then drop the helper CHECK
op.execute("ALTER TABLE appointments ALTER COLUMN branch_id SET NOT NULL")
op.execute("ALTER TABLE appointments DROP CONSTRAINT ck_appointments_branch_id_not_null")
```

### Add a foreign key

```python
# revision A: SHARE ROW EXCLUSIVE on both tables, no scan
op.execute("ALTER TABLE appointments ADD CONSTRAINT fk_appointments_branch_id "
           "FOREIGN KEY (tenant_id, branch_id) REFERENCES branches (tenant_id, id) NOT VALID")
# revision B (separate transaction)
op.execute("ALTER TABLE appointments VALIDATE CONSTRAINT fk_appointments_branch_id")
```

The composite tenant FK is named after its non-tenant column and targets `UNIQUE (tenant_id, id)` on the
parent (LLD 1.1-1.2). On a partitioned table the FK cannot be `NOT VALID`: plan it at table creation.

### Replace a CHECK list (widen or narrow an enumeration)

Add the new constraint `NOT VALID`, validate it in a separate transaction, then drop the old one (LLD 1.5).
This is why enumerations are `text` + `CHECK`: `ALTER TYPE ... ADD VALUE` has no working downgrade.

### Create an index without blocking writes

Alembic runs each migration in a transaction; step out of it with `autocommit_block()`
(`alembic/runtime/migration.py:274` in the installed package: "intended to support the occasional database
DDL ... that specifically has to be run outside of any kind of transaction block").

```python
def upgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute("CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_appointments_tenant_id_start_time "
                   "ON appointments (tenant_id, start_time)")


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute("DROP INDEX CONCURRENTLY IF EXISTS ix_appointments_tenant_id_start_time")
```

If a concurrent build fails it leaves an "invalid" index that is ignored for reads but still costs writes.
Recovery from the docs: drop it and retry, or `REINDEX INDEX CONCURRENTLY`. Check for invalid indexes after
deploys: `select indexrelid::regclass from pg_index where not indisvalid;`

Keep a `CONCURRENTLY` statement in its own migration (no other DDL in the same revision), so a failure
leaves nothing half applied.

### Rename or change a column (expand/contract over releases)

1. Release N (expand): add the new column; write both columns in code; backfill the new one.
2. Release N+1: read the new column; keep writing both.
3. Release N+2 (contract, with the user's approval): stop writing the old column; drop it.
Never `ALTER COLUMN ... TYPE` on a large table in place.

### Add `tenant_id` to a Phase 1 table (P2)

LLD section 4 owns the exact revisions and their rollback; LLD 2.5 says migrations `0007`-`0009` replace
the Phase 1 `USING (true)` policies. The order every table follows:

1. Expand: create the tenant root (`organisations`) and tenant 1; `ADD COLUMN tenant_id uuid` (nullable).
2. Backfill tenant 1 in batches.
3. `CHECK (tenant_id IS NOT NULL) NOT VALID` -> `VALIDATE` (separate transaction) -> `SET NOT NULL`;
   then `DEFAULT clinic.current_tenant_id()`.
4. `UNIQUE (tenant_id, id)` and indexes `CONCURRENTLY`, leading with `tenant_id`; global natural keys
   (`patients.phone`, `telegram_user_id`, `lower(username)`, `clinic_info.topic`, `appointments.ref`)
   recreated per tenant (LLD 1.2).
5. Composite foreign keys `NOT VALID` -> `VALIDATE`.
6. RLS: replace `app_access USING (true)` with the T1 policy in the same migration that enables FORCE
   (template in `slotsense-multitenancy`).
7. The application sets the tenant context in every transaction before step 6 ships; with FORCE on and
   `clinic.current_tenant_id()` raising 42501, any path that forgot it fails loudly.

## Backfills

- Not inside the DDL migration for large tables: run a batched job (worker or `apps/backend/scripts/`)
  that updates a bounded number of rows per transaction, commits, and can resume.
- Idempotent (`WHERE new_col IS NULL`), per tenant with the tenant context set, throttled, logged with
  counts only.
- Small reference-data backfills may live in the migration if they finish in well under a second.

## Downgrades

- `downgrade()` must restore the previous schema so the previous release can run. If a downgrade would
  destroy data written by the new release, say so in the docstring and in the hand-off.
- Test it: `uv run alembic -x schema=clinic_test downgrade -1`, then `upgrade head`, then the full suite.
- Update `EXPECTED_TABLES` in `tests/integration/test_schema.py` when tables change.

## Dedicated tenant databases

The deploy job reads the cluster list from `platform.db_clusters` and upgrades each; the `tenant` branch
runs on every cluster, the `platform` branch on the shared cluster only; tenant revisions never read
`platform`; a release's contract revisions wait until every cluster is at the tenant head (LLD 2.7,
Proposed). A migration must not assume it runs once globally.
