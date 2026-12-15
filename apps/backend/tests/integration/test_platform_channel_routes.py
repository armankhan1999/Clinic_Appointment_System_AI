"""Route approval and unrouted webhooks of platform revision p004 on `platform_test` (P2-S03-T01; data LLD
3.2, 4.1; P2-S03-AC2 and AC6).

Rows are arranged as clinic_migrator, the owner. The gateway role has no login in the test settings, so its
rights are checked through the catalog, as p001's tests check the ops role's.
"""

import uuid
from collections.abc import AsyncIterator

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from clinic.config import SchemaSet, Settings

from .conftest import run_alembic
from .test_platform_identity import (
    NO_SESSION,
    AppRole,
    acting_as,
    add_operator,
    sign_in,
    token_hash,
    two_tenants,
)
from .test_platform_schema import on_schema, sqlstate

ROUTE_CONSTRAINTS = {
    "ck_channel_routes_changed_by_kind", "ck_channel_routes_requested_by", "ck_channel_routes_two_person",
    "ck_channel_routes_effective_at", "fk_channel_routes_requested_by_operator_id",
    "fk_channel_routes_approved_by_operator_id",
}  # fmt: skip
RESOLVE_ROUTE = text("select tenant_id from resolve_channel_route('whatsapp', :key)")
REQUEST_ROUTE = text("select request_channel_route_change(:session, 'whatsapp', :key, :tenant, null, null)")
APPROVE_ROUTE = text("select approve_channel_route_change(:session, :id)")
UNROUTED = text(
    "insert into unrouted_webhooks (provider, external_key, event_type) values (:provider, :key, :event_type)"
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


async def request_route(
    owner: AsyncConnection, operator: uuid.UUID, tenant_id: uuid.UUID, key: str
) -> uuid.UUID:
    parameters = {"session": await sign_in(owner, operator), "key": key, "tenant": tenant_id}
    route_id = await owner.scalar(REQUEST_ROUTE, parameters)
    assert route_id is not None
    return uuid.UUID(str(route_id))


async def approve_route(owner: AsyncConnection, operator: uuid.UUID, route_id: uuid.UUID) -> object:
    return await owner.scalar(APPROVE_ROUTE, {"session": await sign_in(owner, operator), "id": route_id})


async def test_an_operator_route_change_takes_effect_only_with_a_second_operator(
    owner: AsyncConnection, app: AppRole
) -> None:
    """P2-S03-AC6 at the data layer: pending until a different operator approves; only then it routes."""
    tenant_a, tenant_b = await two_tenants(owner)
    asha, ravi = await add_operator(owner, "asha"), await add_operator(owner, "ravi")
    old = await add_route(owner, tenant_a, "1234567890")
    change = await request_route(owner, asha, tenant_b, "1234567890")
    with pytest.raises(DBAPIError) as caught:
        await owner.scalar(APPROVE_ROUTE, {"session": token_hash(), "id": change})
    assert (sqlstate(caught.value), NO_SESSION in str(caught.value)) == ("42501", True)
    with pytest.raises(DBAPIError) as caught:
        await approve_route(owner, asha, change)
    assert (sqlstate(caught.value), "segregation_of_duties" in str(caught.value)) == ("42501", True)
    async with app.connect() as conn:
        assert await conn.scalar(RESOLVE_ROUTE, {"key": "1234567890"}) == tenant_a
    assert await approve_route(owner, ravi, change) == change
    assert await approve_route(owner, ravi, change) is None
    async with app.connect() as conn:
        assert await conn.scalar(RESOLVE_ROUTE, {"key": "1234567890"}) == tenant_b
    rows = await owner.execute(
        text(
            "select id, status, changed_by_kind, requested_by_operator_id, approved_by_operator_id, "
            "effective_at is not null as effective from channel_routes order by created_at"
        )
    )
    assert {row.id: tuple(row)[1:] for row in rows} == {
        old: ("disabled", "system", None, None, False),
        change: ("active", "operator", asha, ravi, True),
    }


async def test_a_route_request_checks_its_arguments_and_the_tenant(owner: AsyncConnection) -> None:
    tenant_a, _ = await two_tenants(owner)
    cluster = await owner.scalar(text("select db_cluster_id from tenants where id = :id"), {"id": tenant_a})
    asha = await add_operator(owner, "asha")
    closed = uuid.uuid7()
    await owner.execute(
        text(
            "insert into tenants (id, slug, legal_name, display_name, db_cluster_id, kms_key_arn) values "
            "(:id, 'closed-clinic', 'Closed Clinic Pvt Ltd', 'Closed Clinic', :cluster, 'local:key-file')"
        ),
        {"id": closed, "cluster": cluster},
    )
    await owner.execute(text("update tenants set status = 'offboarding' where id = :id"), {"id": closed})
    shut = uuid.uuid7()
    await owner.execute(
        text(
            "insert into tenants (id, slug, legal_name, display_name, db_cluster_id, kms_key_arn) values "
            "(:id, 'shut-clinic', 'Shut Clinic Pvt Ltd', 'Shut Clinic', :cluster, 'local:key-file')"
        ),
        {"id": shut, "cluster": cluster},
    )
    await owner.execute(text("update tenants set status = 'closed' where id = :id"), {"id": shut})
    request = text("select request_channel_route_change(:session, :channel, :key, :tenant, null, null)")
    session = await sign_in(owner, asha)
    cases = (
        ({"channel": "pigeon", "key": "1", "tenant": tenant_a}, "22023"),
        ({"channel": "whatsapp", "key": "", "tenant": tenant_a}, "22023"),
        ({"channel": "whatsapp", "key": "9" * 201, "tenant": tenant_a}, "22023"),
        ({"channel": "whatsapp", "key": "1", "tenant": None}, "22023"),
        ({"channel": "whatsapp", "key": "1", "tenant": uuid.uuid7()}, "42501"),
        ({"channel": "whatsapp", "key": "1", "tenant": closed}, "42501"),
        ({"channel": "whatsapp", "key": "1", "tenant": shut}, "42501"),
    )
    for parameters, code in cases:
        with pytest.raises(DBAPIError) as caught:
            await owner.scalar(request, parameters | {"session": session})
        assert sqlstate(caught.value) == code, parameters
        assert "Failing row" not in str(caught.value)
    assert await owner.scalar(text("select count(*) from channel_routes")) == 0


async def test_a_route_is_approved_only_while_its_tenant_can_receive_messages(owner: AsyncConnection) -> None:
    """Review follow-up (time of check to time of use): a tenant suspended after the request gets no route
    on approval, through the function or a direct update, and both routes stay as they were."""
    tenant_a, tenant_b = await two_tenants(owner)
    asha, ravi = await add_operator(owner, "asha"), await add_operator(owner, "ravi")
    old = await add_route(owner, tenant_a, "1234567890")
    change = await request_route(owner, asha, tenant_b, "1234567890")
    await owner.execute(
        text("update tenants set status = 'suspended', suspended_reason = 'non_payment' where id = :id"),
        {"id": tenant_b},
    )
    with pytest.raises(DBAPIError) as caught:
        await approve_route(owner, ravi, change)
    assert sqlstate(caught.value) == "42501"
    async with acting_as(owner, ravi):
        with pytest.raises(DBAPIError) as caught:
            await owner.execute(
                text(
                    "update channel_routes set status = 'active', approved_by_operator_id = :ravi, "
                    "effective_at = now() where id = :id"
                ),
                {"id": change, "ravi": ravi},
            )
        assert sqlstate(caught.value) == "42501"
    rows = await owner.execute(text("select id, status, approved_by_operator_id from channel_routes"))
    assert {row.id: (row.status, row.approved_by_operator_id) for row in rows} == {
        old: ("active", None),
        change: ("pending_approval", None),
    }
    await owner.execute(text("update tenants set status = 'active' where id = :id"), {"id": tenant_b})
    assert await approve_route(owner, ravi, change) == change


async def test_a_route_keeps_its_target_moves_forward_only_and_is_not_deleted_while_active(
    owner: AsyncConnection,
) -> None:
    """Review H3: an active row never changes; a change is a new pending row that replaces it on approval."""
    tenant_a, tenant_b = await two_tenants(owner)
    asha, ravi = await add_operator(owner, "asha"), await add_operator(owner, "ravi")
    active = await add_route(owner, tenant_a, "5550001111")
    pending = await request_route(owner, asha, tenant_a, "5550002222")
    for statement in (
        "update channel_routes set external_key = '5550009999' where id = :id",
        "update channel_routes set tenant_id = :other where id = :id",
        "update channel_routes set changed_by_kind = 'operator' where id = :id",
        "update channel_routes set status = 'pending_approval' where id = :id",
        "update channel_routes set updated_at = now() where id = :id",
        "delete from channel_routes where id = :id",
    ):
        parameters = {"id": active, "other": tenant_b} if ":other" in statement else {"id": active}
        with pytest.raises(DBAPIError) as caught:
            await owner.execute(text(statement), parameters)
        assert sqlstate(caught.value) == "42501", statement
    async with acting_as(owner, ravi):
        for statement in (
            "update channel_routes set status = 'active', approved_by_operator_id = :asha, effective_at = "
            "now() "
            "where id = :id",
            "update channel_routes set changed_by_kind = 'system', status = 'active' where id = :id",
        ):
            with pytest.raises(DBAPIError) as caught:
                await owner.execute(
                    text(statement),
                    {"id": pending, "asha": asha} if ":asha" in statement else {"id": pending},
                )
            assert sqlstate(caught.value) == "42501", statement
    async with acting_as(owner, asha):
        for statement in (
            "insert into channel_routes (tenant_id, channel, external_key, status, changed_by_kind, "
            "requested_by_operator_id) values (:tenant, 'whatsapp', '5550003333', 'active', 'operator', "
            ":asha)",
            "insert into channel_routes (tenant_id, channel, external_key, status, changed_by_kind, "
            "requested_by_operator_id) values (:tenant, 'whatsapp', '5550003333', 'pending_approval', "
            "'operator', :ravi)",
        ):
            with pytest.raises(DBAPIError) as caught:
                await owner.execute(text(statement), {"tenant": tenant_a, "asha": asha, "ravi": ravi})
            assert sqlstate(caught.value) == "42501", statement
    await owner.execute(text("update channel_routes set status = 'disabled' where id = :id"), {"id": active})
    with pytest.raises(DBAPIError) as caught:
        await owner.execute(
            text("update channel_routes set status = 'active' where id = :id"), {"id": active}
        )
    assert sqlstate(caught.value) == "42501"
    assert (
        await owner.execute(text("delete from channel_routes where id = :id"), {"id": pending})
    ).rowcount == 1
    with pytest.raises(IntegrityError, match="ck_channel_routes_changed_by_kind"):
        await add_route(owner, tenant_a, "3333333333", changed_by_kind="robot")


async def test_route_changes_are_audited_with_before_and_after_values(owner: AsyncConnection) -> None:
    """P2-S03-AC6: audited with before and after values, and with the operator who acted."""
    tenant_a, tenant_b = await two_tenants(owner)
    asha, ravi = await add_operator(owner, "asha"), await add_operator(owner, "ravi")
    old = await add_route(owner, tenant_a, "1234567890")
    change = await request_route(owner, asha, tenant_b, "1234567890")
    await approve_route(owner, ravi, change)
    rows = (
        await owner.execute(
            text(
                "select actor_type, actor_id, action, target_type, target_id, tenant_id, "
                "before_image ->> 'status' as before_status, after_image ->> 'status' as after_status "
                "from platform_audit_log order by id"
            )
        )
    ).all()
    assert [tuple(row) for row in rows] == [
        ("system", "clinic_migrator", "channel_routes.insert", "channel_route", str(old), tenant_a, None,
         "active"),
        ("operator", str(asha), "channel_routes.insert", "channel_route", str(change), tenant_b, None,
         "pending_approval"),
        ("operator", str(ravi), "channel_routes.update", "channel_route", str(old), tenant_a, "active",
         "disabled"),
        ("operator", str(ravi), "channel_routes.update", "channel_route", str(change), tenant_b,
         "pending_approval", "active"),
    ]  # fmt: skip


async def test_operators_reach_routes_only_through_the_two_functions(
    settings: Settings, platform_engine: AsyncEngine, roles: SchemaSet
) -> None:
    async with platform_engine.connect() as conn:
        rows = await conn.execute(
            text(
                "select r, p from unnest(cast(:roles as text[])) r, unnest(cast(:privileges as text[])) p "
                "where case when p = 'DELETE' "
                "then has_table_privilege(r, format('%I.channel_routes', cast(:schema as text)), p) "
                "else has_any_column_privilege(r, format('%I.channel_routes', cast(:schema as text)), p) end"
            ),
            {
                "roles": [
                    roles.app_role,
                    roles.gateway_role,
                    roles.maintenance_role,
                    roles.platform_ops_role,
                ],
                "privileges": ["INSERT", "UPDATE", "DELETE"],
                "schema": settings.db_test_platform_schema,
            },
        )
        granted = {(role, privilege) for role, privilege in rows}
    assert granted == {(roles.platform_ops_role, "DELETE")}


async def test_an_unrouted_webhook_keeps_nothing_about_the_sender(
    settings: Settings, owner: AsyncConnection
) -> None:
    """P2-S03-AC2 and D-60 at the data layer: our account and the event type, nothing else; a request whose
    signature fails is refused before anything is written, so no signature result is kept."""
    columns = await owner.execute(
        text(
            "select column_name from information_schema.columns "
            "where table_schema = :schema and table_name = 'unrouted_webhooks'"
        ),
        {"schema": settings.db_test_platform_schema},
    )
    assert set(columns.scalars()) == {"id", "provider", "external_key", "event_type", "received_at"}
    await owner.execute(UNROUTED, {"provider": "whatsapp", "key": "1234567890", "event_type": "messages"})
    await owner.execute(UNROUTED, {"provider": "razorpay", "key": None, "event_type": "payment.captured"})
    await owner.execute(UNROUTED, {"provider": "voice", "key": "+918045550100", "event_type": "call.started"})
    await owner.execute(
        UNROUTED, {"provider": "email", "key": "bookings@sunrise.example", "event_type": None}
    )
    for event_type in ("Hi I am Ravi, call me on 98765 43210", "x" * 101, ""):
        with pytest.raises(IntegrityError, match="ck_unrouted_webhooks_event_type"):
            await owner.execute(
                UNROUTED, {"provider": "whatsapp", "key": "1234567890", "event_type": event_type}
            )
    with pytest.raises(IntegrityError, match="ck_unrouted_webhooks_provider"):
        await owner.execute(UNROUTED, {"provider": "WhatsApp Cloud", "key": None, "event_type": None})
    for key in ("9" * 201, "Ravi 98765 43210", "", "-leading-dash", "key\nwith-newline"):
        with pytest.raises(IntegrityError, match="ck_unrouted_webhooks_external_key"):
            await owner.execute(UNROUTED, {"provider": "whatsapp", "key": key, "event_type": None})
    assert await owner.scalar(text("select count(*) from unrouted_webhooks")) == 4


async def test_the_gateway_only_records_unrouted_webhooks(
    settings: Settings, platform_engine: AsyncEngine, roles: SchemaSet
) -> None:
    """D-60: the gateway inserts the provider, our account's key and the event type, and nothing else."""
    runtime = [roles.app_role, roles.gateway_role, roles.maintenance_role, roles.platform_ops_role]
    schema = settings.db_test_platform_schema
    async with platform_engine.connect() as conn:
        rows = await conn.execute(
            text(
                "select r, p from unnest(cast(:roles as text[])) r, unnest(cast(:privileges as text[])) p "
                "where has_table_privilege(r, format('%I.unrouted_webhooks', cast(:schema as text)), p)"
            ),
            {
                "roles": runtime,
                "privileges": ["SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE", "REFERENCES", "TRIGGER"],
                "schema": schema,
            },
        )
        granted = {(role, privilege) for role, privilege in rows}
        columns = await conn.execute(
            text(
                "select r, a.attname from unnest(cast(:roles as text[])) r, pg_attribute a "
                "where a.attrelid = format('%I.unrouted_webhooks', cast(:schema as text))::regclass "
                "and a.attnum > 0 and not a.attisdropped and has_column_privilege(r, a.attrelid, a.attnum, "
                "'INSERT')"
            ),
            {"roles": runtime, "schema": schema},
        )
        inserts = {(role, column) for role, column in columns}
    assert granted == {(roles.platform_ops_role, "SELECT"), (roles.platform_ops_role, "DELETE")}
    assert inserts == {(roles.gateway_role, column) for column in ("provider", "external_key", "event_type")}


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
        run_alembic(settings, "downgrade", "p004", history="platform")
        run_alembic(settings, "stamp", "p003", history="platform")
        run_alembic(settings, "upgrade", "p004", history="platform")
        await platform_engine.dispose()
        assert await route_constraints(platform_engine, schema) == dict.fromkeys(ROUTE_CONSTRAINTS, True)
        async with platform_engine.connect() as conn:
            assert await conn.scalar(text(f'select version_num from "{schema}".alembic_version')) == "p004"  # noqa: S608  # test schema name from settings
    finally:
        run_alembic(settings, "upgrade", "head", history="platform")
        await platform_engine.dispose()
