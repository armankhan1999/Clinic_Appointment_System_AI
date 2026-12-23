"""Pausing and resuming a doctor's queue against Postgres with row-level security on (E13-S03-AC3, AC5)."""

import uuid
from datetime import timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from clinic.db.models import Appointment
from clinic.scheduling.app.queue import OpdQueue
from clinic.scheduling.app.queue_desk import DoctorDesk, QueuePaused
from clinic.scheduling.infra.models import DoctorDelay
from clinic.services.clinic_settings import ClinicSettingsService
from clinic.shared.errors import Conflict, FeatureNotInPlan, NotFound

from .chain import build_chain, queue_plan
from .test_doctor_desk import CLIENT, NOW, KeptAudit, staff, tap

Factory = async_sessionmaker[AsyncSession]
pytestmark = pytest.mark.usefixtures("seeded_platform")


async def test_a_break_stops_call_next_until_resumed_and_is_audited(session_factory: Factory) -> None:
    chain = await build_chain(session_factory, patients=1)
    async with session_factory() as session:
        start = NOW + timedelta(minutes=10)
        visit = Appointment(
            patient_id=chain.patients[0], doctor_id=chain.rao, branch_id=chain.whitefield,
            department_id=chain.ortho, start_time=start, end_time=start + timedelta(minutes=15),
            source="staff",
        )  # fmt: skip
        session.add(visit)
        await session.commit()
    audit, settings = KeptAudit(), ClinicSettingsService(session_factory)
    queue = OpdQueue(session_factory, settings, audit, entitlements=queue_plan(), clock=lambda: NOW)
    desk = DoctorDesk(session_factory, settings, audit, entitlements=queue_plan(), clock=lambda: NOW)
    nurse = staff(uuid.uuid7())
    await queue.arrive(nurse, visit.id, identifiers_confirmed=True, client=CLIENT)

    first = tap()
    paused = await desk.pause(nurse, chain.rao, chain.whitefield, 20, CLIENT, key=first)
    assert paused.paused_until == NOW + timedelta(minutes=20)
    again = await desk.pause(nurse, chain.rao, chain.whitefield, 20, CLIENT, key=first)
    assert again.pause_id == paused.pause_id, "a retried tap answers the first pause"
    with pytest.raises(Conflict):
        await desk.pause(nurse, chain.rao, chain.whitefield, 15, CLIENT, key=tap())
    with pytest.raises(QueuePaused):
        await desk.call_next(nurse, chain.rao, chain.whitefield, CLIENT, key=tap())

    outside = staff(uuid.uuid7(), chain.koramangala)
    with pytest.raises(NotFound):
        await desk.pause(outside, chain.rao, chain.whitefield, 20, CLIENT, key=tap())
    with pytest.raises(NotFound):
        await desk.pause(nurse, chain.kumar, chain.whitefield, 20, CLIENT, key=tap())
    off = DoctorDesk(session_factory, settings, audit, entitlements=queue_plan(on=False), clock=lambda: NOW)
    with pytest.raises(FeatureNotInPlan):
        await off.pause(nurse, chain.rao, chain.whitefield, 20, CLIENT, key=tap())

    resumed = await desk.resume(nurse, chain.rao, chain.whitefield, CLIENT)
    assert resumed.paused_until is None
    assert (await desk.resume(nurse, chain.rao, chain.whitefield, CLIENT)).paused_until is None, "a repeat"
    called = await desk.call_next(nurse, chain.rao, chain.whitefield, CLIENT, key=tap())
    assert called.status == "called"

    async with session_factory() as session:
        [row] = (await session.scalars(select(DoctorDelay))).all()
        assert (row.reason_code, row.delay_minutes, row.cleared_at) == ("break", 20, NOW)
    actions = [entry.action for entry in audit.entries]
    assert (actions.count("queue.pause"), actions.count("queue.resume")) == (1, 1)
