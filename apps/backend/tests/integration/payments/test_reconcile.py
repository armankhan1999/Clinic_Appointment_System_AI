"""E19-S08-T03: the daily run reads the day's report with the hospital's own token from 06:00 local, writes
one item per gap, retries a report that is down hourly six times and then leaves the day Not reconciled; a
gap closes with an owner and a note, audited as `recon.resolve` (E19-S08-AC1 to AC4). A day left Not
reconciled is mailed to the staff who manage the account's reconciliation, and to nobody else; a refused token
refresh, to who may connect the account again (E19-S01-AC4). A failed mail never undoes a token rotation the
provider already made."""

import os
import uuid
from collections.abc import Sequence
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta

import pytest
from pydantic import SecretStr
from sqlalchemy import select

from clinic.compliance.infra.audit_log import SqlAuditWriter
from clinic.db.models import Appointment, AuditLog, StaffUser
from clinic.identity.app.access import Access, RoleGrant
from clinic.identity.infra.models import Membership, Role, RolePermission
from clinic.payments.app.common import ACCESS_TOKEN, REFRESH_TOKEN, WEBHOOK_SECRET
from clinic.payments.app.finance_notice import FinanceNotice
from clinic.payments.app.gateway_accounts import GatewayAccounts, OauthStates
from clinic.payments.app.ports import (
    GatewayCall,
    GatewayCallFailed,
    GatewayCapabilities,
    GatewayTokens,
    SettlementLine,
)
from clinic.payments.app.reconciliation import Reconciliation
from clinic.payments.infra.models import (
    Payment,
    PaymentGatewayAccount,
    PaymentIntent,
    ReconciliationItem,
    ReconciliationRun,
)
from clinic.shared.api.pagination import Cursors
from clinic.shared.db.unit_of_work import UnitOfWork
from clinic.shared.errors import NotFound, PreconditionFailed
from clinic.shared.mail import Mail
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


class RefusingGateway(Gateway):
    """The gateway refuses the refresh token: the merchant removed our app, or the token was revoked."""

    async def refresh(self, refresh_token: SecretStr) -> GatewayTokens:
        self._reach("refresh")
        raise GatewayCallFailed("invalid_grant", rejected=True)


class HalfRefusingGateway(Gateway):
    """Rotates the tokens of every account but the one whose refresh token the merchant revoked."""

    async def refresh(self, refresh_token: SecretStr) -> GatewayTokens:
        if refresh_token.get_secret_value() == "revoked-refresh":
            self._reach("refresh")
            raise GatewayCallFailed("invalid_grant", rejected=True)
        return await super().refresh(refresh_token)


class BrokenMail:
    async def send(self, mail: Mail) -> None:
        raise RuntimeError("the mail server failed mid-send")


class Mailbox:
    def __init__(self) -> None:
        self.mails: list[Mail] = []

    async def send(self, mail: Mail) -> None:
        self.mails.append(mail)


async def _recon(
    sessions: Factory, notice: FinanceNotice | None = None
) -> tuple[Desk, ReportGateway, Reconciliation]:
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
        notice=notice,
        clock=lambda: MORNING,
    )
    return desk, gateway, recon


async def _paid_yesterday(sessions: Factory, desk: Desk, ref: str, *, hours_later: int = 0) -> uuid.UUID:
    """A paid intent and its capture. A visit holds one live intent (revision 0041), so `hours_later` > 0
    books another visit of the same patient that many hours after the desk's."""
    async with sessions() as session:
        visit = await session.get(Appointment, desk.appointment_id)
        assert visit is not None
        if hours_later:
            later = timedelta(hours=hours_later)
            visit = Appointment(
                id=uuid.uuid7(),
                patient_id=visit.patient_id,
                doctor_id=visit.doctor_id,
                branch_id=visit.branch_id,
                department_id=visit.department_id,
                start_time=visit.start_time + later,
                end_time=visit.end_time + later,
                status=visit.status,
                source="staff",
                fee_paise=visit.fee_paise,
            )
            session.add(visit)
            await session.flush()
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
    await _paid_yesterday(session_factory, desk, "pay_short", hours_later=1)
    await _paid_yesterday(session_factory, desk, "pay_unseen", hours_later=2)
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
    mailbox = Mailbox()
    desk, gateway, recon = await _recon(session_factory, FinanceNotice(mailbox))
    await _finance_managers(session_factory, desk)
    gateway.down = True

    ended = [await _job(recon, session_factory, MORNING + timedelta(hours=hour)) for hour in range(8)]
    retried_too_soon = await _job(recon, session_factory, MORNING + timedelta(hours=7, minutes=10))

    assert ended == [0, 0, 0, 0, 0, 0, 1, 0]
    assert retried_too_soon == 0
    async with session_factory() as session:
        run = (await session.scalars(select(ReconciliationRun))).one()
    assert (run.status, run.attempts) == ("not_reconciled", 7)
    # The hospital's account: its whole-hospital manager, not the branch's nor the department's.
    assert [(mail.to, mail.subject) for mail in mailbox.mails] == [
        ("fin-hospital@hospital.example", "Payments not reconciled: 23 Dec 2026")
    ]


