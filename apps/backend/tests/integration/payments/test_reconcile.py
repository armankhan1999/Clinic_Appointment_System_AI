"""E19-S08-T03: the daily run reads the day's report with the hospital's own token from 06:00 local, writes
one item per gap, retries a report that is down hourly six times and then leaves the day Not reconciled; a
gap closes with an owner and a note, audited as `recon.resolve` (E19-S08-AC1 to AC4)."""

import os
import uuid
from collections.abc import Sequence
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import select

from clinic.compliance.infra.audit_log import SqlAuditWriter
from clinic.db.models import Appointment, AuditLog
from clinic.identity.app.access import Access, RoleGrant
from clinic.payments.app.ports import GatewayCall, GatewayCapabilities, SettlementLine
from clinic.payments.app.reconciliation import Reconciliation
from clinic.payments.infra.models import Payment, PaymentIntent, ReconciliationItem, ReconciliationRun
from clinic.shared.api.pagination import Cursors
from clinic.shared.db.unit_of_work import UnitOfWork
from clinic.shared.errors import NotFound, PreconditionFailed
from clinic.shared.tenancy import current_tenant

from .test_payment_safety import AUDIT_KEY, FEE, Desk, Factory, Gateway, _entitlements, open_desk

FINANCE = frozenset({"reconciliation.manage"})
DAY = date(2026, 12, 23)
# 06:30 on 24 Dec in Asia/Kolkata, the zone the test clinic uses.
MORNING = datetime(2026, 12, 24, 1, 0, tzinfo=UTC)


class ReportGateway(Gateway):
    """A gateway with a settlement report: the lines of `report`, or down."""

    def __init__(self) -> None:
        super().__init__()
        self.report: list[SettlementLine] = []
        self.asked: list[tuple[str, date]] = []

    def capabilities(self) -> GatewayCapabilities:
        return GatewayCapabilities(payment_links=True, single_use_qr=True, settlement_report=True)

    async def settlements(self, call: GatewayCall, business_date: date) -> Sequence[SettlementLine]:
        self._reach("settlements")
        self.asked.append((call.access_token.get_secret_value(), business_date))
        return self.report


async def _recon(sessions: Factory) -> tuple[Desk, ReportGateway, Reconciliation]:
    desk = await open_desk(sessions)
    gateway = ReportGateway()
    desk.runner.gateway = gateway
    recon = Reconciliation(
        sessions,
        desk.runner,
        _entitlements(),
        SqlAuditWriter(AUDIT_KEY),
        Cursors(os.urandom(32), "reconciliation-runs"),
        Cursors(os.urandom(32), "reconciliation-items"),
        clock=lambda: MORNING,
    )
    return desk, gateway, recon


async def _paid_yesterday(sessions: Factory, desk: Desk, ref: str) -> uuid.UUID:
    async with sessions() as session:
        visit = await session.get(Appointment, desk.appointment_id)
        assert visit is not None
        intent = PaymentIntent(
            id=uuid.uuid7(),
            gateway_account_id=desk.account_id,
            purpose="counter",
            appointment_id=visit.id,
            patient_id=visit.patient_id,
            amount_paise=FEE,
            channel="payment_link",
            expires_at=MORNING + timedelta(days=1),
            idempotency_key=f"recon:{ref}",
            request_hash=b"x" * 32,
            status="paid",
        )
        session.add(intent)
        await session.flush()
        payment = Payment(
            payment_intent_id=intent.id,
            gateway_account_id=desk.account_id,
            provider_payment_id=ref,
            method="upi",
            amount_paise=FEE,
            status="captured",
            captured_at=datetime(2026, 12, 23, 6, 0, tzinfo=UTC),
            verified_via="webhook",
        )
        session.add(payment)
        await session.commit()
        return payment.id


async def _job(recon: Reconciliation, sessions: Factory, now: datetime) -> int:
    async with UnitOfWork(sessions, current_tenant()) as uow:
        return await recon.run_due(uow, now)


