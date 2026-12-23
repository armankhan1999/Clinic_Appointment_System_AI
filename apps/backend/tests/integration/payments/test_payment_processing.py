"""Verified gateway events applied to the tenant's payments (E19-S03-AC3 to AC5, E19-S02-AC3): only the exact
capture of an open intent confirms a booking, once; another amount is a gap for finance; a second payment for
one visit goes back in full by rule. Every name and number is made up."""

import json
import uuid
from datetime import UTC, datetime

from sqlalchemy import func, select, update

from clinic.compliance.infra.audit_log import SqlAuditWriter
from clinic.db.models import Appointment, AuditLog
from clinic.identity.domain.permissions import Permission
from clinic.payments.app.processing import PaymentProcessor
from clinic.payments.contracts import HoldDecision, PaymentHolds
from clinic.payments.infra.models import (
    Payment,
    PaymentGatewayAccount,
    PaymentIntent,
    ReconciliationItem,
    Refund,
)
from clinic.scheduling.infra.models import SlotHold
from clinic.services.availability import AvailabilityService
from clinic.services.booking import BookingService
from clinic.services.clinic_settings import ClinicSettingsService
from clinic.services.staff_ops import StaffOpsService
from clinic.shared.db.unit_of_work import UnitOfWork
from clinic.shared.tenancy import current_tenant
from clinic.shared.webhooks.inbox import InboundEvent, InboxItem, store_once

from .test_payment_safety import AUDIT_KEY, COLLECTOR, FEE, Desk, Factory, open_desk

MERCHANT = "acc_north_test"  # the desk's account


async def delivered(desk: Desk, doc: dict[str, object], *, event_id: str) -> InboxItem:
    """A verified Razorpay body for the desk's account, stored as the gateway process stores it."""
    body = json.dumps({"entity": "event", "account_id": MERCHANT, **doc}).encode()
    event_type = str(doc["event"])
    keys = await desk.runner.crypto.keys(current_tenant())
    async with UnitOfWork(desk.sessions, current_tenant()) as uow:
        row_id = await store_once(uow, keys, InboundEvent("razorpay", event_id, event_type, body))
    assert row_id is not None
    return InboxItem(row_id, "razorpay", event_id, event_type, datetime.now(UTC), body)


async def captured(
    desk: Desk, intent_id: uuid.UUID, amount: int, *, event_id: str, payment_id: str
) -> InboxItem:
    now = int(datetime.now(UTC).timestamp())
    payment = {"id": payment_id, "amount": amount, "currency": "INR", "method": "upi", "created_at": now}
    link = {"id": f"plink_{payment_id}", "reference_id": str(intent_id)}
    doc = {
        "event": "payment_link.paid",
        "created_at": now,
        "payload": {"payment": {"entity": payment}, "payment_link": {"entity": link}},
    }
    return await delivered(desk, doc, event_id=event_id)


async def refunded(
    desk: Desk, refund_id: uuid.UUID, amount: int, *, payment_id: str, event_id: str
) -> InboxItem:
    now = int(datetime.now(UTC).timestamp())
    refund = {"id": f"rfnd_{event_id}", "payment_id": payment_id, "amount": amount, "receipt": str(refund_id)}
    doc = {"event": "refund.processed", "created_at": now, "payload": {"refund": {"entity": refund}}}
    return await delivered(desk, doc, event_id=event_id)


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


async def test_the_same_signed_body_under_another_event_id_is_applied_once(session_factory: Factory) -> None:
    desk = await open_desk(session_factory, status="pending_payment")
    intent_id = await held(desk)
    first = await captured(desk, intent_id, FEE, event_id="evt_a", payment_id="pay_a")
    keys = await desk.runner.crypto.keys(current_tenant())
    async with UnitOfWork(session_factory, current_tenant()) as uow:  # the unsigned id header changed
        again = await store_once(
            uow, keys, InboundEvent("razorpay", "evt_b", "payment_link.paid", first.body)
        )
    assert again is not None

    assert await apply(session_factory, first) == "processed"
    replay = InboxItem(again, "razorpay", "evt_b", "payment_link.paid", datetime.now(UTC), first.body)
    assert await apply(session_factory, replay) == "ignored"


async def test_a_body_for_another_merchant_account_changes_nothing(session_factory: Factory) -> None:
    desk = await open_desk(session_factory, status="pending_payment")
    intent_id = await held(desk)
    item = await captured(desk, intent_id, FEE, event_id="evt_other", payment_id="pay_other")
    body = item.body.replace(MERCHANT.encode(), b"acc_someone_else")

    other = InboxItem(item.id, "razorpay", "evt_other", "payment_link.paid", datetime.now(UTC), body)
    assert await apply(session_factory, other) == "ignored"
    async with session_factory() as session:
        assert await session.scalar(select(func.count()).select_from(Payment)) == 0


