"""`GET /api/v1/availability/earliest` through the real app: plan feature F1.chain, the caller's role, strict
parameters and the response shape (E01-S08-T02; backend LLD 7.3)."""

from collections.abc import AsyncIterator

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, AsyncSession, async_sessionmaker

from clinic.config import Settings
from clinic.shared.tenancy import TENANT_1_ID

from ..api_harness import add_staff, api_client, login
from ..conftest import seed_platform
from ..test_platform_schema import add_cluster, on_schema
from .chain import MONDAY, NOW, at, build_chain

Factory = async_sessionmaker[AsyncSession]
ENTITLE = text(
    "insert into tenant_entitlements (tenant_id, feature_id, source, enabled, effective_from) "
    "select :tenant, id, 'plan', true, now() - interval '1 day' from features where code = 'F1.chain'"
)


@pytest.fixture
async def owner(
    settings: Settings, platform_engine: AsyncEngine, clean_platform: None
) -> AsyncIterator[AsyncConnection]:
    """Tenant 1 in an emptied platform catalogue, without plan features; removed again after the test."""
    await seed_platform(platform_engine, settings)
    async with on_schema(platform_engine, settings.db_test_platform_schema, autocommit=True) as conn:
        cluster = await add_cluster(conn, "scheduling-test")
        await conn.execute(
            text(
                "insert into tenants (id, slug, legal_name, display_name, db_cluster_id, kms_key_arn) "
                "values (:id, 'demo-clinic-sched', 'Demo Family Clinic', 'Demo Family Clinic', :cluster, "
                "'local:key-file')"
            ),
            {"id": TENANT_1_ID, "cluster": cluster},
        )
        try:
            yield conn
        finally:
            # Entitlements are never deleted (they end), so the rows go the way clean_platform empties them;
            # the seeded features and role templates stay for the next file.
            await conn.execute(text("truncate table tenant_entitlements, tenants, db_clusters cascade"))


async def test_the_search_needs_the_chain_plan_and_answers_branches_in_the_neutral_order(
    settings: Settings, session_factory: Factory, owner: AsyncConnection
) -> None:
    chain = await build_chain(session_factory)
    await add_staff(session_factory, "desk", "receptionist")
    path = f"/api/v1/availability/earliest?department_id={chain.ortho}&near_branch_id={chain.koramangala}"

    async with api_client(settings, session_factory, clock=lambda: NOW) as client:
        await login(client, "desk")
        refused = await client.get(path)
    assert refused.status_code == 403
    assert refused.json()["code"] == "FEATURE_NOT_IN_PLAN"

    await owner.execute(ENTITLE, {"tenant": TENANT_1_ID})
    async with api_client(settings, session_factory, clock=lambda: NOW) as client:
        await login(client, "desk")
        found = await client.get(f"{path}&per_branch=1&language=hi")
        half_point = await client.get(
            f"/api/v1/availability/earliest?department_id={chain.ortho}&near_latitude=12.9"
        )
        unknown_area = await client.get(
            f"/api/v1/availability/earliest?department_id={chain.ortho}&near_branch_id={chain.ortho}"
        )
        undeclared = await client.get(f"{path}&fee_paise=0")

    assert found.status_code == 200, found.text
    body = found.json()
    assert body["order_rule"] == "time_distance_language"
    assert [(b["branch_name"], b["availability_unconfirmed"]) for b in body["branches"]] == [
        ("Indiranagar", True),
        ("Koramangala", False),
        ("Whitefield", False),
    ]
    koramangala = body["branches"][1]
    assert koramangala["distance_km"] == 0.0
    assert koramangala["time_zone"] == "Asia/Kolkata"
    assert koramangala["slots"] == [
        {
            "doctor_id": str(chain.mehta),
            "doctor_name": "Dr. Arjun Mehta",
            "department_id": str(chain.ortho),
            "start": at(MONDAY, 9).isoformat().replace("+00:00", "Z"),
            "end": at(MONDAY, 9, 30).isoformat().replace("+00:00", "Z"),
            "language_match": True,
            "bookable": True,
            "availability_unconfirmed": False,
        }
    ]
    assert body["branches"][0]["slots"][0]["bookable"] is False
    assert "fee" not in found.text  # nothing about money in a neutral search
    for refused_request in (half_point, unknown_area, undeclared):
        assert refused_request.status_code == 422, refused_request.text
        assert refused_request.json()["code"] == "VALIDATION_ERROR"
    assert unknown_area.json()["errors"][0]["pointer"] == "/near_branch_id"
