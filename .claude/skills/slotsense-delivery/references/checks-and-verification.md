# Checks and live verification

Run checks exactly as `.github/workflows/ci.yml` runs them. A check you ran differently (for example
`uv run mypy src` instead of `uv run mypy`) is not evidence: CI type-checks `tests/` and `migrations/`
too (`apps/backend/pyproject.toml:60-65`).

## Backend (`apps/backend`)

```powershell
cd apps/backend
uv sync --locked
uv run ruff check
uv run ruff format --check
uv run mypy
uv run alembic -x schema=clinic_test upgrade head
uv run pytest -q
uv run python -m pip_audit --skip-editable
```

- `uv run pytest -q` runs unit and integration tests; `live` and `eval` markers are excluded by default
  (`pyproject.toml:35`). Run `-m live` or `-m eval` only when the task needs it and the user agrees: they
  call real Gemini and Telegram and use paid or rate-limited quota.
- Integration tests use schema `clinic_test` and role `clinic_test_app` and truncate tables
  (`tests/integration/conftest.py`). They refuse `ENV=production`. Never point them at a shared or
  production database.
- `filterwarnings = ["error"]` (`pyproject.toml:41`): a new warning fails the suite. Fix the cause.
- Migration reversibility is tested by `tests/integration/test_migrations.py` (upgrade, downgrade to base,
  upgrade). Update `EXPECTED_TABLES` in `tests/integration/test_schema.py` (imported by the migration
  test) when you add a table.

## Frontends (`apps/web`, `apps/site`, and later `apps/patient`, `apps/ops`)

```powershell
npm ci             # in the repository root: npm workspaces, one lockfile
cd apps/web
npm run lint
npx tsc --noEmit
npm run test
npm run build
npm audit --omit=dev --audit-level=high
npm run test:e2e   # Playwright against the real running stack
```

Changed `packages/*`? Run `npm run lint`, `npm run typecheck` and `npm run test` in that package, then the checks
of every app that uses it.

`apps/web` Playwright tests run against the real stack with the seed loaded, one worker, desktop and
tablet projects (`apps/web/playwright.config.ts`). CI runs Playwright only for `apps/site`
(`ci.yml:124-127`), so for `apps/web` you must run it yourself.

## Starting the stack for a live check (Windows dev PC)

```powershell
pwsh scripts/start.ps1 -WebPort 3100
# API readiness (API_PORT=8010 on this PC, decision D-27)
Invoke-RestMethod http://127.0.0.1:8010/readyz
pwsh scripts/stop.ps1
```

- Port 3000 on the dev PC belongs to another program, so the dashboard runs on 3100.
- `start.ps1` refuses to run while `logs\stack.pids` exists. Archive old logs only after `stop.ps1`.
- `/readyz` gives up after 5 s (`apps/backend/src/clinic/api/app.py:39`). The Paris dev database has taken
  more than 5 s to connect; if readiness fails, time a fresh connection and report it instead of changing
  the timeout.
- Stopping a background shell does not stop its `python.exe`/`node.exe` children. Find the exact PIDs
  (`Get-CimInstance Win32_Process` filtered on the command line, `Get-NetTCPConnection -LocalPort N`) and
  stop only those.

Once AWS environments exist (P1), live checks for deployed changes run against `dev` or `staging`, never
`prod`, following the runbook the devops engineer writes.

## What the live check covers

For anything a user or a client can see or call:

1. Walk the full flow, including invalid input, a permission failure and a cross-tenant attempt.
2. Browser console: no errors or warnings.
3. Network: request payloads, response bodies, status codes, headers (`X-Request-ID`, security headers,
   `Cache-Control: no-store` on API responses) and timing against the NFR budget.
4. Database: the rows changed exactly as expected, with the right `tenant_id`, an audit row and any
   metering event. Use read-only queries on the dev database (psql or the Supabase MCP `execute_sql`).
5. Logs: the request's log lines carry `request_id` and `tenant_id` and no personal data.

## When a check cannot run

Report it as **Not verified** with the exact error, keep the task In review, and log it in the tracker.
Examples seen on this PC: Windows Application Control blocking `uv run pytest` (os error 4551) and a
database connect slower than the readiness timeout. Do not bypass the block; report static evidence
(for example a count of `def test_` lines) only as static evidence, never as "passing".

## Credentials

Never print secrets or `.env` values. When you must check that a variable is set, print key names or
counts only.
