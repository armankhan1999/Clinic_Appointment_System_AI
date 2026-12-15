"""P2-S02-AC2 and AC3 against Postgres with forced row-level security, as the app role.

Covers P2-S02-T01 and P2-S02-T03 (backend LLD 6.4; data LLD 2.4, 2.6, 2.8). Needs revision 0004, which
creates `current_tenant_id()` in the tenant schema (data LLD 2.4, 4.3). The Phase 1 tables keep their
permissive policies until revision 0008 (data LLD 4.5), so this module creates one probe table with the T1
policy (data LLD 2.5) as clinic_migrator and drops it afterwards.
"""

import asyncio
import json
import re
from collections.abc import AsyncIterator
from typing import Any
from uuid import UUID, uuid7

import httpx
import pytest
from sqlalchemy import Connection, event, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine

from clinic.api.app import create_app
from clinic.config import DbTarget, SchemaSet, Settings
from clinic.db.session import connect_args
from clinic.observability import configure_logging
from clinic.shared.db import POOLED_ROUTE, DbRouter, UnitOfWork, is_missing_tenant_context
from clinic.shared.tenancy import Actor, TenantContext, current_tenant, tenant_scope

TENANT_A = UUID("00000000-0000-7000-8000-0000000000a1")
TENANT_B = UUID("00000000-0000-7000-8000-0000000000b2")
INSUFFICIENT_PRIVILEGE = "42501"
_IDENTIFIER = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")
# Twenty units of work queue for the one connection; each costs several round trips to the remote database,
# so the last one waits far longer than the app's 10 s pool timeout allows. The wait is not what is tested.
QUEUE_WAIT_S = 120.0


def context(tenant_id: UUID, request_id: str = "req-integration-01") -> TenantContext:
    return TenantContext(
        tenant_id=tenant_id,
        actor=Actor(kind="system", audit_id="tests.unit_of_work"),
        source="job",
        request_id=request_id,
    )


def sqlstate(exc: DBAPIError) -> Any:
    return getattr(exc.orig, "sqlstate", None)


@pytest.fixture(scope="module")
async def probe(settings: Settings, migrator_engine: AsyncEngine) -> AsyncIterator[str]:
    """A tenant table with the T1 policy, owned by clinic_migrator and bound by FORCE."""
    schema, app_role = settings.db_test_schema, SchemaSet.named(settings, "test").app_role
    for name in (schema, app_role):
        assert _IDENTIFIER.fullmatch(name), name
    table = f'"{schema}".tenant_context_probe'
    tenant = f'(select "{schema}".current_tenant_id())'
    # Identifiers passed the check above; every value in the tests is a bound parameter.
    statements = (
        f"drop table if exists {table}",
        f"create table {table} (id uuid primary key,"
        f' tenant_id uuid not null default "{schema}".current_tenant_id(), label text not null)',
        f"alter table {table} enable row level security",
        f"alter table {table} force row level security",
        f"create policy tenant_isolation on {table} as permissive for all to {app_role}"
        f" using (tenant_id = {tenant}) with check (tenant_id = {tenant})",
    )
    async with migrator_engine.begin() as conn:
        for statement in statements:
            await conn.execute(text(statement))
    try:
        yield table
    finally:
        async with migrator_engine.begin() as conn:
            await conn.execute(text(f"drop table if exists {table}"))


@pytest.fixture
async def probe_table(probe: str, migrator_engine: AsyncEngine) -> str:
    async with migrator_engine.begin() as conn:
        await conn.execute(text(f"truncate table {probe}"))
    return probe


@pytest.fixture
def as_tenant_one() -> None:
    """Overrides the suite's tenant 1 scope: these tests set the tenant, or leave it out, themselves."""


@pytest.fixture
async def router(settings: Settings, migrated: None) -> AsyncIterator[DbRouter]:
    """The app role over a pool of exactly one connection, so every transaction shares one server session."""
    target = DbTarget.test(settings)
    engine = create_async_engine(
        target.url(settings),
        pool_size=1,
        max_overflow=0,
        pool_timeout=QUEUE_WAIT_S,
        pool_pre_ping=True,
        hide_parameters=True,
        connect_args=connect_args(target, settings, statement_cache_size=settings.db_statement_cache_size),
        execution_options={"schema_translate_map": {None: target.schema}},
    )
    router = DbRouter(engine)
    yield router
    await router.dispose()


async def add_row(router: DbRouter, table: str, tenant_id: UUID, label: str) -> None:
    async with UnitOfWork(router, context(tenant_id)) as uow:
        await uow.session.execute(
            text(f"insert into {table} (id, label) values (:id, :label)"),  # noqa: S608  # checked identifier
            {"id": uuid7(), "label": label},
        )


