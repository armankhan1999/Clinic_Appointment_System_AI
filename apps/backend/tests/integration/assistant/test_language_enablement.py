"""E10-S06-AC2, AC3: a regional language is turned on only on a plan with F10.regional (403) and only once its
evaluation subset has passed (409); nothing is written when either refuses (CTL-03, CTL-51)."""

import uuid
from datetime import timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from clinic.assistant.app.admin import AssistantAdmin, SettingsPatch
from clinic.assistant.app.gate import TenantAiGate
from clinic.assistant.domain import settings as assistant_settings
from clinic.assistant.domain.errors import LanguageNotCertified
from clinic.assistant.infra.ai_state import SqlAiStateStore
from clinic.db.models import ClinicSettings, StaffUser
from clinic.platform.app.entitlements import Entitlements
from clinic.platform.domain.entitlements import EntitlementSnapshot
from clinic.shared.db.unit_of_work import UnitOfWork
from clinic.shared.errors import FeatureNotInPlan
from clinic.shared.origin import Origin
from clinic.shared.tenancy import TENANT_1_ID, current_tenant
from tests.unit.test_entitlements import FakeStore, grant, snapshot

from ..factories import make_clinic_settings
from ..test_ai_switch import KeptAudit, admin_principal

ORIGIN = Origin(ip="203.0.113.9", user_agent="language-enablement-test")
WITH_MARATHI = ("en", "hi", "mr")
PLATFORM = "platform_unused"  # the platform schema is read only by the AI switch


@pytest.fixture
async def clinic(session_factory: async_sessionmaker[AsyncSession]) -> None:
    async with session_factory() as session, session.begin():
        await make_clinic_settings(session)


def admin(
    sessions: async_sessionmaker[AsyncSession], plan: EntitlementSnapshot
) -> tuple[AssistantAdmin, KeptAudit]:
    audit = KeptAudit()
    entitlements = Entitlements(FakeStore({TENANT_1_ID: plan}))
    gate = TenantAiGate(SqlAiStateStore(sessions, PLATFORM))  # turning a language on never reads it
    service = AssistantAdmin(
        sessions, audit, entitlements, gate, PLATFORM, step_up_max_age=timedelta(minutes=5)
    )
    return service, audit


async def stored_languages(sessions: async_sessionmaker[AsyncSession]) -> tuple[tuple[str, ...], int]:
    async with UnitOfWork(sessions, current_tenant()) as uow:
        row = await uow.session.scalar(select(ClinicSettings))
        assert row is not None
        return assistant_settings.section_of(row.settings_doc).languages, row.version


@pytest.mark.parametrize(
    ("plan", "refusal", "status"),
    [
        (snapshot(), FeatureNotInPlan, 403),  # AC3: the plan does not include regional languages
        (snapshot(languages=grant()), LanguageNotCertified, 409),  # AC2: Marathi's evaluation has not passed
    ],
)
async def test_a_regional_language_is_refused_without_the_plan_or_its_certification(
    session_factory: async_sessionmaker[AsyncSession],
    clinic: None,
    plan: EntitlementSnapshot,
    refusal: type[Exception],
    status: int,
) -> None:
    service, audit = admin(session_factory, plan)
    before = await stored_languages(session_factory)

    with pytest.raises(refusal) as refused:
        await service.update_settings(
            admin_principal(fresh=True), SettingsPatch(languages=WITH_MARATHI), ORIGIN, before[1]
        )

    assert getattr(refused.value, "status", None) == status
    assert await stored_languages(session_factory) == before
    assert audit.entries == []


async def test_a_certified_language_on_the_plan_is_turned_on(
    session_factory: async_sessionmaker[AsyncSession], clinic: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(assistant_settings, "CERTIFIED_LANGUAGES", {"mr": str(uuid.uuid7())})
    service, audit = admin(session_factory, snapshot(languages=grant()))
    _, version = await stored_languages(session_factory)
    principal = admin_principal(fresh=True)
    async with UnitOfWork(session_factory, current_tenant()) as uow:  # the row names who changed it
        uow.session.add(
            StaffUser(
                id=principal.user_id,
                username="asha",
                display_name="Asha Rao",
                password_hash="x",
                role="admin",
            )
        )

    view = await service.update_settings(principal, SettingsPatch(languages=WITH_MARATHI), ORIGIN, version)

    assert view.settings.languages == WITH_MARATHI
    assert await stored_languages(session_factory) == (WITH_MARATHI, version + 1)
    [entry] = audit.entries
    assert entry.action == "settings.assistant.updated"
