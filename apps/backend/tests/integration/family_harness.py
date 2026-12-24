"""One hospital for the family tests: tenant 1 is also served on a patient host, so the desk (Phase 1 sign-in,
tenant 1) and a caregiver's phone (patient app) work on the same hospital. Keys and the code sender are
stand-ins at their ports; everything else is the real app on the test schemas."""

import asyncio
import hashlib
import uuid
from collections.abc import AsyncIterator, Coroutine
from contextlib import asynccontextmanager
from contextvars import Context
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

import httpx
from fastapi import FastAPI
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from clinic.api.app import create_app
from clinic.config import Settings
from clinic.shared.crypto import Crypto
from clinic.shared.tenancy import TENANT_1_ID

from .api_harness import add_staff, ready
from .conftest import seed_platform
from .factories import make_clinic_settings
from .patient_doubles import RecordingSender, local_crypto
from .test_patient_api import ADD_DOMAIN
from .test_platform_schema import add_cluster, on_schema
from .test_tenant_foundation import schema_tx

HOST = "demo.example"
FAMILY = "/api/patient/v1/family"
SETTINGS = "/api/v1/tenant/settings/family"
ADD_TENANT_ONE = text(
    "insert into tenants (id, slug, legal_name, display_name, db_cluster_id, kms_key_arn) "
    "values (:id, 'demo-family-clinic', 'Demo Family Clinic Pvt Ltd', 'Demo Family Clinic', :cluster, "
    "'local:key-file')"
)
ADD_NOTICE = text(
    "insert into notice_versions (id, kind, locale, version_no, body_text, body_sha256, status, approved_by, "
    "published_at) values (:id, :kind, 'en', 1, :body, :sha, 'published', :by, now())"
)


async def outside[T](call: Coroutine[Any, Any, T]) -> T:
    """A browser's request: no tenant context comes with it."""
    return await asyncio.create_task(call, context=Context())


def years_ago(today: date, years: int, days: int = 0) -> str:
    try:
        day = today.replace(year=today.year - years)
    except ValueError:  # 29 February
        day = today.replace(year=today.year - years, day=28)
    return (day - timedelta(days=days)).isoformat()


@dataclass
class Clinic:
    desk: httpx.AsyncClient
    admin: httpx.AsyncClient
    phone: httpx.AsyncClient
    sender: RecordingSender
    settings: Settings
    tenants: AsyncEngine
    notices: dict[str, str]
    app: FastAPI
    # The app's own keys, for work a test runs outside a request (a job) on the rows the app sealed.
    crypto: Crypto
    keys: int = 0

    def key(self) -> dict[str, str]:
        self.keys += 1
        return {"Idempotency-Key": f"family-test-{self.keys:04d}"}

    async def rows(self, sql: str, **params: object) -> list[Any]:
        async with schema_tx(self.tenants, self.settings.db_test_schema, TENANT_1_ID) as conn:
            return list((await conn.execute(text(sql), params)).all())

    async def sign_in(self, number: str, phone: httpx.AsyncClient | None = None) -> dict[str, str]:
        """The caregiver's phone (`phone`, else the clinic's) signs in; answers the headers a write needs."""
        phone = phone or self.phone
        sent = await outside(phone.post("/api/patient/v1/otp/challenges", json={"phone": number}))
        verify = f"/api/patient/v1/otp/challenges/{sent.json()['challenge_id']}/verify"
        answer = await outside(phone.post(verify, json={"phone": number, "code": self.sender.last_code()}))
        assert answer.status_code == 200, answer.text
        return {"X-CSRF-Token": answer.json()["csrf_token"]}

    @asynccontextmanager
    async def another_phone(self) -> AsyncIterator[httpx.AsyncClient]:
        """A second phone with its own cookies, so two holders can be signed in at once."""
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app), base_url=f"https://{HOST}"
        ) as phone:
            phone.headers["User-Agent"] = "pytest-phone-2"
            yield phone

    async def add(self, headers: dict[str, str], **member: str) -> httpx.Response:
        return await outside(self.phone.post(FAMILY, json=member, headers={**headers, **self.key()}))


@asynccontextmanager
async def open_clinic(
    settings: Settings,
    platform_engine: AsyncEngine,
    migrator_engine: AsyncEngine,
    session_factory: async_sessionmaker[AsyncSession],
) -> AsyncIterator[Clinic]:
    """Call it after `clean_platform`: it adds tenant 1 to an empty platform schema."""
    await seed_platform(platform_engine, settings)
    async with on_schema(platform_engine, settings.db_test_platform_schema) as conn:
        cluster = await add_cluster(conn)
        await conn.execute(ADD_TENANT_ONE, {"id": TENANT_1_ID, "cluster": cluster})
        await conn.execute(text("insert into tenant_controls (tenant_id) values (:id)"), {"id": TENANT_1_ID})
        await conn.execute(text("update tenants set status = 'active' where id = :id"), {"id": TENANT_1_ID})
        await conn.execute(
            ADD_DOMAIN,
            {
                "id": uuid.uuid7(),
                "tenant": TENANT_1_ID,
                "host": HOST,
                "kind": "patient_web",
                "status": "active",
            },
        )
        await conn.commit()
    async with session_factory() as session, session.begin():
        await make_clinic_settings(session)
    await add_staff(session_factory, "admin", "admin")
    await add_staff(session_factory, "desk", "receptionist")
    notices: dict[str, str] = {}
    async with schema_tx(migrator_engine, settings.db_test_schema, TENANT_1_ID) as conn:
        approver = (
            await conn.execute(text("select id from staff_users where username = 'admin'"))
        ).scalar_one()
        for kind in ("consent_text", "guardian_consent"):
            body = f"The {kind.replace('_', ' ')} of the test hospital."
            notices[kind] = str(uuid.uuid7())
            await conn.execute(
                ADD_NOTICE,
                {
                    "id": notices[kind],
                    "kind": kind,
                    "body": body,
                    "sha": hashlib.sha256(body.encode()).digest(),
                    "by": approver,
                },
            )
    sender = RecordingSender()
    crypto = local_crypto()
    app = create_app(
        settings.model_copy(update={"env": "test", "db_platform_schema": settings.db_test_platform_schema}),
        readiness=ready,
        session_factory=session_factory,
        crypto=crypto,
        otp_sender=sender,
    )
    transport = httpx.ASGITransport(app=app)
    async with (
        httpx.AsyncClient(transport=transport, base_url="http://testserver") as desk,
        httpx.AsyncClient(transport=transport, base_url="http://testserver") as admin,
        httpx.AsyncClient(transport=transport, base_url=f"https://{HOST}") as phone,
    ):
        desk.headers["User-Agent"] = admin.headers["User-Agent"] = "pytest-desk"
        phone.headers["User-Agent"] = "pytest-phone"
        yield Clinic(desk, admin, phone, sender, settings, migrator_engine, notices, app, crypto)
