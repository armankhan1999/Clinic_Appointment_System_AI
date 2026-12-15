"""Plan entitlements of platform revision p003 on `platform_test` (P2-S07-T01; data LLD 2.5, 3.2; backend LLD
11.3; ADR-227).

The runtime check reads the feature catalogue (template T3) and the tenant's own entitlement rows (template
T2) as clinic_test_app inside the tenant's transaction context. Rows are arranged as clinic_migrator, the
owner.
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

# Backend LLD 11.3: the switch and limit codes the services check. Meters are seeded by their own stories.
SEEDED_FEATURES = {
    "F1.chain": ("switch", None), "F1.departments": ("switch", None), "F4": ("switch", None),
    "F4.hub": ("switch", None), "F8": ("switch", None), "F10.regional": ("switch", None),
    "F11": ("switch", None), "F12": ("switch", None), "F13": ("switch", None), "F14.risk": ("switch", None),
    "F14.risk_model": ("switch", None), "F15": ("switch", None), "F15.dictation": ("switch", None),
    "F16": ("switch", None), "F17": ("switch", None), "F18.scorecards": ("switch", None),
    "F19": ("switch", None), "F20": ("switch", None), "F21": ("switch", None), "F22": ("switch", None),
    "F22.embedded_bi": ("switch", None), "limit.branches": ("limit", "branch"),
    "limit.connectors": ("limit", "connector"),
}  # fmt: skip

CURRENT_ENTITLEMENTS = text(
    "select f.code, e.source, e.enabled, e.limit_value from tenant_entitlements e "
    "join features f on f.id = e.feature_id where e.effective_to is null order by f.code, e.source"
)
ENTITLEMENT = text(
    "insert into tenant_entitlements (id, tenant_id, feature_id, source, enabled, limit_value, reason, "
    "requested_by_operator_id, approved_by_operator_id) "
    "values (:id, :tenant, :feature, :source, :enabled, :limit, :reason, :requester, :approver)"
)
REQUEST_OVERRIDE = text(
    "select request_entitlement_override(:session, :tenant, :code, :enabled, :limit, :reason)"
)
APPROVE_OVERRIDE = text("select approve_entitlement_override(:session, :id)")
WITHDRAW_REQUEST = text("select withdraw_entitlement_request(:session, :id)")
ADD_ON = "Extra languages add-on, order 2027-114"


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


async def add_feature(
    owner: AsyncConnection, code: str, kind: str = "switch", unit: str | None = None
) -> uuid.UUID:
    feature_id = uuid.uuid7()
    await owner.execute(
        text(
            "insert into features (id, code, name, kind, unit, aggregation) "
            "values (:id, :code, :code, :kind, :unit, :aggregation)"
        ),
        {
            "id": feature_id,
            "code": code,
            "kind": kind,
            "unit": unit,
            "aggregation": "sum" if kind == "meter" else None,
        },
    )
    return feature_id


def entitlement(tenant: uuid.UUID, feature: uuid.UUID, **overrides: object) -> dict[str, object]:
    values: dict[str, object] = {
        "id": uuid.uuid7(),
        "tenant": tenant,
        "feature": feature,
        "source": "plan",
        "enabled": True,
        "limit": None,
        "reason": None,
        "requester": None,
        "approver": None,
    }
    return values | overrides


async def test_p003_seeds_the_runtime_feature_codes(
    settings: Settings, platform_engine: AsyncEngine, app: AppRole, clean_platform: None
) -> None:
    """P2-S07-T01: the switches and limits of backend LLD 11.3, readable by the app role without a tenant."""
    run_alembic(settings, "downgrade", "p002", history="platform")
    run_alembic(settings, "upgrade", "head", history="platform")
    await platform_engine.dispose()
    async with app.connect() as conn:
        rows = (
            await conn.execute(text("select code, kind, unit, aggregation, billable from features"))
        ).all()
    assert {row.code: (row.kind, row.unit) for row in rows} == SEEDED_FEATURES
    assert all(row.aggregation is None and row.billable for row in rows)


async def test_a_plan_without_a_feature_leaves_it_off_for_the_tenant(
    owner: AsyncConnection, app: AppRole
) -> None:
    """P2-S07-AC1 and AC4 at the data layer: the tenant sees only its own rows, with the plan's limits."""
    tenant_a, tenant_b = await two_tenants(owner)
    voice, branches = (
        await add_feature(owner, "F11"),
        await add_feature(owner, "limit.branches", "limit", "branch"),
    )
    await owner.execute(ENTITLEMENT, entitlement(tenant_a, voice, enabled=False))
    await owner.execute(ENTITLEMENT, entitlement(tenant_a, branches, limit=3))
    await owner.execute(ENTITLEMENT, entitlement(tenant_b, voice))
    await owner.execute(ENTITLEMENT, entitlement(tenant_b, branches, limit=25))
    async with app.connect(tenant_a) as conn:
        seen_by_a = [tuple(row) for row in await conn.execute(CURRENT_ENTITLEMENTS)]
    async with app.connect(tenant_b) as conn:
        seen_by_b = [tuple(row) for row in await conn.execute(CURRENT_ENTITLEMENTS)]
        with pytest.raises(DBAPIError) as caught:
            await conn.execute(text("update tenant_entitlements set enabled = true"))
        assert sqlstate(caught.value) == "42501"
    async with app.connect() as conn:
        with pytest.raises(DBAPIError) as caught:
            await conn.execute(CURRENT_ENTITLEMENTS)
        assert sqlstate(caught.value) == "42501"
    assert seen_by_a == [("F11", "plan", False, None), ("limit.branches", "plan", True, 3)]
    assert seen_by_b == [("F11", "plan", True, None), ("limit.branches", "plan", True, 25)]