async def test_a_paid_visit_that_was_cancelled_meanwhile_is_refunded_in_full(
    session_factory: Factory,
) -> None:
    desk = await open_desk(session_factory, status="pending_payment")
    intent_id = await held(desk)
    async with session_factory() as session:  # gone before the capture, whatever took it
        await session.execute(
            update(Appointment)
            .where(Appointment.id == desk.appointment_id)
            .values(status="cancelled", cancelled_at=func.now(), cancelled_by_kind="patient")
        )
        await session.commit()

    item = await captured(desk, intent_id, FEE, event_id="evt_gone", payment_id="pay_gone")
    assert await apply(session_factory, item) == "processed"

    async with session_factory() as session:
        refund = (await session.execute(select(Refund.amount_paise, Refund.rule))).one()
        gap = await session.scalar(select(ReconciliationItem.category))
    assert (tuple(refund), gap) == ((FEE, "auto_late_payment"), "paid_not_booked")


async def test_a_staff_cancel_ends_the_open_request_and_marks_its_link_for_cancelling(
    session_factory: Factory,
) -> None:
    desk = await open_desk(session_factory)
    intents, cashier = desk.intents(), desk.staff(COLLECTOR | {Permission.APPOINTMENTS_CANCEL})
    opened = await intents.create(cashier, desk.appointment_id, "before-cancel")
    settings = ClinicSettingsService(session_factory)
    booking = BookingService(session_factory, settings)
    ops = StaffOpsService(session_factory, settings, booking, AvailabilityService(session_factory, settings))

    await ops.cancel(cashier, desk.appointment_id, "Doctor on leave")

    async with session_factory() as session:
        row = await session.get_one(PaymentIntent, opened.intent.id)
    assert row.status == "cancelled"
    assert row.link_cancel_pending_since is not None  # the retry job cancels the link at the gateway
    async with UnitOfWork(session_factory, current_tenant()) as job:
        assert await intents.retry_link_cancels(job, datetime.now(UTC)) == 1
    assert desk.gateway.calls.count("cancel_link") == 1


async def test_a_refund_event_settles_only_the_refund_we_asked_for(session_factory: Factory) -> None:
    desk = await open_desk(session_factory)
    intents, cashier = desk.intents(), desk.staff(COLLECTOR)
    first = await intents.create(cashier, desk.appointment_id, "first")
    await intents.cancel(cashier, first.intent.id)
    await intents.create(cashier, desk.appointment_id, "second")
    await apply(
        session_factory, await captured(desk, first.intent.id, FEE, event_id="evt_p", payment_id="pay_p")
    )
    async with session_factory() as session:
        refund_id = await session.scalar(select(Refund.id))
    assert refund_id is not None

    wrong = await refunded(desk, refund_id, FEE - 100, payment_id="pay_p", event_id="evt_r1")
    other = await refunded(desk, refund_id, FEE, payment_id="pay_elsewhere", event_id="evt_r2")
    assert await apply(session_factory, wrong) == "processed"
    assert await apply(session_factory, other) == "processed"
    async with session_factory() as session:
        status = await session.scalar(select(Refund.status))
        gaps = sorted(
            tuple(each)
            for each in await session.execute(
                select(ReconciliationItem.category, ReconciliationItem.actual_paise).where(
                    ReconciliationItem.category == "refund_mismatch"
                )
            )
        )
    assert status == "requested"  # unsettled: finance compares the gateway's figures
    assert gaps == [("refund_mismatch", FEE - 100), ("refund_mismatch", FEE)]

    exact = await refunded(desk, refund_id, FEE, payment_id="pay_p", event_id="evt_r3")
    assert await apply(session_factory, exact) == "processed"
    async with session_factory() as session:
        assert await session.scalar(select(Refund.status)) == "processed"


async def test_a_revocation_revokes_only_its_own_account_and_never_an_older_one(
    session_factory: Factory,
) -> None:
    desk = await open_desk(session_factory)
    other_id = uuid.uuid7()
    async with session_factory() as session:
        account = await session.get_one(PaymentGatewayAccount, desk.account_id)
        session.add(
            PaymentGatewayAccount(
                id=other_id,
                tenant_id=account.tenant_id,
                provider="razorpay",
                merchant_account_id="acc_south_test",
                access_token_ct=account.access_token_ct,
                refresh_token_ct=account.refresh_token_ct,
                webhook_secret_ct=account.webhook_secret_ct,
                enc_key_version=account.enc_key_version,
                status="active",
            )
        )
        account.connected_at = datetime.now(UTC)
        await session.commit()
    revoked = {"event": "account.app.authorization_revoked", "payload": {}}
    stale = await delivered(desk, {**revoked, "created_at": 1_000_000_000}, event_id="evt_old")
    fresh = await delivered(
        desk, {**revoked, "created_at": int(datetime.now(UTC).timestamp()) + 5}, event_id="evt_new"
    )

    assert await apply(session_factory, stale) == "ignored"  # from before the latest connection
    assert await apply(session_factory, fresh) == "processed"
    async with session_factory() as session:
        statuses = dict(
            (await session.execute(select(PaymentGatewayAccount.id, PaymentGatewayAccount.status))).all()
        )
    assert statuses == {desk.account_id: "revoked", other_id: "active"}
