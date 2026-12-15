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
from .test_platform_identity import AppRole, add_operator, two_tenants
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


async def test_an_override_needs_a_reason_and_an_approving_operator(
    owner: AsyncConnection, app: AppRole
) -> None:
    """P2-S07-AC3 at the data layer: an ops add-on is an override row, asked for by one operator and
    approved by another; one current row per source."""
    tenant_a, _ = await two_tenants(owner)
    languages = await add_feature(owner, "F10.regional")
    requester, operator = await add_operator(owner, "ravi"), await add_operator(owner, "asha")
    await owner.execute(ENTITLEMENT, entitlement(tenant_a, languages, enabled=False))
    pilot = "Pilot of Tamil for the Chennai branch"
    for reason, asker, approver in (
        (None, requester, operator),
        (pilot, requester, None),
        (pilot, None, operator),
        (pilot, operator, operator),
    ):
        with pytest.raises(IntegrityError, match="ck_tenant_entitlements_override"):
            await owner.execute(
                ENTITLEMENT,
                entitlement(
                    tenant_a, languages, source="override", reason=reason, requester=asker, approver=approver
                ),
            )
    with pytest.raises(IntegrityError, match="ck_tenant_entitlements_reason"):
        await owner.execute(
            ENTITLEMENT,
            entitlement(
                tenant_a,
                languages,
                source="override",
                reason="Tamil pilot",
                requester=requester,
                approver=operator,
            ),
        )
    add_on = entitlement(
        tenant_a,
        languages,
        source="override",
        reason="Extra languages add-on, order 2027-114",
        requester=requester,
        approver=operator,
    )
    await owner.execute(ENTITLEMENT, add_on)
    with pytest.raises(IntegrityError, match="ux_tenant_entitlements_current"):
        await owner.execute(ENTITLEMENT, add_on | {"id": uuid.uuid7()})
    with pytest.raises(IntegrityError, match="ck_tenant_entitlements_source"):
        await owner.execute(ENTITLEMENT, entitlement(tenant_a, languages, source="trial"))
    with pytest.raises(IntegrityError, match="ck_tenant_entitlements_effective_to"):
        await owner.execute(
            text("update tenant_entitlements set effective_to = effective_from - interval '1 second'")
        )
    async with app.connect(tenant_a) as conn:
        rows = [tuple(row) for row in await conn.execute(CURRENT_ENTITLEMENTS)]
    assert rows == [("F10.regional", "override", True, None), ("F10.regional", "plan", False, None)]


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
    ops, readers = roles.platform_ops_role, (roles.app_role, roles.gateway_role, roles.maintenance_role)
    assert granted == (
        {(ops, table, p) for table in tables for p in ("SELECT", "INSERT", "UPDATE", "DELETE")}
        | {(role, table, "SELECT") for table in tables[:3] for role in readers}
        | {(roles.app_role, "tenant_entitlements", "SELECT")}
    )


async def test_override_changes_are_audited_and_plan_rows_are_not(owner: AsyncConnection) -> None:
    """Review H9: an override's insert, change and removal reach platform_audit_log, without its reason."""
    tenant_a, _ = await two_tenants(owner)
    languages = await add_feature(owner, "F10.regional")
    requester, approver = await add_operator(owner, "ravi"), await add_operator(owner, "asha")
    await owner.execute(ENTITLEMENT, entitlement(tenant_a, languages, enabled=False))
    add_on = entitlement(
        tenant_a,
        languages,
        source="override",
        reason="Extra languages add-on, order 2027-114",
        requester=requester,
        approver=approver,
    )
    await owner.execute(text("select set_config('app.operator_id', :id, false)"), {"id": str(approver)})
    try:
        await owner.execute(ENTITLEMENT, add_on)
        await owner.execute(
            text("update tenant_entitlements set effective_to = now() + interval '1 day' where id = :id"),
            {"id": add_on["id"]},
        )
        await owner.execute(text("delete from tenant_entitlements where id = :id"), {"id": add_on["id"]})
    finally:
        await owner.execute(text("select set_config('app.operator_id', '', false)"))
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
        ("tenant_entitlements.insert", str(approver), str(add_on["id"])),
        ("tenant_entitlements.update", str(approver), str(add_on["id"])),
        ("tenant_entitlements.delete", str(approver), str(add_on["id"])),
    ]
    assert all(row.tenant_id == tenant_a and row.target_type == "tenant_entitlement" for row in rows)
    assert all('"source": "override"' in row.images and "order 2027-114" not in row.images for row in rows)
