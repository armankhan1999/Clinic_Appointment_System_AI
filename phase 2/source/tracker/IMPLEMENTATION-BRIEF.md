# Implementation brief for every Phase 2 build agent (binding)

Repository: `C:\Users\Arman\Desktop\My Brother Projects\clinic-appointment-agent` (branch `dev`; never `main`; never push).
You are building SlotSense AI Phase 2 for real: production code with tests, on the current codebase, task by task from the tracker.

## Decisions already made by the user (15 Dec 2026)
- Everything runs locally. No CI/CD, Docker, Terraform or cloud setup now. Where a task mixes local work with cloud work, build the local part behind the designed interface and say which part is deferred.
- Database: the current dev Supabase project. Schemas `clinic` (dev) and `clinic_test` (tests) exist; new schemas get a `_test` twin exactly as data LLD section 2 says (`platform`/`platform_test`, `agent_state`/`agent_state_test`, `analytics`/`analytics_test`). Migrations go through Alembic as the project already does (`apps/backend/migrations/`); you may inspect the database with the Supabase MCP tools, but schema changes are Alembic migrations, never ad-hoc SQL.
- AWS services are local adapters behind the designed ports: staff sign-in with server sessions plus email-OTP MFA (Cognito later), Postgres outbox plus a worker (SQS later), in-process cache and rate limits (Valkey later), files on local disk under a configured directory (S3 later), a local key file for envelope encryption (KMS later). Never hard-code values: configuration comes from environment variables in `config.py` and `.env.example`.
- AI: the existing Gemini API key behind the LLM adapter (Vertex AI later). Vector search: pgvector in Postgres.
- Tests run as `uv run python -m pytest` (the pytest.exe launcher is blocked by Windows Application Control; do not change any security setting).
- Ask before adding any new dependency: stop and report the package, why, and its maintenance status instead of adding it.

## Read before you build
1. The tracker rows for your tasks: `phase 2/source/tracker/tasks-t*.json` (id, story, layer, title, detail, depends_on, acs).
2. Each story and its acceptance criteria: `phase 2/source/backlog/part-*.json`.
3. The design sections the task names: `phase 2/SlotSense-AI-Phase-2-LLD.html` (data 1-5, backend 6-11, frontend 12-13), `phase 2/SlotSense-AI-Phase-2-HLD.html`, `phase 2/SlotSense-AI-Phase-2-Security-Architecture.html` (controls CTL-nn). The fragments are easier to grep: `phase 2/source/lld/data|backend|frontend/part-*.html`, `phase 2/source/hld/`, `phase 2/source/security/`.
4. The skills for your role in `.claude/skills/` and your agent file in `.claude/agents/` (for example `slotsense-database-engineer.md`, which lists its skills). Always read `slotsense-delivery`, `slotsense-multitenancy` and `slotsense-security`.
5. The existing code you change, and every caller of it (search before editing).

## How you work each task
- Restate the goal and the impact on existing behaviour in one short paragraph in your report.
- Test first: write the failing test, run it, see it fail for the right reason, then implement.
- Keep Phase 1 working: run the full backend suite before your first change and after your last; any test that passed before and fails after is a regression you must fix. Report both counts.
- Checks before you say a task is done (backend): `uv run ruff check`, `uv run ruff format --check`, `uv run python -m mypy`, `uv run python -m pytest -q` (from `apps/backend`). mypy runs from its pure-Python build in this machine's venv (the compiled one is blocked by Application Control; approved by the user); do not reinstall it. Frontend (if touched): `npm run lint`, `npx tsc --noEmit`, `npm run test`, `npm run build` (from the app folder).
- Migrations: reversible (upgrade and downgrade both written and run), lock-safe (data LLD 4.1 rules), applied to `clinic_test` first, then `clinic`; never drop or rename a column or table, or delete data, without the coordinator's written approval.
- Security on every change: tenant from session/channel/job only, FORCE RLS, authorization on every endpoint, input validated, parameterised SQL, no secrets or personal data in logs, audit rows for every business write and security event, RFC 9457 problem details with UPPER_SNAKE codes.
- No dummy, static or hard-coded data in application code. Seed or fixture data lives only in `scripts/` or `tests/`.
- Do not refactor or rename unrelated code. List ideas in your report instead.

## Tracker and commits (only after the checks pass)
- Update each task you finished: `python "phase 2/source/tracker/update_status.py" set <task ids> --status done --commit <short sha> --note "<evidence: tests and counts>"`. A task you could not finish is `doing` or `blocked` with the reason; a task that is cloud-only is `deferred` with the reason. Never mark done without passing tests.
- Commit on `dev` with Conventional Commits; body lists `Tasks: ...` and ends with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. Write the message to a file and use `git commit -F`. Stage only the files you changed. Commit the tracker update (`phase 2/source/tracker/status.json` and the re-rendered `phase 2/SlotSense-AI-Phase-2-Task-Tracker.html`) in the same commit or right after.
- Never run `git push`, never touch `main`.

## Report back
Tasks done (ids), tasks not done with reasons, files changed, the exact check commands and their result lines (test counts before and after), migrations applied (revision ids, both schemas), anything you could not verify, and any design or backlog conflict you found (do not silently change the design: say what you did and why).
