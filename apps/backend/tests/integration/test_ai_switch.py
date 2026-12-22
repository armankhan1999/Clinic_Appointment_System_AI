"""The AI switch of a tenant (P6-S08-AC3, AC4; platform revision p010): one step, audited, this tenant only.

Runs as the tenant's app role against `platform.set_tenant_ai_enabled` and `tenant_runtime_config`, so the
grants and the tenant binding of the definer function are tested as production uses them.
"""

import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, AsyncSession, async_sessionmaker

from clinic.assistant.app.admin import AssistantAdmin
from clinic.assistant.app.gate import TenantAiGate
from clinic.assistant.infra.ai_state import SqlAiStateStore
from clinic.config import Settings
from clinic.identity.app.access import Access, RoleGrant, SessionFacts, StaffPrincipal
from clinic.platform.app.entitlements import Entitlements
from clinic.platform.infra.entitlements import SqlEntitlementStore
from clinic.shared.errors import StepUpRequired, ValidationProblem
from clinic.shared.origin import Origin
from clinic.shared.ports import AuditEntry
from clinic.shared.tenancy import TENANT_1_ID, current_tenant

from .family_harness import ADD_TENANT_ONE
from .test_platform_schema import add_cluster, on_schema

TENANT_B = uuid.UUID("00000000-0000-7000-8000-0000000000b2")
ORIGIN = Origin(ip="203.0.113.9", user_agent="ai-switch-test")
REASON = "Wrong answers reported by the front desk"


class KeptAudit:
    def __init__(self) -> None:
        self.entries: list[AuditEntry] = []

    def write(self, session: AsyncSession, entry: AuditEntry) -> None:
        self.entries.append(entry)


@pytest.fixture
async def platform_rows(
    settings: Settings, platform_engine: AsyncEngine, clean_platform: None
) -> AsyncIterator[AsyncConnection]:
    async with on_schema(platform_engine, settings.db_test_platform_schema, autocommit=True) as conn:
        cluster = await add_cluster(conn)
        await conn.execute(ADD_TENANT_ONE, {"id": TENANT_1_ID, "cluster": cluster})
        await conn.execute(
            text(
                "insert into tenants (id, slug, legal_name, display_name, db_cluster_id, kms_key_arn) "
                "values (:id, 'other-hospital', 'Other Hospital Pvt Ltd', 'Other Hospital', :cluster, "
                "'local:key-file')"
            ),
            {"id": TENANT_B, "cluster": cluster},
        )
        for tenant in (TENANT_1_ID, TENANT_B):
            await conn.execute(text("insert into tenant_controls (tenant_id) values (:id)"), {"id": tenant})
        yield conn


def admin_principal(*, fresh: bool) -> StaffPrincipal:
    now = datetime.now(UTC)
    facts = SessionFacts(
        "passkey", now + timedelta(hours=8), mfa_at=now if fresh else now - timedelta(hours=1)
    )
    grant = RoleGrant("chain_admin", frozenset({"assistant.settings.manage"}), None)
    return StaffPrincipal(
        uuid.uuid7(), "asha", "Asha Rao", "admin", uuid.uuid7(), current_tenant().tenant_id, Access([grant]),
        facts,
    )  # fmt: skip


def services(
    settings: Settings, sessions: async_sessionmaker[AsyncSession]
) -> tuple[AssistantAdmin, TenantAiGate, KeptAudit]:
    schema = settings.db_test_platform_schema
    gate = TenantAiGate(SqlAiStateStore(sessions, schema))
    audit = KeptAudit()
    entitlements = Entitlements(SqlEntitlementStore(sessions, schema))
    admin = AssistantAdmin(sessions, audit, entitlements, gate, schema, step_up_max_age=timedelta(minutes=5))
    return admin, gate, audit


async def controls(conn: AsyncConnection, tenant: uuid.UUID) -> tuple[bool, str | None, str | None]:
    row = (
        await conn.execute(
            text(
                "select ai_enabled, ai_disabled_reason, updated_by from tenant_controls where tenant_id = :t"
            ),
            {"t": tenant},
        )
    ).one()
    return row.ai_enabled, row.ai_disabled_reason, row.updated_by


async def test_the_chain_admin_switches_ai_off_and_on_for_this_tenant_only(
    settings: Settings, session_factory: async_sessionmaker[AsyncSession], platform_rows: AsyncConnection
) -> None:
    admin, gate, audit = services(settings, session_factory)
    principal = admin_principal(fresh=True)
    assert (await gate.admit()).allowed  # read once, so the switch must drop this process's copy

    off = await admin.set_switch(principal, False, REASON, ORIGIN)

    assert off.ai_enabled is False
    assert (await gate.admit()).refusal == "ai_off"
    assert await controls(platform_rows, TENANT_1_ID) == (False, REASON, f"staff:{principal.user_id}")
    assert (await controls(platform_rows, TENANT_B))[0] is True
    [entry] = audit.entries
    assert entry.action == "ai.kill_switch_changed"
    assert (entry.before, entry.after) == ({"ai_enabled": True}, {"ai_enabled": False})
    assert REASON not in repr(entry)

    on = await admin.set_switch(principal, True, None, ORIGIN)

    assert on.ai_enabled is True
    assert (await gate.admit()).allowed
    assert await controls(platform_rows, TENANT_1_ID) == (True, None, f"staff:{principal.user_id}")


async def test_switching_off_needs_a_reason_and_a_fresh_second_factor(
    settings: Settings, session_factory: async_sessionmaker[AsyncSession], platform_rows: AsyncConnection
) -> None:
    admin, _, audit = services(settings, session_factory)

    with pytest.raises(ValidationProblem):
        await admin.set_switch(admin_principal(fresh=True), False, "   ", ORIGIN)
    with pytest.raises(StepUpRequired):
        await admin.set_switch(admin_principal(fresh=False), False, REASON, ORIGIN)

    assert (await controls(platform_rows, TENANT_1_ID))[0] is True
    assert audit.entries == []


async def test_a_tenant_without_its_platform_row_reads_as_ai_off(
    settings: Settings, session_factory: async_sessionmaker[AsyncSession], clean_platform: None
) -> None:
    state = await SqlAiStateStore(session_factory, settings.db_test_platform_schema).read(current_tenant())

    assert state.ai_enabled is False
