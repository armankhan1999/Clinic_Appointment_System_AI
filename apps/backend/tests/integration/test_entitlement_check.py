"""The runtime entitlement check on `platform_test` (P2-S07-T02: P2-S07-AC1, AC5; ADR-227; backend LLD 6.11;
data LLD 2.5, 3.2).

The check reads as clinic_test_app inside the tenant's transaction context; rows are arranged as
clinic_migrator, the owner. The cache's own rules are in tests/unit/test_entitlements.py.
"""

import socket
import uuid
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
from sqlalchemy import event, text
from sqlalchemy.engine.interfaces import Dialect
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, async_sessionmaker

from clinic.api.app import create_app
from clinic.config import DbTarget, Settings
from clinic.db.session import make_engine
from clinic.platform.app.entitlements import Entitlements
from clinic.platform.infra.entitlements import (
    FeatureCatalogueEmptyError,
    SqlEntitlementStore,
    entitlements_query,
)
from clinic.shared.db import DbRouter, UnitOfWork
from clinic.shared.errors import FeatureNotInPlan
from clinic.shared.tenancy import Actor, TenantContext, tenant_scope

from .test_platform_entitlements import add_feature, approve_override, request_override
from .test_platform_identity import add_operator, two_tenants
from .test_platform_schema import on_schema

ENTITLE = text(
    "insert into tenant_entitlements (tenant_id, feature_id, source, enabled, limit_value, effective_from, "
    "effective_to) values (:tenant, :feature, :source, :enabled, :limit, "
    "now() + make_interval(days => :from_days), now() + make_interval(days => :to_days))"
)


@pytest.fixture
async def owner(
    settings: Settings, platform_engine: AsyncEngine, clean_platform: None
) -> AsyncIterator[AsyncConnection]:
    """clinic_migrator on `platform_test`; each statement commits so the app role sees the rows."""
    async with on_schema(platform_engine, settings.db_test_platform_schema, autocommit=True) as conn:
        yield conn


@pytest.fixture
def store(settings: Settings, test_engine: AsyncEngine) -> SqlEntitlementStore:
    return SqlEntitlementStore(DbRouter(test_engine), settings.db_test_platform_schema)


async def entitle(
    owner: AsyncConnection,
    tenant: uuid.UUID,
    feature: uuid.UUID,
    source: str = "plan",
    *,
    enabled: bool = True,
    limit: int | None = None,
    days: tuple[int, int | None] = (-30, None),
) -> None:
    values = {"tenant": tenant, "feature": feature, "source": source, "enabled": enabled, "limit": limit}
    await owner.execute(ENTITLE, values | {"from_days": days[0], "to_days": days[1]})


async def add_plan(
    owner: AsyncConnection, code: str, status: str, features: dict[uuid.UUID, tuple[bool, int | None]]
) -> None:
    plan = uuid.uuid7()
    await owner.execute(
        text("insert into plans (id, code, name, status) values (:id, :code, :code, :status)"),
        {"id": plan, "code": code, "status": status},
    )
    for feature, (enabled, limit) in features.items():
        await owner.execute(
            text("insert into plan_features values (:plan, :feature, :enabled, :limit)"),
            {"plan": plan, "feature": feature, "enabled": enabled, "limit": limit},
        )


def context(tenant_id: uuid.UUID) -> TenantContext:
    actor = Actor(kind="staff", audit_id="0193f6c2-7d1e-7000-8000-000000000001")
    # A tenant with its own database still has its entitlements on the shared cluster.
    return TenantContext(
        tenant_id=tenant_id, actor=actor, source="staff", request_id="req-12345678", db_route="dedicated-1"
    )


async def allowed(entitlements: Entitlements, code: str, tenant_id: uuid.UUID) -> bool:
    with tenant_scope(context(tenant_id)):
        try:
            await entitlements.require(code)
        except FeatureNotInPlan:
            return False
    return True


async def test_ac1_the_api_refuses_a_feature_outside_the_tenants_plan_by_name(
    settings: Settings, owner: AsyncConnection, test_engine: AsyncEngine, store: SqlEntitlementStore
) -> None:
    """P2-S07-AC1: tenant A's plan has no voice receptionist, tenant B's has it; one process serves both."""
    tenant_a, tenant_b = await two_tenants(owner)
    voice = await add_feature(owner, "F11")
    await owner.execute(text("update features set name = 'AI voice receptionist'"))
    await entitle(owner, tenant_a, voice, enabled=False)
    await entitle(owner, tenant_b, voice)
    entitlements = Entitlements(store)
    app = create_app(settings, session_factory=async_sessionmaker(test_engine))

    @app.get("/probe/voice")
    async def answer_call() -> dict[str, bool]:
        await entitlements.require("F11")
        return {"answered": True}

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        with tenant_scope(context(tenant_b)):
            answered = await client.get("/probe/voice")
        with tenant_scope(context(tenant_a)):
            refused = await client.get("/probe/voice")
    assert (answered.status_code, answered.json()) == (200, {"answered": True})
    assert (refused.status_code, refused.headers["content-type"]) == (403, "application/problem+json")
    body = refused.json()
    assert (body["code"], body["feature"]) == ("FEATURE_NOT_IN_PLAN", "F11")
    assert body["detail"] == "AI voice receptionist is not included in your hospital's plan."


