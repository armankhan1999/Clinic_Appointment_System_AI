"""P6-S02-AC3, P6-S05-AC2: a tenant in a rollout's cohort uses its routing version or prompt, the others keep
the shipped one; a registered hash that is not the file this process has is never used (P6-S02-T03,
P6-S05-T02; p005 registry)."""

import uuid

from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession, async_sessionmaker

from clinic.assistant.infra.prompt_cohorts import ChosenPrompt, PromptCohorts
from clinic.assistant.infra.routing_cohorts import RoutingCohorts
from clinic.assistant.prompts.registry import hashes, load_prompt
from clinic.assistant.prompts.routing import ROUTING_KEY, load_routing
from clinic.assistant.wiring import CHAT_PROMPT, chat_registry
from clinic.config import Settings
from clinic.shared.db.unit_of_work import UnitOfWork
from clinic.shared.tenancy import TenantContext

from ..conftest import TEST_ACTOR
from ..test_platform_identity import add_operator, sign_in, two_tenants
from ..test_platform_prompts import APPROVE, REGISTER, REPORT, START, owner

__all__ = ["owner"]  # the fixture this module uses


async def approved(
    conn: AsyncConnection, operator: uuid.UUID, key: str, version: int, sha256: bytes
) -> uuid.UUID:
    version_id = uuid.uuid7()
    await conn.execute(
        REGISTER,
        {
            "id": version_id, "key": key, "version": version, "sha256": sha256,
            "source": f"assistant/prompts/{key}/v{version:03}@0f1e2d3", "status": "evaluated",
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
    good = await approved(owner, ravi, ROUTING_KEY, older, bytes.fromhex(hashes(ROUTING_KEY, older, ())[0]))
    await owner.execute(
        START, {"id": uuid.uuid7(), "version": good, "tenant": tenant_a, "percent": 100, "status": "active"}
    )
    schema = settings.db_test_platform_schema

    cohorts = RoutingCohorts(schema, shipped)
    assert await version_for(cohorts, session_factory, tenant_a) == older
    assert await version_for(cohorts, session_factory, tenant_b) == shipped.version

    # A version registered with another text than this process's file: tenant B stays on the shipped table.
    unknown = await approved(owner, ravi, ROUTING_KEY, shipped.version + 1, b"\x02" * 32)
    await owner.execute(
        START,
        {"id": uuid.uuid7(), "version": unknown, "tenant": tenant_b, "percent": 100, "status": "active"},
    )
    fresh = RoutingCohorts(schema, shipped)
    assert await version_for(fresh, session_factory, tenant_b) == shipped.version


async def test_a_prompt_rollout_names_its_registered_version_for_that_tenant_only(
    settings: Settings, owner: AsyncConnection, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    """P6-S05-AC2: the tenant in the stage runs the rolled-out version and its run names that registry row;
    another tenant keeps the shipped prompt, and a version registered with another text is never used."""
    tenant_a, tenant_b = await two_tenants(owner)
    ravi = await add_operator(owner, "ravi")
    specs = chat_registry().specs
    shipped = load_prompt(*CHAT_PROMPT)
    content = bytes.fromhex(hashes(shipped.key, shipped.version, specs)[1])
    registered = await approved(owner, ravi, shipped.key, shipped.version, content)
    await owner.execute(
        START,
        {"id": uuid.uuid7(), "version": registered, "tenant": tenant_a, "percent": 100, "status": "active"},
    )
    cohorts = PromptCohorts(settings.db_test_platform_schema, specs)

    async def pick(tenant: uuid.UUID, cohorts: PromptCohorts) -> ChosenPrompt:
        ctx = TenantContext(tenant_id=tenant, actor=TEST_ACTOR, source="job", request_id="prompt-cohorts")
        async with UnitOfWork(session_factory, ctx) as uow:
            return (await cohorts.choose(uow, {"": shipped}))[""]

    assert await pick(tenant_a, cohorts) == ChosenPrompt(shipped, registered)
    assert await pick(tenant_b, cohorts) == ChosenPrompt(shipped, None)

    other = await approved(owner, ravi, shipped.key, shipped.version + 1, b"\x03" * 32)
    await owner.execute(
        START, {"id": uuid.uuid7(), "version": other, "tenant": tenant_b, "percent": 100, "status": "active"}
    )
    assert await pick(tenant_b, PromptCohorts(settings.db_test_platform_schema, specs)) == ChosenPrompt(
        shipped, None
    )