async def test_a_refused_token_refresh_marks_the_account_and_mails_who_can_connect_it(
    session_factory: Factory,
) -> None:
    desk = await open_desk(session_factory)
    await _finance_managers(session_factory, desk, "payments.gateways.manage")
    desk.runner.gateway = RefusingGateway()
    mailbox = Mailbox()
    accounts = GatewayAccounts(
        session_factory,
        desk.runner,
        _entitlements(),
        SqlAuditWriter(AUDIT_KEY),
        OauthStates(os.urandom(32)),
        platform_schema="unused",
        redirect_uri=None,
        step_up_max_age=timedelta(minutes=5),
        notice=FinanceNotice(mailbox),
    )

    async with UnitOfWork(session_factory, current_tenant()) as job:
        assert await accounts.refresh_due(job, datetime.now(UTC)) == 0

    async with session_factory() as session:
        assert await session.scalar(select(PaymentGatewayAccount.status)) == "error"
    assert [(mail.to, mail.subject) for mail in mailbox.mails] == [
        ("fin-hospital@hospital.example", "Payment gateway needs to be connected again")
    ]


async def test_a_mail_that_fails_after_a_rotation_keeps_the_new_tokens(session_factory: Factory) -> None:
    desk = await open_desk(session_factory)
    await _finance_managers(session_factory, desk, "payments.gateways.manage")
    desk.runner.gateway = HalfRefusingGateway()
    other = uuid.uuid7()
    keys = await desk.runner.crypto.keys(current_tenant())
    access = keys.seal(ACCESS_TOKEN, other, "other-access")
    async with session_factory() as session:
        session.add(
            PaymentGatewayAccount(
                id=other,
                provider="razorpay",
                merchant_account_id="acc_other_test",
                access_token_ct=access.ciphertext,
                refresh_token_ct=keys.seal(REFRESH_TOKEN, other, "revoked-refresh").ciphertext,
                webhook_secret_ct=keys.seal(WEBHOOK_SECRET, other, "other-secret").ciphertext,
                enc_key_version=access.key_version,
                access_expires_at=datetime.now(UTC) + timedelta(days=10),
                status="active",
            )
        )
        await session.commit()
        before = await session.scalar(
            select(PaymentGatewayAccount.refresh_token_ct).where(PaymentGatewayAccount.id == desk.account_id)
        )
    accounts = GatewayAccounts(
        session_factory,
        desk.runner,
        _entitlements(),
        SqlAuditWriter(AUDIT_KEY),
        OauthStates(os.urandom(32)),
        platform_schema="unused",
        redirect_uri=None,
        step_up_max_age=timedelta(minutes=5),
        notice=FinanceNotice(BrokenMail()),
    )

    with pytest.raises(RuntimeError):
        async with UnitOfWork(session_factory, current_tenant()) as job:
            await accounts.refresh_due(job, datetime.now(UTC))

    async with session_factory() as session:
        active = await session.execute(
            select(PaymentGatewayAccount.id, PaymentGatewayAccount.refresh_token_ct).where(
                PaymentGatewayAccount.status == "active"
            )
        )
        rows = {row.id: row.refresh_token_ct for row in active}
        refused = await session.scalar(
            select(PaymentGatewayAccount.status).where(PaymentGatewayAccount.id == other)
        )
    assert set(rows) == {desk.account_id}  # the rotated account is still active
    assert rows[desk.account_id] != before  # and holds the provider's new refresh token
    assert refused == "error"


async def _finance_managers(sessions: Factory, desk: Desk, permission: str = "reconciliation.manage") -> None:
    async with sessions() as session:
        visit = await session.get(Appointment, desk.appointment_id)
        assert visit is not None
        role = Role(id=uuid.uuid7(), code="finance_manager", name="Finance manager")
        session.add(role)
        await session.flush()
        session.add(RolePermission(role_id=role.id, permission_code=permission))
        for name, branch, department in (
            ("hospital", None, None),
            ("branch", visit.branch_id, None),
            ("department", None, visit.department_id),
        ):
            person = StaffUser(
                id=uuid.uuid7(),
                username=f"fin-{name}",
                display_name=f"Finance {name}",
                email=f"fin-{name}@hospital.example",
                password_hash="x",
                role="admin",
            )
            session.add(person)
            await session.flush()
            session.add(
                Membership(
                    staff_user_id=person.id, role_id=role.id, branch_id=branch, department_id=department
                )
            )
        await session.commit()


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
