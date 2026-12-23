"""P6-S02-AC3: a tenant in a rollout's cohort uses its routing version, the others keep the shipped one; a
registered hash that is not the file this process has is never used (P6-S02-T03; p005 registry)."""

import uuid

from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession, async_sessionmaker

from clinic.assistant.infra.routing_cohorts import RoutingCohorts
from clinic.assistant.prompts.registry import hashes
from clinic.assistant.prompts.routing import ROUTING_KEY, load_routing
from clinic.config import Settings
from clinic.shared.db.unit_of_work import UnitOfWork
from clinic.shared.tenancy import TenantContext

from ..conftest import TEST_ACTOR
from ..test_platform_identity import add_operator, sign_in, two_tenants
from ..test_platform_prompts import APPROVE, REGISTER, REPORT, START, owner

__all__ = ["owner"]  # the fixture this module uses


async def approved_routing(
    conn: AsyncConnection, operator: uuid.UUID, version: int, sha256: bytes
) -> uuid.UUID:
    version_id = uuid.uuid7()
    await conn.execute(
        REGISTER,
        {
            "id": version_id, "key": ROUTING_KEY, "version": version, "sha256": sha256,
            "source": f"assistant/prompts/{ROUTING_KEY}/v{version:03}.toml@0f1e2d3", "status": "evaluated",
            "report": REPORT,
        },
    )  # fmt: skip
    session = await sign_in(conn, operator)
    assert await conn.scalar(APPROVE, {"session": session, "id": version_id}) == version_id
    return version_id


async def version_for(
    cohorts: RoutingCohorts, sessions: async_sessionmaker[AsyncSession], tenant: uuid.UUID
) -> int:
    ctx = TenantContext(tenant_id=tenant, actor=TEST_ACTOR, source="job", request_id="routing-cohorts")
    async with UnitOfWork(sessions, ctx) as uow:
        return (await cohorts.table(uow)).version


async def test_a_tenant_rollout_reaches_that_tenant_only_and_a_wrong_hash_is_ignored(
    settings: Settings, owner: AsyncConnection, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    tenant_a, tenant_b = await two_tenants(owner)
    ravi = await add_operator(owner, "ravi")
    shipped = load_routing()
    older = 1
    assert shipped.version != older
    good = await approved_routing(owner, ravi, older, bytes.fromhex(hashes(ROUTING_KEY, older, ())[0]))
    await owner.execute(
        START, {"id": uuid.uuid7(), "version": good, "tenant": tenant_a, "percent": 100, "status": "active"}
    )
    schema = settings.db_test_platform_schema

    cohorts = RoutingCohorts(schema, shipped)
    assert await version_for(cohorts, session_factory, tenant_a) == older
    assert await version_for(cohorts, session_factory, tenant_b) == shipped.version

    # A version registered with another text than this process's file: tenant B stays on the shipped table.
    unknown = await approved_routing(owner, ravi, shipped.version + 1, b"\x02" * 32)
    await owner.execute(
        START,
        {"id": uuid.uuid7(), "version": unknown, "tenant": tenant_b, "percent": 100, "status": "active"},
    )
    fresh = RoutingCohorts(schema, shipped)
    assert await version_for(fresh, session_factory, tenant_b) == shipped.version
