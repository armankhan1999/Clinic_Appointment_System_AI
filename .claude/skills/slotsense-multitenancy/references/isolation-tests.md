# Cross-tenant test pattern

Every story with tenant data has acceptance criteria of the form "a user of tenant A can never see or
change tenant B's data", and `NFR-SEC-6` requires 0 cross-tenant reads or writes with every tenant table
and tenant-scoped endpoint in the isolation suite. These tests prove it. They run in `uv run pytest -q`
against Postgres with RLS on, connected as the app role (`clinic_test_app`), never as the migrator. The
CI suites below are defined in LLD 2.8; the QA engineer owns the shared suite (P2), and each story adds
its rows.

## The three CI suites (LLD 2.8)

| Suite | What it asserts |
|---|---|
| Catalog | Every table in `clinic` and `analytics` has `tenant_id uuid NOT NULL`, RLS enabled and forced, a `tenant_isolation` policy and an index whose first column is `tenant_id`; every foreign key to a tenant table includes `tenant_id`; every `SECURITY DEFINER` function sets `search_path = ''` and is not executable by PUBLIC; the T6 (not forced) exception list matches exactly |
| Behaviour | Seed tenants A and B; for every table, as the app role with A's context: SELECT returns no B rows; INSERT with B's id fails with SQLSTATE 42501; UPDATE or DELETE of B's rows affects zero rows; with no context any statement fails with 42501; the checkpointer cannot read B's thread; each T6 function returns only its key's row |
| Plan | EXPLAIN of the hottest queries (slot search, inbox, appointment list) shows index scans with the tenant predicate and no sequential scan on tables above 10,000 rows |

## The levels each story covers

| Level | What to prove | How |
|---|---|---|
| SQL under the app role | B's rows invisible with A's context; writing B's `tenant_id` fails with 42501; no context fails with 42501 | Raw `text()` queries inside a tenant unit of work and a plain transaction |
| Application service | Lookup by B's id returns not found; list and search return only A's rows; update and delete of B's id change nothing | Call the use case with A's unit of work and B's ids |
| API | Every endpoint with an id in the path or body answers 404 for B's object and for an out-of-scope branch's object inside A (never 200 or 403, `P2-S10-AC2`, `E13-S02-AC6`); lists never include them; a role without the permission gets 403 (`P3-S05-AC3`) | HTTP client with A's session against B's ids and another branch's ids |
| Worker | A message with A's tenant referencing B's entity does nothing and is logged with ids only; a message without `tenant_id` goes to the DLQ | Call the handler directly |
| Cache, S3, vectors, checkpoints | A cannot read B's cache entry, presign B's key, retrieve B's chunks or load B's thread | Call the accessor with A's context and B's identifiers |
| UI (Playwright) | Switching user or tenant clears client caches; B's ids typed into URLs show a not-found state | e2e spec with two seeded tenants |

## Fixtures (sketch; adapt to `apps/backend/tests/integration/conftest.py`)

```python
from uuid import UUID, uuid7

import pytest
from sqlalchemy import text
from sqlalchemy.exc import ProgrammingError

INSUFFICIENT_PRIVILEGE = "42501"  # RLS violation and the missing-context error of clinic.current_tenant_id()


@pytest.fixture
async def two_tenants(test_session_factory) -> tuple[UUID, UUID]:
    """Create tenants A and B with one patient and one appointment each (through factories)."""
    tenant_a, tenant_b = uuid7(), uuid7()
    ...  # insert through the platform service, then seed each inside its own tenant unit of work
    return tenant_a, tenant_b


async def test_rls_hides_other_tenant_rows(test_session_factory, two_tenants):
    tenant_a, tenant_b = two_tenants
    async with tenant_transaction(test_session_factory, tenant_a) as session:
        rows = await session.execute(
            text("select count(*) from appointments where tenant_id = :b"), {"b": str(tenant_b)}
        )
        assert rows.scalar_one() == 0


async def test_rls_rejects_write_into_other_tenant(test_session_factory, two_tenants):
    tenant_a, tenant_b = two_tenants
    with pytest.raises(ProgrammingError) as caught:
        async with tenant_transaction(test_session_factory, tenant_a) as session:
            await session.execute(
                text("insert into doctors (id, tenant_id, name, specialty) values (:id, :b, 'Test', 'Test')"),
                {"id": str(uuid7()), "b": str(tenant_b)},
            )
    assert caught.value.orig.sqlstate == INSUFFICIENT_PRIVILEGE


async def test_no_tenant_context_fails_closed(test_session_factory, two_tenants):
    with pytest.raises(ProgrammingError) as caught:
        async with test_session_factory() as session, session.begin():
            await session.execute(text("select count(*) from appointments"))
    assert caught.value.orig.sqlstate == INSUFFICIENT_PRIVILEGE
```

Why `ProgrammingError`: in the installed SQLAlchemy 2.1.6 asyncpg adapter, asyncpg's
`SyntaxOrAccessError` family (which includes `InsufficientPrivilegeError`, SQLSTATE class 42) is translated
to `ProgrammingError` (`sqlalchemy/dialects/postgresql/asyncpg.py:1054-1063`), and the adapted error
carries `sqlstate` (`:983-986`). Assert on the SQLSTATE, never on a broad `Exception` or on message text.
Confirm both in your test run; if the helper or the driver changes, fix the assertion to the new evidence,
not by loosening it.

## Parametrise API coverage

Keep one table of "endpoints that take an object id" per context and parametrise the API test over it.
The LLD's `@endpoint(...)` route metadata (LLD 6.2) lists every route; a test that walks the route table
and fails on any tenant-scoped route missing from the isolation table makes a new endpoint without a
cross-tenant test fail CI.

## What a failing isolation test means

Stop the task. Do not mark anything done, do not loosen the test. Report it to the user and the security
engineer as a potential A01:2025 / API1:2023 defect.
