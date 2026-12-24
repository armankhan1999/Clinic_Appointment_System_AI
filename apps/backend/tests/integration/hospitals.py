"""North and South Hospitals for the settings and organisation tests, through the real API and database.

North Hospital has three active branches: Main, Whitefield and Koramangala. Asha is its admin for the whole
hospital (Phase 1 role `admin`, template `branch_admin`). South Hospital is another tenant with one branch.
People whose roles cover one branch, and chain admins, are built from the platform's role templates, because
the role-assignment API arrives with P3-S05.
"""

import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from clinic.identity.app.access import Access, RoleGrant, StaffPrincipal
from clinic.org.app.branches import Branches
from clinic.org.app.departments import Departments
from clinic.platform.app.entitlements import Entitlements
from clinic.platform.app.tenant_settings import TenantSettings
from clinic.platform.infra.entitlements import SqlEntitlementStore
from clinic.platform.infra.queued_messages import SqlQueuedMessages
from clinic.services.clinic_settings import ClinicSettingsService

from .test_platform_schema import on_schema
from .test_staff_sign_in_api import World
from .test_tenant_foundation import schema_tx

TENANT, BRANCH = "/api/v1/tenant/settings", "/api/v1/branches/{}/settings"
NORTH_PLACES = """
insert into clinic_settings (clinic_name, phone, address, staff_hours_text, timezone, emergency_number,
 emergency_phrases) values ('North Hospital', '+918040001234', '1 Hill Road', '9 to 5', 'Asia/Kolkata', '112',
 '{chest pain}');
insert into branches (id, code, name, kind, address, city, state_code, pincode, phone, status) values
 (:main, 'main', 'Main', 'hospital', '1 Hill Road', 'Bengaluru', 'KA', '560001', '+918040001234', 'active'),
 (:whitefield, 'whitefield', 'Whitefield', 'hospital', '2 Lake Road', 'Bengaluru', 'KA', '560066',
  '+918040001235', 'active'),
 (:koramangala, 'koramangala', 'Koramangala', 'clinic', '3 Ring Road', 'Bengaluru', 'KA', '560034',
  '+918040001236', 'active')
"""
SOUTH_PLACES = """
insert into clinic_settings (clinic_name, phone, address, staff_hours_text, timezone, emergency_number)
 values ('South Hospital', '+914440001234', '9 Beach Road', '8 to 8', 'Asia/Kolkata', '108');
insert into branches (id, code, name, kind, address, city, state_code, pincode, phone, status) values
 (:chennai, 'chennai', 'Chennai', 'hospital', '9 Beach Road', 'Chennai', 'TN', '600001', '+914440001234',
  'active')
"""


@dataclass
class Hospitals:
    world: World
    factory: async_sessionmaker[AsyncSession]
    ids: dict[str, uuid.UUID]

    async def run(self, tenant: uuid.UUID, sql: str, **values: Any) -> list[Any]:
        async with schema_tx(self.world.tenants, self.world.settings.db_test_schema, tenant) as conn:
            result = await conn.execute(text(sql), values)
            return list(result.all()) if result.returns_rows else []

    async def etag(self, path: str) -> str:
        answer = await self.world.client.get(path)
        assert answer.status_code == 200, answer.text
        return answer.headers["ETag"]

    async def patch(self, path: str, body: dict[str, Any], etag: str | None = None) -> httpx.Response:
        version = etag or await self.etag(path)
        return await self.world.client.patch(path, json=body, headers={"If-Match": version})

    async def principal(self, role: str, branch: str | None = None) -> StaffPrincipal:
        """A person of North Hospital whose `role` covers one branch, or all of them without one."""
        async with on_schema(self.world.owner, self.world.settings.db_test_platform_schema) as conn:
            permissions = await conn.scalar(
                text("select permissions from role_templates where code = :code"), {"code": role}
            )
        grant = RoleGrant(role, frozenset(permissions), self.ids[branch] if branch else None)
        user = self.world.staff[self.world.north]
        return StaffPrincipal(
            user, "asha", "Asha Rao", "admin", uuid.uuid7(), self.world.north, Access([grant])
        )

    def entitlements(self) -> Entitlements:
        """What a newly started process sees: nothing cached yet."""
        return Entitlements(SqlEntitlementStore(self.factory, self.world.settings.db_test_platform_schema))

    def service(self, *, key_service: bool = True) -> TenantSettings:
        return TenantSettings(
            self.factory,
            ClinicSettingsService(self.factory),
            self.entitlements(),
            SqlQueuedMessages(),
            key_service=key_service,
        )

    def branches(self, security_log: Callable[..., Any] | None = None) -> Branches:
        return Branches(
            self.factory,
            ClinicSettingsService(self.factory),
            self.entitlements(),
            clock=lambda: datetime.now(UTC),
            security_log=security_log,
        )

    def departments(self) -> Departments:
        return Departments(
            self.factory,
            ClinicSettingsService(self.factory),
            self.entitlements(),
            self.world.settings.db_test_platform_schema,
        )

    async def audit(self, tenant: uuid.UUID, action: str) -> list[dict[str, Any]]:
        rows = await self.run(
            tenant, "select args_json from audit_log where action = :action order by ts, id", action=action
        )
        return [row.args_json for row in rows]

    async def entitle(self, tenant: uuid.UUID, code: str, limit: int | None = None) -> None:
        async with on_schema(
            self.world.owner, self.world.settings.db_test_platform_schema, autocommit=True
        ) as conn:
            await conn.execute(
                text(
                    "insert into tenant_entitlements (tenant_id, feature_id, source, enabled, limit_value, "
                    "effective_from) select :tenant, id, 'plan', true, :limit, now() - interval '1 day' "
                    "from features where code = :code"
                ),
                {"tenant": tenant, "code": code, "limit": limit},
            )


async def open_hospitals(
    world: World, session_factory: async_sessionmaker[AsyncSession], *, features: Sequence[str] = ()
) -> Hospitals:
    """The two hospitals; North holds `features` before anyone signs in, so no process has cached its plan."""
    ids = {name: uuid.uuid7() for name in ("main", "whitefield", "koramangala", "chennai")}
    found = Hospitals(world, session_factory, ids)
    for statement in NORTH_PLACES.split(";\n"):
        await found.run(world.north, statement, **{k: v for k, v in ids.items() if f":{k}" in statement})
    for statement in SOUTH_PLACES.split(";\n"):
        await found.run(world.south, statement, **{k: v for k, v in ids.items() if f":{k}" in statement})
    for code in features:
        await found.entitle(world.north, code)
    await world.sign_in()
    return found


@pytest.fixture
async def hospitals(world: World, session_factory: async_sessionmaker[AsyncSession]) -> Hospitals:
    return await open_hospitals(world, session_factory)


def where(answer: httpx.Response, name: str) -> tuple[Any, str, Any]:
    setting = answer.json()["settings"][name]
    return setting["value"], setting["source"], setting["tenant_value"]


def pointers(answer: httpx.Response) -> dict[str, str]:
    return {each["pointer"]: each["code"] for each in answer.json()["errors"]}