async def request_override(
    owner: AsyncConnection,
    operator: uuid.UUID,
    tenant: uuid.UUID | None,
    code: str | None = "F10.regional",
    *,
    enabled: bool | None = True,
    limit: int | None = None,
    reason: str | None = ADD_ON,
) -> uuid.UUID:
    parameters = {
        "session": await sign_in(owner, operator),
        "tenant": tenant,
        "code": code,
        "enabled": enabled,
        "limit": limit,
        "reason": reason,
    }
    value = await owner.scalar(REQUEST_OVERRIDE, parameters)
    assert value is not None
    return uuid.UUID(str(value))


async def approve_override(owner: AsyncConnection, operator: uuid.UUID, request: uuid.UUID) -> object:
    return await owner.scalar(APPROVE_OVERRIDE, {"session": await sign_in(owner, operator), "id": request})


async def withdraw_request(owner: AsyncConnection, operator: uuid.UUID, request: uuid.UUID) -> object:
    return await owner.scalar(WITHDRAW_REQUEST, {"session": await sign_in(owner, operator), "id": request})


async def test_an_override_is_requested_by_one_operator_and_approved_by_another(
    owner: AsyncConnection, app: AppRole
) -> None:
    """P2-S07-AC3 at the data layer: an ops add-on is an override row, asked for by one operator and
    approved by another through the two functions; a request has no effect until it is approved, and an
    approved override is replaced by the next one."""
    tenant_a, _ = await two_tenants(owner)
    languages = await add_feature(owner, "F10.regional")
    ravi, asha = await add_operator(owner, "ravi"), await add_operator(owner, "asha")
    await owner.execute(ENTITLEMENT, entitlement(tenant_a, languages, enabled=False))
    request = await request_override(owner, ravi, tenant_a)
    async with app.connect(tenant_a) as conn:
        assert [tuple(row) for row in await conn.execute(CURRENT_ENTITLEMENTS)] == [
            ("F10.regional", "plan", False, None)
        ]
    with pytest.raises(DBAPIError) as caught:
        await owner.scalar(APPROVE_OVERRIDE, {"session": token_hash(), "id": request})
    assert (sqlstate(caught.value), NO_SESSION in str(caught.value)) == ("42501", True)
    with pytest.raises(DBAPIError) as caught:
        await approve_override(owner, ravi, request)
    assert (sqlstate(caught.value), "segregation_of_duties" in str(caught.value)) == ("42501", True)
    assert await approve_override(owner, asha, request) == request
    assert await approve_override(owner, asha, request) is None
    async with app.connect(tenant_a) as conn:
        assert [tuple(row) for row in await conn.execute(CURRENT_ENTITLEMENTS)] == [
            ("F10.regional", "override", True, None),
            ("F10.regional", "plan", False, None),
        ]
    change = await request_override(owner, asha, tenant_a, enabled=False)
    assert await approve_override(owner, ravi, change) == change
    rows = await owner.execute(
        text(
            "select id, enabled, requested_by_operator_id, approved_by_operator_id, "
            "effective_to is null as current from tenant_entitlements where source = 'override' "
            "order by created_at"
        )
    )
    assert {row.id: tuple(row)[1:] for row in rows} == {
        request: (True, ravi, asha, False),
        change: (False, asha, ravi, True),
    }
    async with app.connect(tenant_a) as conn:
        assert [tuple(row) for row in await conn.execute(CURRENT_ENTITLEMENTS)] == [
            ("F10.regional", "override", False, None),
            ("F10.regional", "plan", False, None),
        ]


