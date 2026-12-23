"""The counter QR and HIS payments (E19-S05): a single-use QR for the visit's fee, no open intent after a
gateway failure, cash or card from the HIS recorded as `external`, and another branch's records hidden."""

import uuid
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from clinic.compliance.infra.audit_log import SqlAuditWriter
from clinic.db.models import Appointment, AuditLog
from clinic.identity.app.access import Access, RoleGrant
from clinic.org.infra.models import Branch
from clinic.payments.app.intents import Intents
from clinic.payments.app.ports import GatewayCall, GatewayQr, IntentRef
from clinic.payments.domain.errors import UpstreamTimeout
from clinic.payments.infra.models import Payment, PaymentIntent
from clinic.shared.api.pagination import Cursors
from clinic.shared.errors import Conflict, NotFound

from .test_payment_safety import AUDIT_KEY, COLLECTOR, FEE, Desk, Factory, Gateway, _entitlements, open_desk

CASHIER = frozenset({"payments.counter", "payments.read"})


class CounterGateway(Gateway):
    async def create_upi_qr(self, call: GatewayCall, intent: IntentRef, *, close_by: datetime) -> GatewayQr:
        self._reach("create_upi_qr")
        return await super().create_upi_qr(call, intent, close_by=close_by)

    async def close_qr(self, call: GatewayCall, qr_ref: str) -> None:
        self._reach("close_qr")
        self.cancelled.add(qr_ref)


async def counter_desk(sessions: Factory) -> tuple[Desk, Intents]:
    desk = await open_desk(sessions)
    gateway = CounterGateway()
    desk.runner.gateway = gateway
    desk.gateway = gateway
    intents = Intents(
        sessions,
        desk.runner,
        _entitlements(),
        SqlAuditWriter(AUDIT_KEY),
        None,
        Cursors(bytes(32), "payment_intents"),
    )
    return desk, intents


async def _actions(sessions: Factory, entity_id: uuid.UUID) -> list[str]:
    async with sessions() as session:
        rows = await session.scalars(
            select(AuditLog.action)
            .where(AuditLog.entity_id == str(entity_id))
            .order_by(AuditLog.ts, AuditLog.id)
        )
        return list(rows)


async def test_a_counter_qr_is_for_the_fee_and_closes_when_the_his_payment_is_recorded(
    session_factory: Factory,
) -> None:
    desk, intents = await counter_desk(session_factory)
    cashier = desk.staff(CASHIER)
    before = datetime.now(UTC)

    shown = await intents.show_qr(cashier, desk.appointment_id, "show-qr-1")

    intent = shown.intent
    assert (intent.channel, intent.purpose, intent.status, intent.amount_paise) == (
        "counter_qr",
        "counter",
        "link_sent",
        FEE,
    )
    assert shown.upi_payload is not None
    assert "am=800.00" in shown.upi_payload
    assert before + timedelta(minutes=14) < shown.closes_at <= datetime.now(UTC) + timedelta(minutes=15)
    again = await intents.show_qr(cashier, desk.appointment_id, "show-qr-1")  # a double tap
    assert (again.intent.id, again.replayed, again.upi_payload) == (intent.id, True, None)
    assert desk.gateway.calls.count("create_upi_qr") == 1

    paid = await intents.record_external(cashier, intent.id, "HIS/2026/0042", "other", "his-pay-1")
    retried = await intents.record_external(cashier, intent.id, "HIS/2026/0042", "other", "his-pay-1")

    assert (paid.status, retried.status, retried.version) == ("paid", "paid", paid.version)
    assert desk.gateway.calls.count("close_qr") == 1  # the QR can no longer be paid
    async with session_factory() as session:
        [payment] = (
            await session.scalars(select(Payment).where(Payment.payment_intent_id == intent.id))
        ).all()
        row = await session.get(PaymentIntent, intent.id)
    assert (payment.verified_via, payment.his_receipt_ref, payment.amount_paise) == (
        "external",
        "HIS/2026/0042",
        FEE,
    )
    assert row is not None
    assert row.link_cancel_pending_since is None
    assert {"payment.qr_create", "payment.qr_close"} <= set(await _actions(session_factory, intent.id))
    assert await _actions(session_factory, payment.id) == ["payment.external_recorded"]


async def test_a_qr_the_gateway_did_not_answer_leaves_no_open_intent_and_retry_works(
    session_factory: Factory,
) -> None:
    desk, intents = await counter_desk(session_factory)
    cashier = desk.staff(CASHIER)
    desk.gateway.failing = {"create_upi_qr"}

    with pytest.raises(UpstreamTimeout):
        await intents.show_qr(cashier, desk.appointment_id, "show-qr-timeout")

    async with session_factory() as session:
        statuses = list(
            await session.scalars(
                select(PaymentIntent.status).where(PaymentIntent.appointment_id == desk.appointment_id)
            )
        )
    assert statuses == ["failed"]
    desk.gateway.failing = set()
    retried = await intents.show_qr(cashier, desk.appointment_id, "show-qr-retry")
    assert retried.intent.status == "link_sent"
    assert retried.upi_payload is not None


async def test_another_branch_sees_no_counter_record_and_a_link_is_never_marked_paid_from_the_his(
    session_factory: Factory,
) -> None:
    desk, intents = await counter_desk(session_factory)
    async with session_factory() as session:
        visit = await session.get(Appointment, desk.appointment_id)
        assert visit is not None
        elsewhere = await session.scalar(select(Branch.id).where(Branch.id != visit.branch_id).limit(1))
    assert elsewhere is not None
    shown = await intents.show_qr(desk.staff(CASHIER), desk.appointment_id, "show-qr-2")
    other_branch = replace(desk.staff(CASHIER), access=Access([RoleGrant("cashier", CASHIER, elsewhere)]))

    with pytest.raises(NotFound):
        await intents.show_qr(other_branch, desk.appointment_id, "show-qr-3")
    with pytest.raises(NotFound):
        await intents.record_external(other_branch, shown.intent.id, "HIS-1", "card", "his-pay-2")

    await intents.cancel(desk.staff(COLLECTOR | CASHIER), shown.intent.id)
    link = await intents.create(desk.staff(COLLECTOR), desk.appointment_id, "link-after-qr")
    with pytest.raises(Conflict) as refused:
        await intents.record_external(desk.staff(CASHIER), link.intent.id, "HIS-2", "card", "his-pay-3")
    assert refused.value.extensions["reason"] == "not_counter"
