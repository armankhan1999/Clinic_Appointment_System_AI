"""GET /api/patient/v1/tenant on the real schemas (P8-S01-T02; P8-S01-AC1, P8-S02-AC3; backend LLD 6.3, 7.4).

The app reads as clinic_test_app: the host through the platform schema's two lookup functions, the details
inside the tenant's transaction. Rows are arranged as clinic_migrator, the owner.
"""

import asyncio
import uuid
from contextvars import Context

import httpx
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from clinic.api.app import create_app
from clinic.config import Settings

from .test_platform_schema import add_cluster, add_tenant, on_schema
from .test_tenant_foundation import schema_tx

TENANT = "/api/patient/v1/tenant"
ADD_DOMAIN = text(
    "insert into tenant_domains (id, tenant_id, host, kind, status) "
    "values (:id, :tenant, :host, :kind, :status)"
)
ORGANISATION = text(
    "insert into organisations (tenant_id, legal_name, display_name, kind) "
    "values (:tenant, 'Any Hospitals Pvt Ltd', 'Any Hospitals', 'hospital')"
)
SETTINGS_OF = text(
    "insert into clinic_settings (id, tenant_id, clinic_name, phone, address, staff_hours_text, timezone, "
    "emergency_number) values (1, :tenant, 'Sunrise Hospitals', '+91 22 5550 0100', '1 Hill Road, Mumbai', "
    "'Mon to Sat, 8 am to 8 pm', 'Asia/Kolkata', '108')"
)


async def test_only_a_verified_patient_host_of_an_active_tenant_is_served_and_only_its_own_details(
    settings: Settings,
    platform_engine: AsyncEngine,
    migrator_engine: AsyncEngine,
    test_engine: AsyncEngine,
    clean_platform: None,
    clean_db: None,
    context_misses: list[str],
) -> None:
    context_misses.clear()
    async with on_schema(platform_engine, settings.db_test_platform_schema) as owner:
        cluster = await add_cluster(owner)
        tenants = {
            status: await add_tenant(owner, cluster, f"{status}-hospital", status=status)
            for status in ("active", "onboarding", "suspended", "offboarding", "closed")
        }
        sunrise, dawn = tenants["active"], await add_tenant(owner, cluster, "dawn-clinic", status="active")
        await owner.execute(text("update tenants set default_locale = 'hi' where id = :id"), {"id": sunrise})
        served = [
            (sunrise, "sunrise.example", "patient_web", "active"),
            (dawn, "dawn.example", "patient_web", "active"),
        ]
        refused = [
            (sunrise, "pending.sunrise.example", "patient_web", "pending_dns"),
            (sunrise, "verifying.sunrise.example", "patient_web", "verifying"),
            (sunrise, "disabled.sunrise.example", "patient_web", "disabled"),
            (sunrise, "staff.sunrise.example", "staff_web", "active"),
            (sunrise, "www.sunrise.example", "widget_origin", "active"),
            *[
                (tenant, f"{status}.example", "patient_web", "active")
                for status, tenant in tenants.items()
                if status != "active"
            ],
        ]
        await owner.execute(
            ADD_DOMAIN,
            [
                {"id": uuid.uuid7(), "tenant": tenant, "host": host, "kind": kind, "status": status}
                for tenant, host, kind, status in (*served, *refused)
            ],
        )
        await owner.commit()
    for tenant in (sunrise, dawn):
        async with schema_tx(migrator_engine, settings.db_test_schema, tenant) as conn:
            await conn.execute(ORGANISATION, {"tenant": tenant})
    async with schema_tx(migrator_engine, settings.db_test_schema, sunrise) as conn:
        await conn.execute(SETTINGS_OF, {"tenant": sunrise})

    app = create_app(
        settings.model_copy(update={"env": "test", "db_platform_schema": settings.db_test_platform_schema}),
        session_factory=async_sessionmaker(test_engine, expire_on_commit=False),
    )

    async def ask(*hosts: str) -> list[httpx.Response]:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as client:
            asked = [
                client.get(TENANT, headers={"Host": host, "X-Request-ID": "same-id-1"}) for host in hosts
            ]
            return await asyncio.gather(*asked)

    async def as_a_stranger(*hosts: str) -> list[httpx.Response]:
        """Outside the tenant 1 scope that the integration suite gives every test."""
        return await asyncio.create_task(ask(*hosts), context=Context())

    own, others = await as_a_stranger("Sunrise.Example:443", "dawn.example")
    assert (own.status_code, own.json()) == (
        200,
        {
            "name": "Sunrise Hospitals",
            "phone": "+91 22 5550 0100",
            "address": "1 Hill Road, Mumbai",
            "front_desk_hours": "Mon to Sat, 8 am to 8 pm",
            "timezone": "Asia/Kolkata",
            "default_locale": "hi",
        },
    )
    # The single Phase 1 row belongs to Sunrise: the row-level policy and the unit of work's tenant filter
    # both keep it from Dawn's page.
    assert (others.status_code, others.json()["code"]) == (500, "INTERNAL")
    assert "Sunrise" not in others.text

    answers = await as_a_stranger("unknown.example", *[host for _, host, _, _ in refused])
    assert {answer.status_code for answer in answers} == {404}
    assert {answer.content for answer in answers} == {answers[0].content}, "one answer for every refused host"
    assert {str(sorted(answer.headers.items())) for answer in answers} == {
        str(sorted(answers[0].headers.items()))
    }

    # No statement can move a row to another tenant (revision 0009), not even the owner's.
    async with schema_tx(migrator_engine, settings.db_test_schema, sunrise) as conn:
        await conn.execute(text("delete from clinic_settings"))
    async with schema_tx(migrator_engine, settings.db_test_schema, dawn) as conn:
        await conn.execute(SETTINGS_OF, {"tenant": dawn})
    own, others = await as_a_stranger("sunrise.example", "dawn.example")
    assert (own.status_code, others.status_code) == (500, 200)
    assert others.json()["default_locale"] == "en"

    async with on_schema(platform_engine, settings.db_test_platform_schema, autocommit=True) as owner:
        await owner.execute(text("update tenants set tier = 'dedicated' where id = :id"), {"id": dawn})
    [dedicated] = await as_a_stranger("dawn.example")
    assert dedicated.status_code == 500, (
        "this process has no engine for it, and the shared one is not an answer"
    )
    assert context_misses == [], "the lookup is the only statement without a tenant"