async def test_an_override_request_checks_its_arguments_before_it_writes(owner: AsyncConnection) -> None:
    tenant_a, _ = await two_tenants(owner)
    await add_feature(owner, "F10.regional")
    ravi = await add_operator(owner, "ravi")
    cases: list[tuple[uuid.UUID | None, str | None, bool | None, int | None, str | None]] = [
        (tenant_a, "F10.regional", True, None, None),
        (tenant_a, "F10.regional", True, None, "Tamil pilot"),
        (tenant_a, "F10.regional", True, None, "x" * 501),
        (tenant_a, "F10.regional", None, None, ADD_ON),
        (tenant_a, None, True, None, ADD_ON),
        (tenant_a, "F10.unknown", True, None, ADD_ON),
        (None, "F10.regional", True, None, ADD_ON),
        (uuid.uuid7(), "F10.regional", True, None, ADD_ON),
        (tenant_a, "F10.regional", True, -1, ADD_ON),
    ]
    for tenant, code, enabled, limit, reason in cases:
        with pytest.raises(DBAPIError) as caught:
            await request_override(owner, ravi, tenant, code, enabled=enabled, limit=limit, reason=reason)
        assert sqlstate(caught.value) == "22023", (code, enabled, limit, reason)
        assert "Failing row" not in str(caught.value)
    assert await owner.scalar(text("select count(*) from tenant_entitlements")) == 0


