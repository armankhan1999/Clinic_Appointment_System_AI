"""Revision p009 on `platform_test`: the plans of backend LLD 11.3, tenant 1 on the Clinic plan, the specialty
list of D-82, and a downgrade that keeps other tenants' contracts (P2-S07-T03, E01-S03-T01, rule M-12)."""

import subprocess
import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from clinic.config import Settings
from clinic.shared.tenancy import TENANT_1_ID

from .conftest import run_alembic
from .test_platform_schema import add_cluster, on_schema

HOSPITAL = {
    "F1.departments", "F4", "F8", "F10.regional", "F11", "F12", "F13", "F14.risk", "F14.risk_model", "F15",
    "F16", "F17", "F18.scorecards", "F19", "F20", "F21",
}  # fmt: skip
NEVER_IN_A_PLAN = {"F15.dictation", "F22.embedded_bi"}


async def features_of(conn: AsyncConnection, plan: str) -> dict[str, Any]:
    rows = await conn.execute(
        text(
            "select f.code, pf.limit_value from plan_features pf join plans p on p.id = pf.plan_id "
            "join features f on f.id = pf.feature_id where p.code = :plan and pf.enabled"
        ),
        {"plan": plan},
    )
    return {row.code: row.limit_value for row in rows}


async def add_tenant_one(conn: AsyncConnection) -> None:
    cluster = await add_cluster(conn)
    await conn.execute(
        text(
            "insert into tenants (id, slug, legal_name, display_name, db_cluster_id, kms_key_arn) "
            "values (:id, 'demo', 'Demo Family Clinic', 'Demo Family Clinic', :cluster, 'local:key-file')"
        ),
        {"id": TENANT_1_ID, "cluster": cluster},
    )


@pytest.fixture
async def catalogue(
    settings: Settings, platform_engine: AsyncEngine, clean_platform: None
) -> AsyncIterator[AsyncConnection]:
    """p009 run again on a cluster that holds tenant 1, as the dev database does; other tests empty the
    platform tables."""
    run_alembic(settings, "downgrade", "p006", history="platform")
    async with on_schema(platform_engine, settings.db_test_platform_schema, autocommit=True) as conn:
        await add_tenant_one(conn)
    run_alembic(settings, "upgrade", "head", history="platform")
    await platform_engine.dispose()
    async with on_schema(platform_engine, settings.db_test_platform_schema, autocommit=True) as conn:
        yield conn


async def test_the_three_plans_follow_backend_lld_11_3(catalogue: AsyncConnection) -> None:
    plans = await catalogue.execute(text("select code, status from plans order by sort_order"))
    assert [tuple(row) for row in plans] == [
        ("clinic", "active"),
        ("hospital", "active"),
        ("hospital_chain", "active"),
    ]
    assert await features_of(catalogue, "clinic") == {"limit.branches": 1}
    assert await features_of(catalogue, "hospital") == dict.fromkeys(HOSPITAL) | {
        "limit.branches": 1,
        "limit.connectors": 1,
    }
    chain = await features_of(catalogue, "hospital_chain")
    assert chain == dict.fromkeys(HOSPITAL | {"F1.chain", "F4.hub", "F22"}) | {
        "limit.branches": None,
        "limit.connectors": None,
    }, "a chain's facility and connector numbers are contracted per tenant"
    for plan in ("clinic", "hospital", "hospital_chain"):
        assert NEVER_IN_A_PLAN.isdisjoint(await features_of(catalogue, plan))


async def test_the_specialty_list_is_the_starter_catalogue(catalogue: AsyncConnection) -> None:
    names = (await catalogue.execute(text("select name from specialties order by name"))).scalars().all()
    assert len(names) == 13
    assert {"General Medicine", "Obstetrics and Gynaecology", "ENT", "Emergency Medicine"} <= set(names)


async def test_tenant_one_is_on_the_clinic_plan(catalogue: AsyncConnection) -> None:
    rows = await catalogue.execute(
        text(
            "select f.code, e.source, e.enabled, e.limit_value from tenant_entitlements e "
            "join features f on f.id = e.feature_id where e.tenant_id = :tenant and e.effective_to is null"
        ),
        {"tenant": TENANT_1_ID},
    )
    assert [tuple(row) for row in rows] == [("limit.branches", "plan", True, 1)]


async def test_the_downgrade_keeps_other_tenants_contracts(
    settings: Settings, platform_engine: AsyncEngine, catalogue: AsyncConnection
) -> None:
    other = uuid.uuid7()
    await catalogue.execute(
        text(
            "insert into tenants (id, slug, legal_name, display_name, db_cluster_id, kms_key_arn) "
            "select :id, 'north', 'North Hospital', 'North Hospital', db_cluster_id, 'local:key-file' "
            "from tenants where id = :tenant"
        ),
        {"id": other, "tenant": TENANT_1_ID},
    )
    await catalogue.execute(
        text(
            "insert into tenant_entitlements (tenant_id, feature_id, source, enabled, limit_value) "
            "select :id, id, 'plan', true, 4 from features where code = 'limit.branches'"
        ),
        {"id": other},
    )
    try:
        with pytest.raises(subprocess.CalledProcessError) as caught:
            run_alembic(settings, "downgrade", "p006", history="platform")
        assert "p009 downgrade refused: 1 plan entitlements of other tenants" in caught.value.stderr
        assert str(other) not in caught.value.stderr

        run_alembic(settings, "-x", "allow_data_loss=p009", "downgrade", "p006", history="platform")
        await platform_engine.dispose()
        async with on_schema(platform_engine, settings.db_test_platform_schema) as conn:
            assert await conn.scalar(text("select to_regclass('specialties')")) is None
            assert await conn.scalar(text("select count(*) from plans")) == 0
            current = await conn.execute(
                text("select tenant_id from tenant_entitlements where effective_to is null")
            )
            assert current.scalars().all() == [other], "tenant 1's plan rows end; the contract of North stays"
        run_alembic(settings, "upgrade", "head", history="platform")
        await platform_engine.dispose()
        async with on_schema(platform_engine, settings.db_test_platform_schema) as conn:
            again = await conn.scalar(
                text(
                    "select count(*) from tenant_entitlements "
                    "where tenant_id = :tenant and effective_to is null"
                ),
                {"tenant": TENANT_1_ID},
            )
            assert again == 1, "the same revision goes down and up again"
    finally:
        run_alembic(settings, "upgrade", "head", history="platform")
        await platform_engine.dispose()