async def test_the_run_starts_at_06_00_and_lists_each_gap_once(session_factory: Factory) -> None:
    desk, gateway, recon = await _recon(session_factory)
    await _paid_yesterday(session_factory, desk, "pay_matched")
    await _paid_yesterday(session_factory, desk, "pay_short")
    await _paid_yesterday(session_factory, desk, "pay_unseen")
    gateway.report = [
        SettlementLine("payment", "pay_matched", FEE),
        SettlementLine("payment", "pay_short", FEE - 100),
        SettlementLine("payment", "pay_stranger", 5_000),
    ]

    assert await _job(recon, session_factory, MORNING - timedelta(hours=1)) == 0  # 05:30 local
    assert gateway.asked == []
    assert await _job(recon, session_factory, MORNING) == 1
    assert await _job(recon, session_factory, MORNING + timedelta(hours=1)) == 0  # done once

    assert [day for _, day in gateway.asked] == [DAY]
    async with session_factory() as session:
        run = (await session.scalars(select(ReconciliationRun))).one()
        items = list(await session.scalars(select(ReconciliationItem)))
    assert (run.status, run.business_date, run.attempts) == ("completed", DAY, 1)
    assert {(i.category, i.provider_payment_id, i.expected_paise, i.actual_paise) for i in items} == {
        ("amount_mismatch", "pay_short", FEE, FEE - 100),
        ("unknown_payment", "pay_stranger", None, 5_000),
        ("booked_not_paid", "pay_unseen", FEE, None),
    }


async def test_a_report_that_stays_down_is_retried_six_times_then_not_reconciled(
    session_factory: Factory,
) -> None:
    _, gateway, recon = await _recon(session_factory)
    gateway.down = True

    ended = [await _job(recon, session_factory, MORNING + timedelta(hours=hour)) for hour in range(8)]
    retried_too_soon = await _job(recon, session_factory, MORNING + timedelta(hours=7, minutes=10))

    assert ended == [0, 0, 0, 0, 0, 0, 1, 0]
    assert retried_too_soon == 0
    async with session_factory() as session:
        run = (await session.scalars(select(ReconciliationRun))).one()
    assert (run.status, run.attempts) == ("not_reconciled", 7)


async def test_a_gap_closes_with_an_owner_and_a_note_on_the_version_read(session_factory: Factory) -> None:
    desk, gateway, recon = await _recon(session_factory)
    gateway.report = [SettlementLine("payment", "pay_stranger", 5_000)]
    await _job(recon, session_factory, MORNING)
    finance = desk.staff(FINANCE)
    [run] = (await recon.runs(finance, None, 10)).items
    [item] = (await recon.items(finance, run.id, "open", None, None, 10)).items

    with pytest.raises(PreconditionFailed):
        await recon.resolve(finance, item.id, item.version + 1, finance.user_id, "Bank credit found")
    closed = await recon.resolve(finance, item.id, item.version, finance.user_id, "Bank credit found")

    assert (closed.status, closed.resolution_note, closed.owner_staff_user_id) == (
        "resolved",
        "Bank credit found",
        finance.user_id,
    )
    async with session_factory() as session:
        audit = await session.scalar(select(AuditLog.args_json).where(AuditLog.action == "recon.resolve"))
    assert audit is not None
    assert "note" not in audit
    assert audit["note_chars"] == len("Bank credit found")
    assert audit["owner_staff_user_id"] == str(finance.user_id)
    csv = await recon.export_csv(finance, run.id)
    assert "unknown_payment,pay_stranger,,50.00,resolved,no" in csv


async def test_a_branch_finance_role_does_not_see_the_hospital_account_s_runs(
    session_factory: Factory,
) -> None:
    desk, _, recon = await _recon(session_factory)
    await _job(recon, session_factory, MORNING)
    hospital = desk.staff(FINANCE)
    [run] = (await recon.runs(hospital, None, 10)).items
    branch = replace(hospital, access=Access([RoleGrant("finance", FINANCE, uuid.uuid7())]))

    assert (await recon.runs(branch, None, 10)).items == []
    with pytest.raises(NotFound):
        await recon.items(branch, run.id, "all", None, None, 10)


async def test_a_report_with_a_formula_is_exported_as_text(session_factory: Factory) -> None:
    desk, gateway, recon = await _recon(session_factory)
    gateway.report = [SettlementLine("payment", "=HYPERLINK(1)", 5_000)]
    await _job(recon, session_factory, MORNING)
    finance = desk.staff(FINANCE)
    [run] = (await recon.runs(finance, None, 10)).items

    csv = await recon.export_csv(finance, run.id)

    assert "'=HYPERLINK(1)" in csv
    assert ",=HYPERLINK" not in csv