async def test_an_approved_override_is_never_changed_or_deleted(owner: AsyncConnection) -> None:
    """Review follow-up: approved rows are immutable, a change is a new request, and the ops role writes
    overrides only through the functions."""
    tenant_a, tenant_b = await two_tenants(owner)
    languages = await add_feature(owner, "F10.regional")
    voice = await add_feature(owner, "F11")
    ravi, asha = await add_operator(owner, "ravi"), await add_operator(owner, "asha")
    approved = await request_override(owner, ravi, tenant_a)
    await approve_override(owner, asha, approved)
    pending = await request_override(owner, ravi, tenant_a, "F11")
    changes = {
        "update tenant_entitlements set enabled = false where id = :id": None,
        "update tenant_entitlements set limit_value = 5 where id = :id": None,
        "update tenant_entitlements set tenant_id = :other where id = :id": tenant_b,
        "update tenant_entitlements set feature_id = :other where id = :id": voice,
        "update tenant_entitlements set source = 'pilot' where id = :id": None,
        "update tenant_entitlements set requested_by_operator_id = :other where id = :id": asha,
        "update tenant_entitlements set approved_by_operator_id = :other where id = :id": ravi,
        "update tenant_entitlements set reason = 'Changed reason, order 2027-115' where id = :id": None,
        "update tenant_entitlements set effective_from = now() - interval '1 day' where id = :id": None,
    }
    async with acting_as(owner, asha):
        for statement, other in changes.items():
            parameters = {"id": approved} if other is None else {"id": approved, "other": other}
            with pytest.raises(DBAPIError) as caught:
                await owner.execute(text(statement), parameters)
            assert sqlstate(caught.value) == "42501", statement
        with pytest.raises(DBAPIError) as caught:
            await owner.execute(text("delete from tenant_entitlements where id = :id"), {"id": approved})
        assert sqlstate(caught.value) == "42501"
        with pytest.raises(DBAPIError) as caught:
            await owner.execute(
                text("update tenant_entitlements set enabled = false where id = :id"), {"id": pending}
            )
        assert sqlstate(caught.value) == "42501"
        for insert in (
            entitlement(tenant_b, languages, source="override", reason=ADD_ON, requester=ravi, approver=asha),
            entitlement(tenant_b, languages, source="override", reason=ADD_ON, requester=ravi),
        ):
            with pytest.raises(DBAPIError) as caught:
                await owner.execute(ENTITLEMENT, insert)
            assert sqlstate(caught.value) == "42501"
    async with acting_as(owner, ravi):
        with pytest.raises(DBAPIError) as caught:
            await owner.execute(
                text("update tenant_entitlements set approved_by_operator_id = :ravi where id = :id"),
                {"id": pending, "ravi": ravi},
            )
        assert (sqlstate(caught.value), "segregation_of_duties" in str(caught.value)) == ("42501", True)
    assert (
        await owner.execute(text("delete from tenant_entitlements where id = :id"), {"id": pending})
    ).rowcount == 1
    await owner.execute(ENTITLEMENT, entitlement(tenant_b, languages))
    with pytest.raises(IntegrityError, match="ux_tenant_entitlements_current"):
        await owner.execute(ENTITLEMENT, entitlement(tenant_b, languages))
    with pytest.raises(IntegrityError, match="ck_tenant_entitlements_source"):
        await owner.execute(ENTITLEMENT, entitlement(tenant_b, languages, source="trial"))
    with pytest.raises(IntegrityError, match="ck_tenant_entitlements_effective_to"):
        await owner.execute(
            text(
                "update tenant_entitlements set effective_to = effective_from - interval '1 second' "
                "where source = 'plan'"
            )
        )
    assert await owner.scalar(
        text("select enabled from tenant_entitlements where id = :id"), {"id": approved}
    )


async def test_only_the_requester_withdraws_a_request_and_entitlements_are_otherwise_kept(
    owner: AsyncConnection,
) -> None:
    """Review follow-up: an override request is withdrawn through the function by the operator who made it;
    approved overrides and plan rows are never deleted, by any role."""
    tenant_a, _ = await two_tenants(owner)
    await add_feature(owner, "F10.regional")
    voice = await add_feature(owner, "F11")
    ravi, asha = await add_operator(owner, "ravi"), await add_operator(owner, "asha")
    plan_id = uuid.uuid7()
    await owner.execute(ENTITLEMENT, entitlement(tenant_a, voice, id=plan_id))
    pending = await request_override(owner, ravi, tenant_a)
    with pytest.raises(DBAPIError) as caught:
        await withdraw_request(owner, asha, pending)
    assert (sqlstate(caught.value), "requester" in str(caught.value)) == ("42501", True)
    with pytest.raises(DBAPIError) as caught:
        await owner.scalar(WITHDRAW_REQUEST, {"session": await sign_in(owner, ravi), "id": None})
    assert sqlstate(caught.value) == "22023"
    assert await withdraw_request(owner, ravi, pending) == pending
    assert await withdraw_request(owner, ravi, pending) is None
    approved = await request_override(owner, ravi, tenant_a)
    await approve_override(owner, asha, approved)
    assert await withdraw_request(owner, ravi, approved) is None
    assert await withdraw_request(owner, ravi, plan_id) is None
    for row_id in (approved, plan_id):
        with pytest.raises(DBAPIError) as caught:
            await owner.execute(text("delete from tenant_entitlements where id = :id"), {"id": row_id})
        assert sqlstate(caught.value) == "42501", row_id
    remaining = await owner.execute(text("select id from tenant_entitlements"))
    assert set(remaining.scalars()) == {approved, plan_id}


