# Tenancy migration runbook: releases R0.1 to R0.3

How to turn the Phase 1 clinic into tenant 1: the steps of releases R0.1, R0.2 and R0.3, the gate before each next step,
and the rollback (P2-S05-AC5). It also covers how to read the fingerprint report, when a downgrade is refused, and what
to do when a run stops part way.

Source: data LLD [4.1 to 4.6](../../../phase%202/SlotSense-AI-Phase-2-LLD.html#s4-2). Where this file and the LLD
differ, the LLD wins; report the difference. Commands are PowerShell, run from `apps/backend`.

Status: draft. P2-S05-T06 is done when this runbook has been used in the staging rehearsal. There is no staging
environment yet. [What was run](#what-was-run) lists the commands that have been tried and those that have not.

**Rules**

- Proposed: on staging and production a person runs every command that changes the schema, and a second person reads the
  output before the next step.
- `dev` means the schemas the application uses (`clinic`, `platform`) in the database that `.env` names. On staging and
  production the name is the same; only `.env` differs. Check which database that is before you start.
- One migration at a time on a database. Never start a second one while the first still runs.
- Stop at the first failure. Read [A run that stopped part way](#a-run-that-stopped-part-way) before you type anything
  else.
- Keep the log file of every run with the release record. It holds counts, hashes and object names, never row data.

## Where each revision stands

| Release | Tenant history | Platform history | State on 17 December 2026 |
|---|---|---|---|
| A Move | `0003` | none | Done for the dev database (decision log D-55) |
| R0.1 | `0004`, `0005`, `0006` | `p001`, `p002` | `0004` is on dev (D-55). `0005` and `0006` are merged and being applied to dev; check with `current` |
| R0.2 | `0007` | none | Built and merged. Gate G2 comes first |
| R0.3 | `0008`, `0009` | none | **Does not exist yet** |

The platform history already has later revisions (`p003` to `p005`). They belong to later releases, change no tenant
table and do not affect the steps here.

## Before any step

1. Show the version of both histories. Nothing is changed:

   ```powershell
   uv run python -m alembic --name platform -x schema_set=dev current
   uv run python -m alembic --name tenant -x schema_set=dev current
   ```

   Each prints a line that starts with `{"report": "migration_session"`. In it, `"unfinished": null` means that no
   earlier run stopped part way. Anything else: go to [A run that stopped part way](#a-run-that-stopped-part-way).

2. Confirm that a restorable backup exists and is newer than the last deploy. Today that is a person's check in the
   Supabase dashboard; this runbook has no command for it.

3. Set the log file for this run. Every later command appends to it:

   ```powershell
   New-Item -ItemType Directory -Force ../../logs | Out-Null
   $log = "../../logs/migration-$(Get-Date -Format yyyyMMdd-HHmm).log"
   ```

4. Pick the time. `0004` blocks reads as well as writes on all 15 clinic tables from its first `ALTER TABLE` until it
   commits, and `0005` and `0006` make single statements wait. See [How long each step
   blocks](#how-long-each-step-blocks).

## R0.1: tenant 1, tenant keys, tenant foreign keys

**Gate to enter, G1:** the move is complete. Counts and checksums are equal on both sides, `/readyz` passes, and the old
project is kept read-only (P1-S08-AC2; data LLD 4.8, steps M3 to M8).

### Steps

1. Deploy code release N0. It sets tenant 1 in every transaction and knows both the old and the new constraint names. By
   design (data LLD 4.2) Phase 1 code also runs on every schema from `0003` to `0006`, so the old version can keep
   serving while the revisions run, apart from the waits in [How long each step blocks](#how-long-each-step-blocks).

2. Upgrade the platform history first, then the tenant history one revision at a time:

   ```powershell
   uv run python -m alembic --name platform -x schema_set=dev upgrade p002 2>&1 | Tee-Object $log -Append; $LASTEXITCODE
   uv run python -m alembic --name tenant -x schema_set=dev upgrade 0004 2>&1 | Tee-Object $log -Append; $LASTEXITCODE
   uv run python -m alembic --name tenant -x schema_set=dev upgrade 0005 2>&1 | Tee-Object $log -Append; $LASTEXITCODE
   uv run python -m alembic --name tenant -x schema_set=dev upgrade 0006 2>&1 | Tee-Object $log -Append; $LASTEXITCODE
   ```

   Each command must end with `0`. Where the platform history is already past `p002`, its command changes nothing.

   `uv run python -m clinic.entrypoints.migrate --schema-set dev` does the same in one go, always to the newest revision
   of both histories. Use it once the newest revision is the one you mean to release.

3. Read the fingerprint report of `0004`: [How to read the fingerprint report](#how-to-read-the-fingerprint-report).

4. Check that the platform schema holds no patient data:

   ```powershell
   uv run python scripts/lint_platform_schema.py --schema-set dev
   ```

### Gate G2, before R0.2

All four must hold. Record each with its date in the release notes.

| Check | How |
|---|---|
| Fingerprints are equal | `ok` is `True` for `0004`, see [the report](#how-to-read-the-fingerprint-report) |
| The Phase 1 backend suite gives the same result as a baseline from the same day (P2-S05-AC4) | `uv run python -m pytest`, before and after. Tests use the `test` schema set only |
| The 38-scenario evaluation gives the same result as that baseline | `uv run python -m pytest -m eval tests/integration/test_agent_eval.py`, before and after. It calls the real model |
| N0 has run for 7 days with no `tenant_context_missing` event | The command below prints `0`, over logs that cover all 7 days |

```powershell
(Get-ChildItem ../../logs -Filter *.log | Select-String -SimpleMatch 'tenant_context_missing').Count
```

`scripts/start.ps1` writes new log files at every start, so copy `logs\*.log` away before each restart during the 7
days. Otherwise the count covers only the time since the last start.

### Rollback of R0.1

Put the code back first, then the schema. N0 needs the tenant columns; Phase 1 code works with and without them.

**Decide about new rows first.** `0004` also created the tables `outbox_events`, `webhook_inbox`, `consumed_events`,
`idempotency_keys`, `scheduled_jobs` and `dead_letters`. If N0 has written to them, the last downgrade stops with the
counts, and it goes on only with an approved change record that accepts their loss (see [When a downgrade is
refused](#when-a-downgrade-is-refused)).

1. Deploy the Phase 1 code again.
2. Downgrade one revision at a time, newest first:

   ```powershell
   uv run python -m alembic --name tenant -x schema_set=dev downgrade 0005 2>&1 | Tee-Object $log -Append; $LASTEXITCODE
   uv run python -m alembic --name tenant -x schema_set=dev downgrade 0004 2>&1 | Tee-Object $log -Append; $LASTEXITCODE
   uv run python -m alembic --name tenant -x schema_set=dev downgrade 0003 2>&1 | Tee-Object $log -Append; $LASTEXITCODE
   ```

3. Read the fingerprint report of the `0004` downgrade. `ok` must be `True`.
4. Check `/readyz` on the Phase 1 application. It must answer 200 within 5 s.

Leave the platform history where it is. Phase 1 code does not read it.

To stop in the middle is safe only between two commands: at `0005`, `0004` and `0003` the schema is complete.

### Prove the rollback before production

On a **copy** of the Phase 1 data at `0003`, never on the live schema. The script upgrades to `0006`, downgrades to
`0003` and compares every table, both sequences and every schema object. It refuses `ENV=production`, and it needs the
schema's name as a confirmation. It tests no row written by N0 in between:

```powershell
uv run python scripts/rollback_proof.py --schema-set test --confirm clinic_test --out ../../logs/rollback-proof.json
```

Exit code 0 means proved, 1 not proved, 2 refused before any change. Add `--readyz-url http://127.0.0.1:8000/readyz` to
have it wait for the Phase 1 application as well. `clinic_test` is emptied by every test run, so copy the data in just
before, and empty the copy afterwards.

## R0.2: tenant policies beside the permissive ones

Enter when G2 is green and `infrastructure/db/bootstrap_phase2.sql` has run on the database: it creates the roles that
`0007` names.

```powershell
uv run python -m alembic --name tenant -x schema_set=dev upgrade 0007 2>&1 | Tee-Object $log -Append; $LASTEXITCODE
```

- **What changes:** the tenant policies stand beside `app_access`, which still decides for the application.
- **If it fails:** `0007` is one transaction, so nothing has changed and there is no mark. Run it again.
- **Gate before R0.3:** the full CI suite passes on a branch that also contains `0008` and `0009`.
- **Rollback:** the same command with `downgrade 0006`. It touches no row and is never refused.

## R0.3: tenant isolation enforced

**`0008` and `0009` do not exist yet. Do not run this section.** The design (data LLD 4.2, 4.5):

- **Enter when:** the R0.2 gate is green.
- **Steps:** upgrade to `0008`, which drops the permissive policies, then to `0009`, which forces row security and takes
  `tenant_id` from the context. After `0008`, any code path that sets no tenant fails.
- **Gate G3:** the isolation suite (P2-S10) is green, and **no second tenant is created before every cluster is at
  `0009`**.
- **Rollback:** downgrade to `0008`, then to `0007`, only while tenant 1 is the only tenant. After that it is refused.

## How to read the fingerprint report

`0004` hashes every Phase 1 column of the 15 clinic tables before and after its change, in both directions, and prints
one line. This shows the result from the log:

```powershell
Get-Content $log | Where-Object { $_.StartsWith('{"report": "phase1_fingerprint"') } | ConvertFrom-Json |
    Select-Object revision, step, ok, @{n='changed'; e={$_.changed_tables -join ', '}},
        @{n='other tenants'; e={$_.other_tenant_tables -join ', '}}
```

| Field | Meaning |
|---|---|
| `ok` | `True`: every count and hash is equal and no row reads another tenant. `False` never reaches a finished run: the revision raises and rolls back |
| `changed_tables` | Tables whose row count or hash differs. Must be empty |
| `other_tenant_tables` | Tables with a row of a tenant other than tenant 1. Must be empty |
| `tables` | Per table: `rows_before`, `rows_after`, `hash_before`, `hash_after`, `other_tenant_rows` |

To see each table:

```powershell
(Get-Content $log | Where-Object { $_.StartsWith('{"report": "phase1_fingerprint"') } | Select-Object -Last 1 |
    ConvertFrom-Json).tables | Format-Table table, rows_before, rows_after, other_tenant_rows
```

- **If `ok` is `False`,** nothing was changed, because `0004` is one transaction. Do not run it again. Something wrote
  to a table past the lock or the code has a fault: keep the log and hand it to the database engineer.
- **Two reports from different days may differ.** Rows written in between change the hash. That is not data loss.
- `0005` and `0006` change no row. They print `tenant_keys` and `tenant_fks` reports, with each statement and its
  milliseconds. Use them to see what blocked.

## When a downgrade is refused

A refusal happens before the first change, prints counts only and leaves the schema complete.

| Message | Why | What to do |
|---|---|---|
| `0005 downgrade refused: rows of 2 tenants …` | Phase 1's keys are unique across the whole table. With a second tenant they would mix tenants | No flag overrides this. Move or erase the other tenants first, or stay on this release |
| `0004 downgrade refused: other tenants' rows are in the Phase 1 tables …` | Without `tenant_id` those rows would become tenant 1's | As above. No flag overrides this |
| `0004 downgrade refused: rows this revision did not create exist …` | Its own new tables hold rows, for example events | With an approved change record: the same command with `-x allow_data_loss=0004`. **The rows are deleted** |
| `p001` to `p005 downgrade refused …` | Platform rows would be deleted | As above, with that revision's name. No rollback in this runbook needs it |

The `0006` downgrade has no refusal. An **upgrade** to `0006` is refused when a row points to another tenant's row, or
when a tenant has rows but no `organisations` row. The message names the key and the count. Correct the data, then run
it again.

## A run that stopped part way

`0004` is one transaction: if it fails, no row and no table has changed. Run it again when the cause is gone.

`0005` and `0006` commit step by step, so that no lock is held for long. If one stops, the schema is between two
revisions while the version still shows the old one. Such a run leaves a mark, and every command that would change the
schema then fails without changing anything. The last line of the error says what to run, for example:

```text
refused: the downgrade 0005 to 0004 stopped part way, so the schema is between the two revisions. Nothing was
changed. Finish it with `downgrade 0004`, then run this command again.
```

### What to do

1. Find the cause in the log. `canceling statement due to lock timeout` means that another session used the table: wait
   for it, or end it. A network error needs nothing.
2. If the window or the process was closed, make sure that the old run is really gone before you start a new one:

   ```powershell
   Get-CimInstance Win32_Process -Filter "Name='python.exe'" | Where-Object CommandLine -match 'alembic' |
       Select-Object ProcessId, CreationDate, CommandLine
   ```

   Migrations of the test schemas show up here too: read the command line. A statement the server had already started
   can go on for a while after its client is gone, at most 15 minutes (`statement_timeout`).

3. Run the same command again. It skips the finished steps and goes on. This is safe as often as needed.
4. Check with `current` that the report says `"unfinished": null`.

### Undo an upgrade that cannot be finished

Only for an upgrade, when the same step fails every time and you must go back. Example for `0005`; for `0006` use `0006`
and `0005`:

```powershell
uv run python -m alembic --name tenant -x schema_set=dev stamp 0005
uv run python -m alembic --name tenant -x schema_set=dev downgrade 0004 2>&1 | Tee-Object $log -Append; $LASTEXITCODE
```

`stamp` writes the version only. It does not repair the schema and does not remove the mark; the downgrade does both.
Use `stamp` only here, or when the error message tells you to.

A stopped **downgrade** has no undo. Finish it, then upgrade again.

### Special cases

- **The stopped `0005` downgrade now says `0005 downgrade refused`.** A second tenant's rows arrived after it stopped.
  Move or erase them first; until then neither direction runs.
- **`0006 upgrade refused: revision 0005 is incomplete`.** The version says `0005`, but the schema does not have it, for
  example after a manual `stamp`. Run `downgrade 0004`, then upgrade again.
- **`the comment on alembic_version … cannot be read`.** Somebody changed the mark by hand. Stop and hand over to the
  database engineer. The mark is the table's comment: `unfinished migration: downgrade 0005 to 0004`. The log of the
  stopped run says which run it was.
- **Never clear the mark by hand to get past an error.** The next run would succeed over missing keys, and nothing would
  report it.

## How long each step blocks

**To be repeated** on the final code before go-live. Measured on 15 December from the developer PC against the Mumbai dev
project, on a copy with 1,290 rows. The time of `0004` comes from the number of round trips, not from the number of rows,
so it should be shorter from inside AWS Mumbai. That is **not verified**: record it in the staging rehearsal.

| Step | What waits | Longest wait seen |
|---|---|---|
| `0004` upgrade | Reads and writes, all 15 tables | about 30 s |
| `0005` and `0006` upgrade | The tables of one statement at a time | 1.2 s |
| `0006` and `0005` downgrade | The tables of one statement at a time | 2.8 s |
| `0004` downgrade | Reads and writes, all 15 tables | about 48 s |

A second client read and wrote the tables during the run; the last column is the longest it waited. The network dropped
once during `0006`, and after that the client covered only the four busiest tables. A statement of `0005` or `0006` that
cannot get its lock within 3 s stops the run, which then has to be finished.

The whole upgrade from `0003` to `0006` took 128 s and the downgrade 150 s.

The application gives up on a statement after 10 s, so people see errors while `0004` runs. Announce a short maintenance
window for it, or run it when nobody books.

## What was run

Nobody has used this runbook on a staging environment yet.

| Commands | State on 17 December 2026 |
|---|---|
| Log file, exit code after `Tee-Object`, fingerprint report, per-table report, `tenant_context_missing` count, process list | Run in PowerShell 7 on this PC, on report lines that the revision's own report function printed from invented counts |
| Upgrade `0004` to `0006`, downgrade to `0003`, `rollback_proof.py` | Run on 15 December on a copy of the dev data in a test schema: proved, all 15 tables equal. That was before the mark for stopped runs existed, so it is **to be repeated** |
| `current`, and finishing a stopped run: `upgrade head` refused, `downgrade 0004`, `upgrade head` | Run on 17 December on a test schema where a killed process had left the mark of a `0005` downgrade |
| `stamp`, the undo of an upgrade, and the refusals of this runbook's `0005` and `0006` cases | Run by `apps/backend/tests/integration/test_unfinished_migrations.py` on a test schema |
| `clinic.entrypoints.migrate`, `lint_platform_schema.py` | Run on 17 December with `--schema-set test`: both exit 0 |
| The Phase 1 suite and the evaluation against a same-day baseline, the 7-day count | **Not run.** They belong to gate G2 |
| Everything with `-x schema_set=dev`, and the deploy steps | **Not run** for this runbook. The release does them |
| R0.2 | **Not run** for this runbook |
| R0.3 | **Cannot be run.** The revisions do not exist |

The commands that were run used the worktree's Python instead of `uv run`.
