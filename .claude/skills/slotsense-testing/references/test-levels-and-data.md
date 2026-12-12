# Test levels, fixtures and data rules

## Backend (`apps/backend`, pytest)

Configuration (`apps/backend/pyproject.toml`, read 12 Dec 2026): `asyncio_mode = "auto"`; `addopts = "-ra
--strict-markers -m \"not live and not eval\""`; markers `integration`, `live`, `eval`;
`filterwarnings = ["error"]`; `pythonpath = ["scripts"]`.

Fixtures (`tests/integration/conftest.py`):
- `settings`: refuses `ENV=production` ("they truncate the test schema").
- `migrated`: runs `alembic -x schema=<test schema> upgrade head` once.
- `test_engine` (`DbTarget.test`, role `clinic_test_app`) and `migrator_engine` (`DbTarget.migrator`).
- `clean_db`: truncates every table `RESTART IDENTITY CASCADE` and resets `appointment_ref_seq`.
- `session_factory`: sessions as the app role.
- `api_harness.py`: in-process staff API client with the real app, the real test schema and real cookies.
- `factories.py`: synthetic rows; phones in the fictional range +1 202-555-01xx.

Unit tests (`tests/unit`): pure functions and classes with no I/O; LLM doubles in `agent_doubles.py`
(`ScriptedLLM`, `SlowLLM`). Unit tests never open a database connection.

Phase 2 additions to the fixtures (build them once, in P2, and reuse):
- `tenant_a`, `tenant_b` factories creating a tenant, branch, plan and staff of each role.
- A context helper that sets the tenant for a transaction exactly as the app does, so tests exercise RLS.
- A second app-role connection with no tenant set, to prove queries fail closed.
- Per-provider fake servers (WhatsApp, Razorpay, ABDM, HIS) that sign payloads like the real provider.

## Contract tests from the OpenAPI document

Phase 1 serves `/api/v1/openapi.json` only when `ENV=development` (`apps/backend/src/clinic/api/app.py:130`;
`tests/unit/test_api_health.py:86`, `:91`). Phase 2 publishes OpenAPI 3.1 generated from FastAPI with
RFC 9457 problem details (ADR-222). Build the contract tests from the document the app generates in the
test process, so they do not depend on the served URL:
- Enumerate every operation; each one must appear in the cross-tenant suite (P2-S10-AC2) and in the
  authorisation matrix, or the coverage check fails.
- For each mutating operation, write and then assert the audit row (actor, tenant, action, entity,
  before/after hash, request ID, IP, user agent) (NFR-OBS-4).
- Error responses are `application/problem+json` with the stable `code` the criterion names.
- A change to the committed document that removes or renames a field is a breaking change: it needs the
  owner's agreement and a versioning decision, never a silent update of the snapshot.
- Contract-testing tools (for example schema-driven fuzzers) are not chosen; adding one is a new
  dependency that needs the user's approval.

## Frontends (Vitest + Playwright)

- Unit and component tests: `npm run test` (`vitest run`) in each app.
- End to end: `npm run test:e2e` (`playwright test`), against the real running stack. Details in
  [playwright-and-a11y.md](playwright-and-a11y.md).

## Choosing the level

| Question | Level |
|---|---|
| Is it a calculation or rule with no I/O? | Unit |
| Does it read or write the database, enforce RLS, or depend on SQL constraints? | Integration |
| Does it cross the HTTP boundary (auth, CSRF, error format, headers)? | Integration through `api_harness.py` |
| Does a person see or click it? | E2E, plus unit tests for its logic |
| Does a model decide anything in it? | Unit with a fake model, plus eval scenarios |

Prefer the lowest level that can prove the criterion; but tenant isolation, authorisation and
concurrency are always proven at integration level or above, never with mocks.

## Test data rules

- Synthetic only. Names from a fixed fictional list, phones from the fictional range already used,
  ABHA-like and UHID-like values generated to the tenant's format but marked as test data.
- No real hospital names or doctor names in fixtures or screenshots.
- Times: store and assert in UTC; build cases in the tenant's time zone around midnight, month ends and
  the IST offset (Phase 1 eval scenarios pin the clock to Monday 7 Jan 2030 08:00 IST).
- Languages: include Hindi (Devanagari) and at least one other enabled script in text-handling tests.
- Personal-data redaction tests use values that look real in shape but fail checksums where one exists.
- Seed data for local demos lives only in seed scripts (`apps/backend/scripts/seed.py`), never in tests or
  application code.

## Evidence

Quote the command and the summary line (for example `418 passed`), never "tests pass". If the suite cannot
run on this machine (Windows Application Control has blocked `uv run pytest` before), report Not verified
with the exact error; static counts of `def test_` are static evidence only.