async def test_the_feature_catalogue_keeps_kinds_units_and_aggregation_consistent(
    owner: AsyncConnection,
) -> None:
    feature = text(
        "insert into features (code, name, kind, unit, aggregation, billable) "
        "values (:code, 'Feature', :kind, :unit, :aggregation, :billable)"
    )
    valid = {"code": "meter.whatsapp_message", "kind": "meter", "unit": "message", "aggregation": "sum"}
    await owner.execute(feature, valid | {"billable": True})
    await owner.execute(feature, valid | {"code": "meter.abha_verified", "unit": "count", "billable": False})
    cases: dict[str, dict[str, object]] = {
        "ck_features_unit": {"code": "limit.seats", "kind": "limit", "unit": None, "aggregation": None},
        "ck_features_aggregation": {
            "code": "meter.sms_segment",
            "kind": "meter",
            "unit": "sms",
            "aggregation": None,
        },
        "ck_features_billable": {
            "code": "F11",
            "kind": "switch",
            "unit": None,
            "aggregation": None,
            "billable": False,
        },
        "ck_features_code": {"code": "limit.voice", "kind": "switch", "unit": None, "aggregation": None},
        "ck_features_unit_value": {"code": "limit.beds", "kind": "limit", "unit": "bed", "aggregation": None},
    }
    for constraint, values in cases.items():
        with pytest.raises(IntegrityError, match=constraint):
            await owner.execute(feature, {"billable": True, **values})
    for code in ("f11", "F11 ", "meter.WhatsApp", "F", "limit."):
        with pytest.raises(IntegrityError, match="ck_features_code"):
            await owner.execute(
                feature, {"code": code, "kind": "switch", "unit": None, "aggregation": None, "billable": True}
            )


async def test_a_plan_lists_its_features_and_a_used_feature_cannot_be_deleted(owner: AsyncConnection) -> None:
    plan_id, voice = uuid.uuid7(), await add_feature(owner, "F11")
    branches = await add_feature(owner, "limit.branches", "limit", "branch")
    await owner.execute(
        text("insert into plans (id, code, name, status) values (:id, 'hospital', 'Hospital', 'active')"),
        {"id": plan_id},
    )
    plan_feature = text(
        "insert into plan_features (plan_id, feature_id, limit_value) values (:plan, :feature, :limit)"
    )
    await owner.execute(plan_feature, {"plan": plan_id, "feature": voice, "limit": None})
    await owner.execute(plan_feature, {"plan": plan_id, "feature": branches, "limit": 3})
    with pytest.raises(IntegrityError, match="pk_plan_features"):
        await owner.execute(plan_feature, {"plan": plan_id, "feature": voice, "limit": None})
    with pytest.raises(IntegrityError, match="ck_plan_features_limit_value"):
        await owner.execute(
            text("update plan_features set limit_value = -1 where feature_id = :feature"),
            {"feature": branches},
        )
    with pytest.raises(IntegrityError, match="fk_plan_features_feature_id"):
        await owner.execute(text("delete from features where id = :id"), {"id": voice})
    with pytest.raises(IntegrityError, match="ck_plans_status"):
        await owner.execute(text("update plans set status = 'archived' where id = :id"), {"id": plan_id})
    await owner.execute(text("delete from plans where id = :id"), {"id": plan_id})
    assert await owner.scalar(text("select count(*) from plan_features")) == 0


