"""An emergency phrase the hospital saves becomes a case of its `emergency` evaluation suite, and the worker's
settings cache is dropped so the next message uses the change (E10-S12-T02; E10-S12-AC2)."""

import os
import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from clinic.assistant.app.phrase_cases import CASE_INPUT, SettingsChanged
from clinic.assistant.guards.emergency import normalise, phrase_code
from clinic.assistant.infra.models import EvalCase
from clinic.db.models import ClinicSettings
from clinic.shared.crypto import Crypto, LocalKeyWrapper
from clinic.shared.db.unit_of_work import UnitOfWork
from clinic.shared.messaging.envelope import Envelope
from clinic.shared.tenancy import current_tenant

from ...unit.test_crypto import FakeKeyStore
from ..factories import EMERGENCY_PHRASES, make_clinic_settings

pytestmark = pytest.mark.usefixtures("clean_db")


class KeptCache:
    def __init__(self) -> None:
        self.dropped: list[uuid.UUID] = []

    def invalidate(self, tenant_id: uuid.UUID) -> None:
        self.dropped.append(tenant_id)


def changed(section: str) -> Envelope:
    tenant = current_tenant().tenant_id
    return Envelope(
        event_id=uuid.uuid7(),
        type="tenant.settings_changed",
        version=1,
        tenant_id=tenant,
        occurred_at=datetime.now(UTC),
        aggregate_type="settings",
        aggregate_id=tenant,
        traceparent=None,
        payload={"scope": "tenant", "target_id": str(tenant), "section": section},
    )


async def run(factory: async_sessionmaker[AsyncSession], handler: SettingsChanged, section: str) -> None:
    async with UnitOfWork(factory, current_tenant()) as uow:
        await handler(changed(section), uow)


async def cases(factory: async_sessionmaker[AsyncSession], crypto: Crypto) -> dict[str, tuple[str, str]]:
    """source_ref -> (status, the phrase the case holds)."""
    async with UnitOfWork(factory, current_tenant()) as uow:
        keys = await crypto.keys(uow.context)
        rows = await uow.session.scalars(select(EvalCase).where(EvalCase.suite == "emergency"))
        return {
            str(row.source_ref): (row.label_status, keys.open_text(CASE_INPUT, row.id, row.input_redacted_ct))
            for row in rows
        }


async def test_ac2_each_phrase_is_one_case_kept_in_step_with_the_settings(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as session, session.begin():
        await make_clinic_settings(session)
    crypto = Crypto(FakeKeyStore(), LocalKeyWrapper(os.urandom(32)))
    cache = KeptCache()
    handler = SettingsChanged(crypto, (cache,))

    await run(session_factory, handler, "branding")
    assert await cases(session_factory, crypto) == {}
    assert cache.dropped == [current_tenant().tenant_id]

    await run(session_factory, handler, "emergency")
    await run(session_factory, handler, "emergency")  # a redelivery changes nothing
    every = {normalise(p) for p in EMERGENCY_PHRASES}
    assert await cases(session_factory, crypto) == {phrase_code(p): ("approved", p) for p in every}

    added = "saans nahi aa rahi"
    kept = [p for p in EMERGENCY_PHRASES if normalise(p) != normalise(EMERGENCY_PHRASES[0])]
    async with UnitOfWork(session_factory, current_tenant()) as uow:
        await uow.session.execute(update(ClinicSettings).values(emergency_phrases=[*kept, added]))
    await run(session_factory, handler, "emergency")

    found = await cases(session_factory, crypto)
    assert found[phrase_code(added)] == ("approved", added)
    assert found[phrase_code(EMERGENCY_PHRASES[0])][0] == "retired"
    assert sorted(code for code, (status, _) in found.items() if status == "approved") == sorted(
        phrase_code(p) for p in {*map(normalise, kept), added}
    )