async def connection_state(router: DbRouter) -> tuple[str | None, int]:
    """`app.tenant_id` and the server process id of the pooled connection, outside any unit of work."""
    async with router.engine_for(POOLED_ROUTE).connect() as conn:
        row = (
            await conn.execute(text("select current_setting('app.tenant_id', true), pg_backend_pid()"))
        ).one()
        await conn.rollback()
    setting: str | None = row[0]
    pid: int = row[1]
    return setting, pid


# --- P2-S02-AC2: the context is set first, per transaction, and ends at commit ---


async def test_the_first_statement_of_each_transaction_sets_the_tenant(
    router: DbRouter, probe_table: str
) -> None:
    await add_row(router, probe_table, TENANT_A, "warm-up")  # dialect start-up queries run on first connect
    statements: list[str] = []

    def record(_conn: Connection, _cursor: object, statement: str, *_: object) -> None:
        statements.append(" ".join(statement.split()).lower())

    sync_engine = router.engine_for(POOLED_ROUTE).sync_engine
    event.listen(sync_engine, "before_cursor_execute", record)
    try:
        async with UnitOfWork(router, context(TENANT_A)) as uow:
            await uow.session.execute(text(f"select count(*) from {probe_table}"))  # noqa: S608  # checked identifier
    finally:
        event.remove(sync_engine, "before_cursor_execute", record)
    assert len(statements) == 2
    assert re.match(
        r"select set_config\('app.tenant_id', \$1(::\w+)?, true\),"
        r" set_config\('app.actor', \$2(::\w+)?, true\),"
        r" set_config\('app.request_id', \$3(::\w+)?, true\)$",
        statements[0],
    ), statements[0]


async def test_interleaved_tenants_on_one_pooled_connection_see_only_their_own_rows(
    router: DbRouter, probe_table: str
) -> None:
    for tenant_id, label in ((TENANT_A, "a-1"), (TENANT_B, "b-1"), (TENANT_A, "a-2"), (TENANT_B, "b-2")):
        await add_row(router, probe_table, tenant_id, label)

    expected = {TENANT_A: ["a-1", "a-2"], TENANT_B: ["b-1", "b-2"]}
    pids: set[int] = set()
    for tenant_id in (TENANT_A, TENANT_B, TENANT_A, TENANT_B):
        async with UnitOfWork(router, context(tenant_id)) as uow:
            rows = (
                await uow.session.execute(
                    text(f"select tenant_id, label from {probe_table} order by label")  # noqa: S608  # checked identifier
                )
            ).all()
            pid = (await uow.session.execute(text("select pg_backend_pid()"))).scalar_one()
        assert {row.tenant_id for row in rows} == {tenant_id}
        assert [row.label for row in rows] == expected[tenant_id]
        # The value ended with the transaction: the same server session now has no tenant.
        setting, pid_after = await connection_state(router)
        assert setting in ("", None)
        assert pid_after == pid
        pids.add(pid)
    assert len(pids) == 1, "the test must run every transaction on one pooled connection"


async def test_concurrent_requests_of_two_tenants_through_one_connection_never_mix(
    router: DbRouter, probe_table: str
) -> None:
    await add_row(router, probe_table, TENANT_A, "a-1")
    await add_row(router, probe_table, TENANT_B, "b-1")

    async def request(tenant_id: UUID, number: int) -> tuple[UUID, set[UUID], str]:
        with tenant_scope(context(tenant_id, request_id=f"req-concurrent-{number:04d}")):
            async with UnitOfWork(router, current_tenant()) as uow:
                visible = {
                    row.tenant_id
                    for row in await uow.session.execute(
                        text(f"select tenant_id from {probe_table}")  # noqa: S608  # checked identifier
                    )
                }
                await asyncio.sleep(0)  # let the other tenant's request queue for the connection
                setting = (
                    await uow.session.execute(text("select current_setting('app.tenant_id')"))
                ).scalar_one()
        return tenant_id, visible, setting

    results = await asyncio.gather(*(request(TENANT_A if n % 2 else TENANT_B, n) for n in range(20)))
    for tenant_id, visible, setting in results:
        assert visible == {tenant_id}
        assert setting == str(tenant_id)


async def test_a_failed_unit_of_work_rolls_back_and_leaves_no_tenant(
    router: DbRouter, probe_table: str
) -> None:
    async def insert_then_fail() -> None:
        async with UnitOfWork(router, context(TENANT_A)) as uow:
            await uow.session.execute(
                text(f"insert into {probe_table} (id, label) values (:id, 'lost')"),  # noqa: S608  # checked identifier
                {"id": uuid7()},
            )
            raise RuntimeError("business rule failed")

    with pytest.raises(RuntimeError, match="business rule failed"):
        await insert_then_fail()
    async with UnitOfWork(router, context(TENANT_A)) as uow:
        count = (await uow.session.execute(text(f"select count(*) from {probe_table}"))).scalar_one()  # noqa: S608  # checked identifier
    assert count == 0
    setting, _ = await connection_state(router)
    assert setting in ("", None)