async def test_the_query_returns_the_tenants_own_rows_and_never_an_unapproved_override(
    settings: Settings, owner: AsyncConnection, test_engine: AsyncEngine, store: SqlEntitlementStore
) -> None:
    """Data LLD 3.2 and, with the two operator functions, the data part of P2-S07-AC3."""
    tenant_a, tenant_b = await two_tenants(owner)
    codes = ("F10.regional", "F11", "F12", "F13", "F19", "F21")
    languages, voice, centre, queue, payments, hub = [await add_feature(owner, code) for code in codes]
    branches = await add_feature(owner, "limit.branches", "limit", "branch")
    await add_feature(owner, "meter.ai_token", "meter", "token")
    await entitle(owner, tenant_a, languages, enabled=False)
    await entitle(owner, tenant_a, voice, enabled=False)
    await entitle(owner, tenant_a, voice, "pilot", days=(-30, 60))
    await entitle(owner, tenant_a, centre, days=(-30, -1))  # ended yesterday
    await entitle(owner, tenant_a, payments, "pilot", days=(1, 60))  # starts tomorrow
    await entitle(owner, tenant_a, branches, limit=3)
    for feature in (queue, hub):
        await entitle(owner, tenant_b, feature)
    ravi, asha = await add_operator(owner, "ravi"), await add_operator(owner, "asha")
    request = await request_override(owner, ravi, tenant_a)  # F10.regional
    entitlements = Entitlements(store)

    async def switched_on() -> set[str]:
        return {code for code in codes if await allowed(entitlements, code, tenant_a)}

    assert await switched_on() == {"F11"}
    with tenant_scope(context(tenant_a)):
        assert await entitlements.limit("limit.branches") == 3
    assert await approve_override(owner, asha, request) == request
    assert await switched_on() == {"F11"}  # cached until the event or 60 s
    entitlements.invalidate(tenant_a)
    assert await switched_on() == {"F10.regional", "F11"}
    assert {code for code in codes if await allowed(entitlements, code, tenant_b)} == {"F13", "F21"}

    held = await store.load(context(tenant_a))
    assert "meter.ai_token" not in held.features
    assert {code: {grant.source for grant in rows} for code, rows in held.grants.items()} == {
        "F10.regional": {"plan", "override"},
        "F11": {"plan", "pilot"},
        "F19": {"pilot"},
        "limit.branches": {"plan"},
    }
    # Row-level security is the second lock: asked for tenant B's rows, tenant A's transaction finds none.
    as_a = TenantContext(tenant_id=tenant_a, actor=context(tenant_a).actor, source="staff", request_id="r-1")
    async with UnitOfWork(DbRouter(test_engine), as_a) as uow:
        rows = await uow.session.execute(entitlements_query(settings.db_test_platform_schema, tenant_b))
        assert {row.source for row in rows} == {None}


async def test_every_plan_means_every_plan_a_tenant_can_be_on(
    owner: AsyncConnection, store: SqlEntitlementStore
) -> None:
    """P2-S07-AC5: what stays open in an outage comes from the catalogue, never from a list in code."""
    tenant, _ = await two_tenants(owner)
    with pytest.raises(FeatureCatalogueEmptyError):
        await store.load(context(tenant))
    family, abdm, hub = [await add_feature(owner, code) for code in ("F6", "F8", "F21")]
    branches = await add_feature(owner, "limit.branches", "limit", "branch")

    async def every_plan() -> dict[str, int]:
        features = (await store.load(context(tenant))).features
        return {code: each.lowest_limit for code, each in features.items() if each.in_every_plan}

    assert await every_plan() == {}  # no plan yet: nothing is in every plan
    on, off = (True, None), (False, None)
    await add_plan(owner, "hospital", "active", {family: on, abdm: on, hub: on, branches: (True, 5)})
    await add_plan(owner, "clinic_2026", "retired", {family: on, hub: off, branches: (True, 1)})
    await add_plan(owner, "trial", "draft", {hub: on})
    assert await every_plan() == {"F6": 0, "limit.branches": 1}


async def test_ac5_an_unreachable_database_closes_add_ons_and_keeps_every_plan_features_open(
    settings: Settings, owner: AsyncConnection, migrated: None
) -> None:
    """P2-S07-AC5 through the real driver: once `down` is set, every new connection is refused."""
    tenant_a, tenant_b = await two_tenants(owner)
    languages, family = await add_feature(owner, "F10.regional"), await add_feature(owner, "F6")
    await add_plan(owner, "clinic", "active", {family: (True, None)})
    await add_plan(owner, "hospital", "active", {family: (True, None), languages: (True, None)})
    for feature in (languages, family):
        await entitle(owner, tenant_a, feature)

    down = False
    now = 1_000.0
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        closed_port = probe.getsockname()[1]
    engine = make_engine(DbTarget.test(settings), settings, null_pool=True)

    @event.listens_for(engine.sync_engine, "do_connect")
    def refuse_when_down(_dialect: Dialect, _record: object, _args: Any, parameters: dict[str, Any]) -> None:
        if down:
            parameters.update(host="127.0.0.1", port=closed_port)

    store = SqlEntitlementStore(DbRouter(engine), settings.db_test_platform_schema)
    entitlements = Entitlements(store, clock=lambda: now)

    async def answers(tenant: uuid.UUID) -> tuple[bool, bool]:
        return await allowed(entitlements, "F10.regional", tenant), await allowed(entitlements, "F6", tenant)

    try:
        assert await answers(tenant_a) == (True, True)
        down = True
        now += 599
        assert await answers(tenant_a) == (True, True)  # the last known rows, under 10 minutes old
        now += 6
        assert await answers(tenant_a) == (False, True)
        assert await answers(tenant_b) == (False, True)  # never read, the catalogue is known
        down = False
        now += 6
        assert await answers(tenant_a) == (True, True)
    finally:
        await engine.dispose()
