"""`payments.poll_pending` finds a capture no webhook brought (E19-S03-AC7), against the database as
clinic_app: the same capture rules confirm the held booking once, a webhook for the same payment changes
nothing, and an hour without webhooks while an intent waits is the on-call line. Every name and number is
made up."""

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select, update
from structlog.testing import capture_logs

from clinic.compliance.infra.audit_log import SqlAuditWriter
from clinic.db.models import Appointment
from clinic.payments.app.polling import IntentPoller
from clinic.payments.app.ports import GatewayCall, GatewayStatus
from clinic.payments.app.processing import PaymentProcessor
from clinic.payments.infra.models import Payment, PaymentIntent
from clinic.shared.db.unit_of_work import UnitOfWork
from clinic.shared.tenancy import current_tenant

from .test_payment_processing import apply, captured, held
from .test_payment_safety import AUDIT_KEY, FEE, Factory, Gateway, open_desk


class PaidGateway(Gateway):
    """Reports a capture of `amount` for every reference it is asked about."""

    def __init__(self, amount: int) -> None:
        super().__init__()
        self.amount = amount

    async def fetch_by_reference(self, call: GatewayCall, reference: str) -> GatewayStatus | None:
        self._reach("fetch_by_reference")
        return GatewayStatus(
            reference,
            paid=True,
            provider_payment_id="pay_polled",
            amount_paise=self.amount,
            currency="INR",
            method="upi",
            captured_at=datetime.now(UTC),
        )


async def _age(sessions: Factory, intent_id: uuid.UUID, by: timedelta) -> None:
    async with sessions() as session:
        await session.execute(
            update(PaymentIntent)
            .where(PaymentIntent.id == intent_id)
            .values(created_at=PaymentIntent.created_at - by)
        )
        await session.commit()


async def test_a_capture_found_by_the_poll_confirms_the_booking_once(session_factory: Factory) -> None:
    desk = await open_desk(session_factory, status="pending_payment")
    intent_id = await held(desk)
    await _age(session_factory, intent_id, timedelta(minutes=3))
    desk.runner.gateway = PaidGateway(FEE)
    poller = IntentPoller(session_factory, desk.runner, PaymentProcessor(SqlAuditWriter(AUDIT_KEY)))

    async with UnitOfWork(session_factory, current_tenant()) as job:
        assert await poller.poll(job, datetime.now(UTC)) == 1
    async with UnitOfWork(session_factory, current_tenant()) as job:
        assert await poller.poll(job, datetime.now(UTC)) == 0  # no longer open
    late = await captured(desk, intent_id, FEE, event_id="evt_late", payment_id="pay_polled")
    assert await apply(session_factory, late) == "ignored"  # the webhook of the same payment

    async with session_factory() as session:
        appointment = await session.get(Appointment, desk.appointment_id)
        intent = await session.get(PaymentIntent, intent_id)
        payments = list(await session.execute(select(Payment.provider_payment_id, Payment.verified_via)))
    assert appointment is not None
    assert intent is not None
    assert (appointment.status, intent.status) == ("booked", "paid")
    assert [tuple(each) for each in payments] == [("pay_polled", "reconciliation")]


async def test_an_hour_without_webhooks_while_an_intent_waits_is_logged_for_on_call(
    session_factory: Factory,
) -> None:
    desk = await open_desk(session_factory, status="pending_payment")
    await held(desk)
    poller = IntentPoller(session_factory, desk.runner, PaymentProcessor(SqlAuditWriter(AUDIT_KEY)))
    async with session_factory() as session:
        now = (await session.execute(select(func.now()))).scalar_one()

    with capture_logs() as early:
        async with UnitOfWork(session_factory, current_tenant()) as job:
            await poller.poll(job, now + timedelta(minutes=30))
    with capture_logs() as late:
        async with UnitOfWork(session_factory, current_tenant()) as job:
            await poller.poll(job, now + timedelta(minutes=61))

    assert "payments_webhooks_silent" not in [each["event"] for each in early]
    assert "payments_webhooks_silent" in [each["event"] for each in late]
