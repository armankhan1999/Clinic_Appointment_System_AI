"""Route approval and unrouted webhooks of platform revision p004 on `platform_test` (P2-S03-T01; data LLD
3.2, 4.1; P2-S03-AC2 and AC6).

Rows are arranged as clinic_migrator, the owner. The gateway role has no login in the test settings, so its
rights are checked through the catalog, as p001's tests check the ops role's.
"""

import uuid
from collections.abc import AsyncIterator

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from clinic.config import SchemaSet, Settings

from .conftest import run_alembic
from .test_platform_identity import AppRole, add_operator, two_tenants
from .test_platform_schema import on_schema

ROUTE_CONSTRAINTS = {
    "ck_channel_routes_changed_by_kind", "ck_channel_routes_requested_by", "ck_channel_routes_two_person",
    "ck_channel_routes_effective_at", "fk_channel_routes_requested_by_operator_id",
    "fk_channel_routes_approved_by_operator_id",
}  # fmt: skip
RESOLVE_ROUTE = text("select tenant_id from resolve_channel_route('whatsapp', :key)")
APPROVE = text(
    "update channel_routes set status = 'active', approved_by_operator_id = :approver, "
    "effective_at = case when :effective then now() end where id = :id"
)
UNROUTED = text(
    "insert into unrouted_webhooks (provider, external_key, event_type, signature_valid) "
    "values (:provider, :key, :event_type, true)"
)


@pytest.fixture
def roles(settings: Settings) -> SchemaSet:
    return SchemaSet.named(settings, "test")


@pytest.fixture
async def owner(
    settings: Settings, platform_engine: AsyncEngine, clean_platform: None
) -> AsyncIterator[AsyncConnection]:
    """clinic_migrator on `platform_test`; each statement commits so the app role sees the rows."""
    async with on_schema(platform_engine, settings.db_test_platform_schema, autocommit=True) as conn:
        yield conn


@pytest.fixture
def app(settings: Settings, test_engine: AsyncEngine) -> AppRole:
    return AppRole(test_engine, settings.db_test_platform_schema)


async def add_route(
    owner: AsyncConnection,
    tenant_id: uuid.UUID,
    key: str,
    *,
    status: str = "active",
    changed_by_kind: str = "system",
    requested: uuid.UUID | None = None,
) -> uuid.UUID:
    route_id = uuid.uuid7()
    await owner.execute(
        text(
            "insert into channel_routes (id, tenant_id, channel, external_key, status, changed_by_kind, "
            "requested_by_operator_id) values (:id, :tenant, 'whatsapp', :key, :status, :kind, :requested)"
        ),
        {
            "id": route_id,
            "tenant": tenant_id,
            "key": key,
            "status": status,
            "kind": changed_by_kind,
            "requested": requested,
        },
    )
    return route_id


async def test_an_operator_route_change_takes_effect_only_with_a_second_operator(
    owner: AsyncConnection, app: AppRole
) -> None:
    """P2-S03-AC6 at the data layer: pending until a different operator approves; only then it routes."""
    tenant_a, tenant_b = await two_tenants(owner)
    asha, ravi = await add_operator(owner, "asha"), await add_operator(owner, "ravi")
    old = await add_route(owner, tenant_a, "1234567890")
    change = await add_route(
        owner, tenant_b, "1234567890", status="pending_approval", changed_by_kind="operator", requested=asha
    )
    for approver, effective, constraint in (
        (asha, True, "ck_channel_routes_two_person"),
        (None, True, "ck_channel_routes_two_person"),
        (ravi, False, "ck_channel_routes_effective_at"),
    ):
        with pytest.raises(IntegrityError, match=constraint):
            await owner.execute(APPROVE, {"id": change, "approver": approver, "effective": effective})
    async with app.connect() as conn:
        assert await conn.scalar(RESOLVE_ROUTE, {"key": "1234567890"}) == tenant_a
    await owner.execute(text("update channel_routes set status = 'disabled' where id = :id"), {"id": old})
    await owner.execute(APPROVE, {"id": change, "approver": ravi, "effective": True})
    async with app.connect() as conn:
        assert await conn.scalar(RESOLVE_ROUTE, {"key": "1234567890"}) == tenant_b
    row = (
        await owner.execute(
            text(
                "select changed_by_kind, requested_by_operator_id, approved_by_operator_id, "
                "effective_at is not null as effective from channel_routes where id = :id"
            ),
            {"id": change},
        )
    ).one()
    assert tuple(row) == ("operator", asha, ravi, True)


