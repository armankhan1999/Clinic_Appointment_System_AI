"""P4-S01-AC5 (P4-S01-T05) on Postgres with forced row-level security: a clinic notice is written with its
event in the transaction of the change, and the worker sends it once, with the Phase 1 retries and the flag
for staff (E4-S4). The Phase 1 tests in test_notifications.py run unchanged against the same service.
"""

from collections.abc import Awaitable, Callable, Sequence
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from clinic.db.models import Appointment, Notification, OutboxEvent
from clinic.entrypoints.notices import ClinicNotices
from clinic.services.clinic_settings import ClinicSettingsService
from clinic.services.notifications import NotificationService, queue_due, queue_notice
from clinic.shared.db import DbRouter, UnitOfWork, tenant_session
from clinic.shared.local_object_store import LocalObjectStore
from clinic.shared.messaging.local_queue import LocalQueue
from clinic.shared.messaging.producer import QueueProducer
from clinic.shared.messaging.relay import OutboxRelay
from clinic.shared.messaging.subscriptions import QueueHandlers
from clinic.shared.tenancy import TENANT_1_ID

from ..unit.messaging_doubles import FakeClock
from .factories import make_appointment, make_clinic_settings, make_doctor, make_patient
from .test_outbox_relay import context, never
from .test_reminders import FakeSender
from .test_scheduler_leader import router

__all__ = ["router"]  # fixture

Factory = async_sessionmaker[AsyncSession]
IST = ZoneInfo("Asia/Kolkata")
NOW = datetime(2030, 1, 7, 8, 0, tzinfo=IST)

type Deliver = Callable[[], Awaitable[list[str]]]


async def booked(session_factory: Factory) -> Appointment:
    async with session_factory() as session:
        await make_clinic_settings(session)
        doctor = await make_doctor(session, name="Dr. Meera Iyer")
        patient = await make_patient(session, telegram_user_id=4242)
        appointment = await make_appointment(
            session, doctor=doctor, patient=patient, start=datetime(2030, 1, 9, 10, 30, tzinfo=IST)
        )
        await session.commit()
    return appointment


async def cancel(session_factory: Factory, appointment: Appointment, *, fails: bool = False) -> None:
    """What the staff API does when it cancels (services/staff_ops.py)."""
    async with tenant_session(session_factory) as session:
        row = await session.get_one(Appointment, appointment.id)
        row.status = "cancelled"
        row.cancelled_at = NOW
        row.cancelled_by_kind = "staff"
        queue_notice(
            session,
            appointment_id=appointment.id,
            patient_id=appointment.patient_id,
            kind="clinic_cancelled",
            reason="The doctor is on leave that day.",
            now=NOW,
        )
        if fails:
            raise ConnectionError("the database went away before the commit")


async def queue_due_at(router: DbRouter, at: datetime) -> int:
    async with UnitOfWork(router, context(TENANT_1_ID)) as uow:
        return await queue_due(uow, at)


@pytest.fixture
def times() -> list[datetime]:
    return [NOW]


@pytest.fixture
def sender() -> FakeSender:
    return FakeSender()


@pytest.fixture
def deliver(
    router: DbRouter, session_factory: Factory, sender: FakeSender, times: list[datetime], tmp_path: Path
) -> Deliver:
    """Relays what is committed and handles what is then on `notifications`, like the worker."""
    notices = ClinicNotices()
    service = NotificationService(
        session_factory, ClinicSettingsService(session_factory), sender, clock=lambda: times[-1]
    )
    notices.connect(service)
    port, objects = LocalQueue(clock=FakeClock()), LocalObjectStore(tmp_path)
    handlers = [notices.subscription]

    async def work() -> list[str]:
        relay = OutboxRelay(
            producer=QueueProducer(port=port, objects=objects), subscriptions=handlers, router=router
        )
        await relay.publish_due(stopping=never)
        reader = QueueHandlers("notifications", handlers, port=port, sessions=router, objects=objects)
        return sorted(await reader.poll_once())

    return work


async def notices_and_events(session_factory: Factory) -> tuple[Sequence[Notification], list[object]]:
    async with session_factory() as session:
        notices = (await session.scalars(select(Notification))).all()
        events = (await session.scalars(select(OutboxEvent))).all()
    return notices, [(e.event_type, e.aggregate_id, e.payload) for e in events]


async def test_ac5_a_notice_and_its_event_commit_with_the_change_and_the_worker_sends_it_once(
    session_factory: Factory, router: DbRouter, deliver: Deliver, sender: FakeSender
) -> None:
    appointment = await booked(session_factory)
    with pytest.raises(ConnectionError):
        await cancel(session_factory, appointment, fails=True)
    assert await notices_and_events(session_factory) == ([], [])

    await cancel(session_factory, appointment)
    [notice], events = await notices_and_events(session_factory)
    assert events == [("notification.queued", notice.id, {"notification_id": str(notice.id)})]
    assert await queue_due_at(router, NOW) == 1  # the job's copy too, before the worker got to it

    assert await deliver() == ["handled", "handled"]
    [(chat_id, reply)] = sender.sent
    assert chat_id == 4242
    assert "The doctor is on leave that day." in reply.text
    [notice], _ = await notices_and_events(session_factory)
    assert (notice.status, notice.attempts) == ("sent", 1)
    assert await queue_due_at(router, NOW + timedelta(hours=1)) == 0


async def test_ac5_a_failed_notice_is_tried_again_by_the_job_then_flagged_for_staff(
    session_factory: Factory,
    router: DbRouter,
    deliver: Deliver,
    sender: FakeSender,
    times: list[datetime],
) -> None:
    sender.failures = 10
    appointment = await booked(session_factory)
    await cancel(session_factory, appointment)
    assert await deliver() == ["handled"]  # recorded as failed; the message is done with
    for _ in range(2):
        [notice], _ = await notices_and_events(session_factory)
        assert await queue_due_at(router, notice.next_attempt_at - timedelta(seconds=1)) == 0
        times.append(notice.next_attempt_at + timedelta(seconds=1))
        assert await queue_due_at(router, times[-1]) == 1
        assert await deliver() == ["handled"]
    [notice], _ = await notices_and_events(session_factory)
    assert (sender.calls, notice.status, notice.attempts) == (3, "failed", 3)
    async with session_factory() as session:
        flagged = await session.get_one(Appointment, appointment.id)
    assert flagged.staff_attention_reason == "notification_failed"
    assert await queue_due_at(router, times[-1] + timedelta(days=1)) == 0
