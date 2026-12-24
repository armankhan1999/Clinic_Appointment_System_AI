"""E19-S10-T01 (E19-S10-AC1 to AC4): five gateway failures in 60 s open the account's breaker, and while it is
open a pay-to-confirm booking follows the hospital's fallback without calling the gateway. Pay at counter
books `booked_pay_at_counter` with the cashier flag and audit `payments.fallback_used`; Pause books nothing
and answers PAYMENT_UNAVAILABLE with a call-back offer. No payment state is guessed, and another tenant's
breaker for the same account id stays closed."""

import uuid

import pytest
from sqlalchemy import func, select, update

from clinic.db.models import Appointment, AuditLog, ClinicSettings
from clinic.payments.app.ports import GatewayCallFailed
from clinic.payments.domain.errors import PaymentUnavailable
from clinic.payments.infra.models import PaymentIntent
from clinic.scheduling.infra.models import SlotHold
from clinic.shared.tenancy import TENANT_1_ID

from .test_pay_to_confirm import _pay_first
from .test_payment_safety import Factory

OTHER_TENANT = uuid.UUID("00000000-0000-7000-8000-00000000000b")


async def test_an_open_breaker_books_pay_at_counter_with_the_cashier_flag(session_factory: Factory) -> None:
    pay = await _pay_first(session_factory)
    await pay.desk.break_down()

    booked = await pay.booking.book(pay.request)

    assert (booked.status, booked.payment) == ("booked_pay_at_counter", None)
    assert pay.desk.gateway.calls == []  # the open breaker makes no call
    async with session_factory() as session:
        visit = await session.get(Appointment, booked.appointment_id)
        audit = await session.scalar(
            select(AuditLog.args_json).where(AuditLog.action == "payments.fallback_used")
        )
        intents = await session.scalar(
            select(func.count(PaymentIntent.id)).where(PaymentIntent.appointment_id == booked.appointment_id)
        )
        holds = await session.scalar(
            select(func.count(SlotHold.id)).where(SlotHold.appointment_id == booked.appointment_id)
        )
    assert visit is not None
    assert visit.staff_attention_reason == "pay_at_counter"
    assert audit is not None
    assert (intents, holds) == (0, 0)  # nothing to pay online, and no paid state assumed
    assert pay.desk.runner.is_open(TENANT_1_ID, pay.desk.account_id)
    assert not pay.desk.runner.is_open(OTHER_TENANT, pay.desk.account_id)


async def test_with_pause_an_open_breaker_books_nothing_and_offers_a_call_back(
    session_factory: Factory,
) -> None:
    pay = await _pay_first(session_factory)
    async with session_factory() as session:
        doc = await session.scalar(select(ClinicSettings.settings_doc)) or {}
        await session.execute(
            update(ClinicSettings).values(settings_doc={**doc, "payments": {"fallback_mode": "pause"}})
        )
        await session.commit()
    await pay.desk.break_down()

    with pytest.raises(PaymentUnavailable) as refused:
        await pay.booking.book(pay.request)

    assert refused.value.extensions == {"callback_offered": True}
    assert pay.desk.gateway.calls == []
    async with session_factory() as session:
        booked = await session.scalar(
            select(func.count(Appointment.id)).where(
                Appointment.doctor_id == pay.request.doctor_id, Appointment.start_time == pay.request.start
            )
        )
    assert booked == 0


async def test_four_failures_keep_the_breaker_closed(session_factory: Factory) -> None:
    pay = await _pay_first(session_factory)
    pay.desk.clock.now += 61

    async def times_out() -> None:
        raise GatewayCallFailed("timeout", unknown=True)

    for _ in range(4):
        with pytest.raises(GatewayCallFailed):
            await pay.desk.runner.run(TENANT_1_ID, pay.desk.account_id, "probe", times_out)

    assert not pay.desk.runner.is_open(TENANT_1_ID, pay.desk.account_id)
    booked = await pay.booking.book(pay.request)
    assert booked.status == "pending_payment"