# --- P2-S02-AC3: without a context the database refuses reads and writes ---


async def test_a_read_without_a_tenant_context_fails_instead_of_returning_rows(
    router: DbRouter, probe_table: str
) -> None:
    await add_row(router, probe_table, TENANT_A, "a-1")  # the pooled connection has held a tenant before
    async with router.engine_for(POOLED_ROUTE).connect() as conn:
        with pytest.raises(DBAPIError) as caught:
            await conn.execute(text(f"select * from {probe_table}"))  # noqa: S608  # checked identifier
        await conn.rollback()
    assert sqlstate(caught.value) == INSUFFICIENT_PRIVILEGE
    assert is_missing_tenant_context(caught.value)


@pytest.mark.parametrize(
    ("statement", "claimed_tenant"),
    [
        # The column default calls the helper.
        ("insert into {table} (id, label) values (:id, 'no tenant')", False),
        # The policy's WITH CHECK calls the helper.
        ("insert into {table} (id, tenant_id, label) values (:id, :tenant_id, 'claimed')", True),
    ],
)
async def test_a_write_without_a_tenant_context_is_rejected(
    router: DbRouter, probe_table: str, statement: str, claimed_tenant: bool
) -> None:
    parameters: dict[str, UUID] = {"id": uuid7()}
    if claimed_tenant:
        parameters["tenant_id"] = TENANT_A
    async with router.engine_for(POOLED_ROUTE).connect() as conn:
        with pytest.raises(DBAPIError) as caught:
            await conn.execute(text(statement.format(table=probe_table)), parameters)
        await conn.rollback()
    assert sqlstate(caught.value) == INSUFFICIENT_PRIVILEGE
    assert is_missing_tenant_context(caught.value)


async def test_a_write_into_another_tenant_is_refused_and_is_not_a_missing_context(
    router: DbRouter, probe_table: str
) -> None:
    await add_row(router, probe_table, TENANT_B, "b-1")
    with pytest.raises(DBAPIError) as caught:
        async with UnitOfWork(router, context(TENANT_A)) as uow:
            await uow.session.execute(
                text(f"insert into {probe_table} (id, tenant_id, label) values (:id, :b, 'into b')"),  # noqa: S608  # checked identifier
                {"id": uuid7(), "b": TENANT_B},
            )
    assert sqlstate(caught.value) == INSUFFICIENT_PRIVILEGE
    assert not is_missing_tenant_context(caught.value)
    update = f"update {probe_table} set label = 'taken' where tenant_id = :b returning id"  # noqa: S608  # checked identifier
    delete = f"delete from {probe_table} where tenant_id = :b returning id"  # noqa: S608  # checked identifier
    async with UnitOfWork(router, context(TENANT_A)) as uow:
        updated = (await uow.session.execute(text(update), {"b": TENANT_B})).all()
        deleted = (await uow.session.execute(text(delete), {"b": TENANT_B})).all()
    assert (updated, deleted) == ([], [])


async def test_the_api_answers_a_query_without_context_with_tenant_context_missing(
    settings: Settings, router: DbRouter, probe_table: str, capsys: pytest.CaptureFixture[str]
) -> None:
    await add_row(router, probe_table, TENANT_A, "+12025550150")  # synthetic value that must not leak
    session_factory = async_sessionmaker(router.engine_for(POOLED_ROUTE), class_=AsyncSession)

    async def ready() -> bool:
        return True

    app = create_app(
        settings.model_copy(update={"env": "test"}), readiness=ready, session_factory=session_factory
    )

    @app.get("/probe/rows/{row_id}")
    async def rows(row_id: str) -> list[str]:
        async with session_factory() as session:  # a Phase 1 style path: no unit of work, no context
            result = await session.execute(text(f"select label from {probe_table}"))  # noqa: S608  # checked identifier
            return [str(label) for label in result.scalars()]

    configure_logging("INFO")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as c:
        response = await c.get("/probe/rows/0193f6c2", headers={"X-Request-ID": "req-ac3-000001"})

    assert response.status_code == 500
    assert response.headers["content-type"] == "application/problem+json"
    assert response.json()["code"] == "TENANT_CONTEXT_MISSING"
    assert "2025550150" not in response.text
    events = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.startswith("{")]
    [missing] = [e for e in events if e["event"] == "tenant_context_missing"]
    assert (missing["route"], missing["source"], missing["request_id"]) == (
        "/probe/rows/{row_id}",
        "database",
        "req-ac3-000001",
    )
    # The failed request left the pooled connection usable and without a tenant.
    setting, _ = await connection_state(router)
    assert setting in ("", None)