async def test_entitlement_privileges_follow_templates_t2_and_t3(
    settings: Settings, platform_engine: AsyncEngine, roles: SchemaSet
) -> None:
    schema = settings.db_test_platform_schema
    tables = ["features", "plans", "plan_features", "tenant_entitlements"]
    roles_checked = [roles.app_role, roles.gateway_role, roles.maintenance_role, roles.platform_ops_role]
    async with platform_engine.connect() as conn:
        rows = await conn.execute(
            text(
                "select r, t, p from unnest(cast(:roles as text[])) r, unnest(cast(:tables as text[])) t, "
                "unnest(cast(:privileges as text[])) p "
                "where has_table_privilege(r, format('%I.%I', cast(:schema as text), t), p)"
            ),
            {
                "roles": roles_checked,
                "tables": tables,
                "privileges": ["SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE", "REFERENCES", "TRIGGER"],
                "schema": schema,
            },
        )
        granted = {(role, table, privilege) for role, table, privilege in rows}
        columns = await conn.execute(
            text(
                "select p from unnest(cast(:privileges as text[])) p where has_any_column_privilege("
                "cast(:ops as text), format('%I.tenant_entitlements', cast(:schema as text)), p)"
            ),
            {"privileges": ["INSERT", "UPDATE"], "ops": roles.platform_ops_role, "schema": schema},
        )
        ops_column_writes = set(columns.scalars())
    ops, readers = roles.platform_ops_role, (roles.app_role, roles.gateway_role, roles.maintenance_role)
    # The ops role changes overrides only through the request, approve and withdraw functions.
    assert granted == (
        {(ops, table, p) for table in tables[:3] for p in ("SELECT", "INSERT", "UPDATE", "DELETE")}
        | {(ops, "tenant_entitlements", "SELECT")}
        | {(role, table, "SELECT") for table in tables[:3] for role in readers}
        | {(roles.app_role, "tenant_entitlements", "SELECT")}
    )
    assert ops_column_writes == set()


async def test_override_changes_are_audited_and_plan_rows_are_not(owner: AsyncConnection) -> None:
    """Review H9: an override's request, approval, replacement and withdrawal reach platform_audit_log with
    the operator who acted, without its reason."""
    tenant_a, _ = await two_tenants(owner)
    languages = await add_feature(owner, "F10.regional")
    await add_feature(owner, "F11")
    ravi, asha = await add_operator(owner, "ravi"), await add_operator(owner, "asha")
    await owner.execute(ENTITLEMENT, entitlement(tenant_a, languages, enabled=False))
    first = await request_override(owner, ravi, tenant_a)
    await approve_override(owner, asha, first)
    second = await request_override(owner, asha, tenant_a, enabled=False)
    await approve_override(owner, ravi, second)
    withdrawn = await request_override(owner, ravi, tenant_a, "F11")
    assert await withdraw_request(owner, ravi, withdrawn) == withdrawn
    rows = (
        await owner.execute(
            text(
                "select actor_type, actor_id, tenant_id, action, target_type, target_id, "
                "coalesce(cast(before_image as text), '') || coalesce(cast(after_image as text), '') as "
                "images "
                "from platform_audit_log order by id"
            )
        )
    ).all()
    assert [(row.action, row.actor_id, row.target_id) for row in rows] == [
        ("tenant_entitlements.insert", str(ravi), str(first)),
        ("tenant_entitlements.update", str(asha), str(first)),
        ("tenant_entitlements.insert", str(asha), str(second)),
        ("tenant_entitlements.update", str(ravi), str(first)),
        ("tenant_entitlements.update", str(ravi), str(second)),
        ("tenant_entitlements.insert", str(ravi), str(withdrawn)),
        ("tenant_entitlements.delete", str(ravi), str(withdrawn)),
    ]
    assert all(row.tenant_id == tenant_a and row.target_type == "tenant_entitlement" for row in rows)
    assert all('"source": "override"' in row.images and "order 2027-114" not in row.images for row in rows)