async def test_route_rules_cover_who_changed_it(owner: AsyncConnection) -> None:
    tenant_a, _ = await two_tenants(owner)
    system_route = await add_route(owner, tenant_a, "1111111111")
    kind = await owner.scalar(
        text("select changed_by_kind from channel_routes where id = :id"), {"id": system_route}
    )
    assert kind == "system"
    with pytest.raises(IntegrityError, match="ck_channel_routes_requested_by"):
        await add_route(owner, tenant_a, "2222222222", status="pending_approval", changed_by_kind="operator")
    with pytest.raises(IntegrityError, match="ck_channel_routes_changed_by_kind"):
        await add_route(owner, tenant_a, "3333333333", changed_by_kind="robot")
    with pytest.raises(IntegrityError, match="fk_channel_routes_requested_by_operator_id"):
        await add_route(
            owner,
            tenant_a,
            "4444444444",
            status="pending_approval",
            changed_by_kind="operator",
            requested=uuid.uuid7(),
        )


async def test_an_unrouted_webhook_keeps_nothing_about_the_sender(
    settings: Settings, owner: AsyncConnection
) -> None:
    """P2-S03-AC2 at the data layer: our account, the event type and the signature result, nothing else."""
    columns = await owner.execute(
        text(
            "select column_name from information_schema.columns "
            "where table_schema = :schema and table_name = 'unrouted_webhooks'"
        ),
        {"schema": settings.db_test_platform_schema},
    )
    assert set(columns.scalars()) == {
        "id", "provider", "external_key", "event_type", "signature_valid", "received_at",
    }  # fmt: skip
    await owner.execute(UNROUTED, {"provider": "whatsapp", "key": "1234567890", "event_type": "messages"})
    await owner.execute(UNROUTED, {"provider": "razorpay", "key": None, "event_type": "payment.captured"})
    for event_type in ("Hi I am Ravi, call me on 98765 43210", "x" * 101, ""):
        with pytest.raises(IntegrityError, match="ck_unrouted_webhooks_event_type"):
            await owner.execute(
                UNROUTED, {"provider": "whatsapp", "key": "1234567890", "event_type": event_type}
            )
    with pytest.raises(IntegrityError, match="ck_unrouted_webhooks_provider"):
        await owner.execute(UNROUTED, {"provider": "WhatsApp Cloud", "key": None, "event_type": None})
    with pytest.raises(IntegrityError, match="ck_unrouted_webhooks_external_key"):
        await owner.execute(UNROUTED, {"provider": "whatsapp", "key": "9" * 201, "event_type": None})
    assert await owner.scalar(text("select count(*) from unrouted_webhooks")) == 2


async def test_the_gateway_only_records_unrouted_webhooks(
    settings: Settings, platform_engine: AsyncEngine, roles: SchemaSet
) -> None:
    async with platform_engine.connect() as conn:
        rows = await conn.execute(
            text(
                "select r, p from unnest(cast(:roles as text[])) r, unnest(cast(:privileges as text[])) p "
                "where has_table_privilege(r, format('%I.unrouted_webhooks', cast(:schema as text)), p)"
            ),
            {
                "roles": [
                    roles.app_role,
                    roles.gateway_role,
                    roles.maintenance_role,
                    roles.platform_ops_role,
                ],
                "privileges": ["SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE", "REFERENCES", "TRIGGER"],
                "schema": settings.db_test_platform_schema,
            },
        )
        granted = {(role, privilege) for role, privilege in rows}
    assert granted == {
        (roles.gateway_role, "INSERT"),
        (roles.platform_ops_role, "SELECT"),
        (roles.platform_ops_role, "DELETE"),
    }


async def route_constraints(engine: AsyncEngine, schema: str) -> dict[str, bool]:
    async with engine.connect() as conn:
        rows = await conn.execute(
            text(
                "select c.conname, c.convalidated from pg_constraint c join pg_class t on t.oid = c.conrelid "
                "join pg_namespace n on n.oid = t.relnamespace "
                "where n.nspname = :schema and t.relname = 'channel_routes' and c.conname = any(:names)"
            ),
            {"schema": schema, "names": sorted(ROUTE_CONSTRAINTS)},
        )
        return {row.conname: row.convalidated for row in rows}


async def test_p004_validates_its_constraints_and_finishes_after_a_dropped_connection(
    settings: Settings, platform_engine: AsyncEngine, clean_platform: None
) -> None:
    """Rule M-5: added NOT VALID, then validated. A rerun after step 1 committed finishes the revision."""
    schema = settings.db_test_platform_schema
    assert await route_constraints(platform_engine, schema) == dict.fromkeys(ROUTE_CONSTRAINTS, True)
    try:
        # The state a dropped connection leaves: step 1 committed, the version still p003.
        run_alembic(settings, "stamp", "p003", history="platform")
        run_alembic(settings, "upgrade", "head", history="platform")
        await platform_engine.dispose()
        assert await route_constraints(platform_engine, schema) == dict.fromkeys(ROUTE_CONSTRAINTS, True)
        async with platform_engine.connect() as conn:
            assert await conn.scalar(text(f'select version_num from "{schema}".alembic_version')) == "p004"  # noqa: S608  # test schema name from settings
    finally:
        run_alembic(settings, "upgrade", "head", history="platform")
        await platform_engine.dispose()
