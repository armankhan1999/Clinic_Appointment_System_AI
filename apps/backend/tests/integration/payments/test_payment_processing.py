"""Verified gateway events applied to the tenant's payments (E19-S03-AC3 to AC5, E19-S02-AC3): only the exact
capture of an open intent confirms a booking, once; another amount is a gap for finance; a second payment for
one visit goes back in full by rule. Every name and number is made up."""

import json
import uuid
from datetime import UTC, datetime

from sqlalchemy import func, select

from clinic.compliance.infra.audit_log import SqlAuditWriter
from clinic.db.models import Appointment, AuditLog
from clinic.payments.app.processing import PaymentProcessor
from clinic.payments.contracts import HoldDecision, PaymentHolds
from clinic.payments.infra.models import Payment, PaymentIntent, ReconciliationItem, Refund
from clinic.scheduling.infra.models import SlotHold
from clinic.shared.db.unit_of_work import UnitOfWork
from clinic.shared.tenancy import current_tenant
from clinic.shared.webhooks.inbox import InboundEvent, InboxItem, store_once

from .test_payment_safety import AUDIT_KEY, COLLECTOR, FEE, Desk, Factory, open_desk


async def captured(
    desk: Desk, intent_id: uuid.UUID, amount: int, *, event_id: str, payment_id: str
) -> InboxItem:
    """A verified Razorpay capture, stored in the inbox as the gateway process stores it."""
    now = int(datetime.now(UTC).timestamp())
    body = json.dumps(
        {
            "event": "payment_link.paid",
            "created_at": now,
            "payload": {
                "payment": {
                    "entity": {
                        "id": payment_id,
                        "amount": amount,
                        "currency": "INR",
                        "method": "upi",
                        "created_at": now,
                    }
                },
                "payment_link": {"entity": {"id": f"plink_{payment_id}", "reference_id": str(intent_id)}},
            },
        }
    ).encode()
    keys = await desk.runner.crypto.keys(current_tenant())
    async with UnitOfWork(desk.sessions, current_tenant()) as uow:
        row_id = await store_once(uow, keys, InboundEvent("razorpay", event_id, "payment_link.paid", body))
    assert row_id is not None
    return InboxItem(row_id, "razorpay", event_id, "payment_link.paid", datetime.now(UTC), body)


async def apply(sessions: Factory, item: InboxItem) -> str:
    async with UnitOfWork(sessions, current_tenant()) as uow:
        return await PaymentProcessor(SqlAuditWriter(AUDIT_KEY))(uow, item)


async def held(desk: Desk) -> uuid.UUID:
    async with UnitOfWork(desk.sessions, current_tenant()) as uow:
        appointment = await uow.session.get(Appointment, desk.appointment_id)
        assert appointment is not None
        hold = await PaymentHolds(desk.runner, SqlAuditWriter(AUDIT_KEY)).hold(
            uow, appointment, HoldDecision("hold", 15, desk.account_id)
        )
    assert hold is not None
    return hold.intent_id


async def test_the_exact_capture_confirms_the_booking_once(session_factory: Factory) -> None:
    desk = await open_desk(session_factory, status="pending_payment")
    intent_id = await held(desk)
    event = await captured(desk, intent_id, FEE, event_id="evt_paid_1", payment_id="pay_1")

    assert await apply(session_factory, event) == "processed"
    assert await apply(session_factory, event) == "ignored"  # a replay from the dead-letter queue

    async with session_factory() as session:
        appointment = await session.get(Appointment, desk.appointment_id)
        hold = await session.scalar(select(SlotHold.status))
        intent = await session.get(PaymentIntent, intent_id)
        payments = await session.scalar(select(func.count()).select_from(Payment))
    assert appointment is not None
    assert intent is not None
    assert (appointment.status, appointment.hold_expires_at, hold) == ("booked", None, "converted")
    assert (intent.status, payments) == ("paid", 1)


async def test_another_amount_is_a_gap_for_finance_and_confirms_nothing(session_factory: Factory) -> None:
    desk = await open_desk(session_factory, status="pending_payment")
    intent_id = await held(desk)

    assert await apply(
        session_factory, await captured(desk, intent_id, FEE - 1, event_id="evt_2", payment_id="pay_2")
    ) == ("processed")

    async with session_factory() as session:
        status = await session.scalar(select(Appointment.status))
        intent_status = await session.scalar(select(PaymentIntent.status))
        gaps = list(
            await session.execute(select(ReconciliationItem.category, ReconciliationItem.actual_paise))
        )
        refunds = await session.scalar(select(func.count()).select_from(Refund))
    assert (status, intent_status, refunds) == ("pending_payment", "created", 0)
    assert [tuple(each) for each in gaps] == [("amount_mismatch", FEE - 1)]


async def test_a_capture_on_a_closed_intent_while_another_is_live_is_refunded_in_full(
    session_factory: Factory,
) -> None:
    desk = await open_desk(session_factory)
    intents, cashier = desk.intents(), desk.staff(COLLECTOR)
    first = await intents.create(cashier, desk.appointment_id, "first")
    await intents.cancel(cashier, first.intent.id)  # confirmed by the gateway
    second = await intents.create(cashier, desk.appointment_id, "second")

    # The first link was paid at the gateway just before its cancellation took effect.
    assert await apply(
        session_factory, await captured(desk, first.intent.id, FEE, event_id="evt_3", payment_id="pay_3")
    ) == ("processed")

    async with session_factory() as session:
        statuses = dict((await session.execute(select(PaymentIntent.id, PaymentIntent.status))).all())
        refund = (
            await session.execute(
                select(Refund.amount_paise, Refund.rule, Refund.needs_approval, Refund.status)
            )
        ).one()
        gap = await session.scalar(select(ReconciliationItem.category))
        audited = set(await session.scalars(select(AuditLog.action).where(AuditLog.action.like("%refund%"))))
        audited |= set(
            await session.scalars(select(AuditLog.action).where(AuditLog.action == "payment.state_change"))
        )
    assert audited == {"refund.request", "payment.state_change"}
    assert statuses == {first.intent.id: "cancelled", second.intent.id: "link_sent"}
    assert tuple(refund) == (FEE, "auto_late_payment", False, "requested")
    assert gap == "paid_not_booked"
