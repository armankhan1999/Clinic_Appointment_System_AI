"""Money safety of the payment services (security review of 23 Dec 2026), against the database as clinic_app:
one open or paid intent per appointment (E19-S02-AC2), unpaid holds released whatever the gateway does
(E19-S02-AC4), and a disconnected account never used again (E19-S01-AC5).

The gateway is the local adapter, counting its calls; "down" is a gateway that times out every call. Every
name and number is made up.
"""

import asyncio
import os
import uuid
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta

import pytest
from pydantic import SecretStr
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from clinic.compliance.infra.audit_log import SqlAuditWriter
from clinic.config import Settings
from clinic.db.models import Appointment, AuditLog, StaffUser
from clinic.identity.app.access import Access, RoleGrant, SessionFacts, StaffPrincipal
from clinic.identity.infra.staff_sessions import SqlStaffSessions
from clinic.payments.app.common import ACCESS_TOKEN, REFRESH_TOKEN, WEBHOOK_SECRET, GatewayRunner
from clinic.payments.app.gateway_accounts import GatewayAccounts, OauthStates
from clinic.payments.app.intents import IntentCreated, Intents
from clinic.payments.app.ports import (
    GatewayCall,
    GatewayCallFailed,
    GatewayLink,
    GatewayStatus,
    GatewayTokens,
    IntentRef,
)
from clinic.payments.contracts import HoldDecision, PaymentHolds, request_hash
from clinic.payments.domain.errors import GatewayNotConnected
from clinic.payments.infra.local_gateway import LocalGateway
from clinic.payments.infra.models import PaymentGatewayAccount, PaymentIntent
from clinic.platform.app.entitlements import Entitlements
from clinic.platform.domain.entitlements import EntitlementSnapshot, Feature
from clinic.scheduling.infra.models import SlotHold
from clinic.services.admin import AdminService
from clinic.services.clinic_settings import ClinicSettingsService
from clinic.services.staff_auth import StaffAuthService
from clinic.shared.api.pagination import Cursors
from clinic.shared.crypto import Crypto, LocalKeyWrapper
from clinic.shared.db.unit_of_work import UnitOfWork
from clinic.shared.errors import Conflict
from clinic.shared.tenancy import TENANT_1_ID, current_tenant
from tests.unit.test_crypto import FakeKeyStore
from tests.unit.test_entitlements import AS_OF, FakeStore, grant

from ..org.test_rosters import admin
from ..scheduling.chain import MONDAY, NOW, at, build_chain

Factory = async_sessionmaker[AsyncSession]
FEE = 80_000
AUDIT_KEY = b"payments-test-audit-key-00000000"
PAYMENTS = Feature(name="Hospital payment gateway", kind="switch", in_every_plan=False, lowest_limit=0)
COLLECTOR = frozenset({"payments.collect", "payments.read"})
FINANCE = frozenset({"payments.gateways.manage"})


class Gateway(LocalGateway):
    """The local adapter, counting the calls that reach it; `down` times out every call, as a gateway that
    stopped answering does."""

    def __init__(self) -> None:
        super().__init__()
        self.down = False
        self.failing: set[str] = set()  # operations that time out while the rest answer
        self.calls: list[str] = []
        self.links: dict[str, str] = {}  # our reference -> the link made for it
        self.cancelled: set[str] = set()
        self.hold: asyncio.Event | None = None  # keeps a link creation in flight
        self.creating = asyncio.Event()

    def _reach(self, name: str) -> None:
        self.calls.append(name)
        if self.down or name in self.failing:
            raise GatewayCallFailed("timeout", unknown=True)

    async def create_link(
        self, call: GatewayCall, intent: IntentRef, *, expire_by: datetime, upi_only: bool
    ) -> GatewayLink:
        self._reach("create_link")
        self.creating.set()
        if self.hold is not None:
            await self.hold.wait()
        link = await super().create_link(call, intent, expire_by=expire_by, upi_only=upi_only)
        self.links[str(intent.intent_id)] = link.link_ref
        return link

    async def cancel_link(self, call: GatewayCall, link_ref: str) -> None:
        self._reach("cancel_link")
        self.cancelled.add(link_ref)

    async def fetch_by_reference(self, call: GatewayCall, reference: str) -> GatewayStatus | None:
        self._reach("fetch_by_reference")
        link = self.links.get(reference)
        return None if link is None else GatewayStatus(reference, paid=False, link_ref=link)

    async def revoke(self, call: GatewayCall) -> None:
        self._reach("revoke")

    async def refresh(self, refresh_token: SecretStr) -> GatewayTokens:
        self._reach("refresh")
        return await super().refresh(refresh_token)


class Clock:
    """The breakers' monotonic clock, moved by the test."""

    def __init__(self) -> None:
        self.now = 1_000.0

    def __call__(self) -> float:
        return self.now


@dataclass
class Desk:
    sessions: Factory
    gateway: Gateway
    clock: Clock
    runner: GatewayRunner
    account_id: uuid.UUID
    appointment_id: uuid.UUID
    staff: Callable[[frozenset[str]], StaffPrincipal]

    def intents(self) -> Intents:
        return Intents(
            self.sessions,
            self.runner,
            _entitlements(),
            SqlAuditWriter(AUDIT_KEY),
            None,
            Cursors(os.urandom(32), "payment_intents"),
        )

    def accounts(self, platform_schema: str) -> GatewayAccounts:
        return GatewayAccounts(
            self.sessions,
            self.runner,
            _entitlements(),
            SqlAuditWriter(AUDIT_KEY),
            OauthStates(os.urandom(32)),
            platform_schema=platform_schema,
            redirect_uri=None,
            step_up_max_age=timedelta(minutes=5),
        )

    async def break_down(self) -> None:
        """Five timeouts in a minute, and nothing else in it, open the account's breaker (common.BREAKER)."""
        self.gateway.down = True
        self.clock.now += 61  # earlier successful calls leave the breaker's window

        async def times_out() -> None:
            raise GatewayCallFailed("timeout", unknown=True)

        for _ in range(5):
            with pytest.raises(GatewayCallFailed):
                await self.runner.run(TENANT_1_ID, self.account_id, "probe", times_out)
        assert self.runner.is_open(TENANT_1_ID, self.account_id)
        self.gateway.calls.clear()


def _entitlements() -> Entitlements:
    plan = EntitlementSnapshot(as_of=AS_OF, features={"F19": PAYMENTS}, grants={"F19": (grant(),)})
    return Entitlements(FakeStore({TENANT_1_ID: plan}))


async def open_desk(sessions: Factory, *, status: str = "booked") -> Desk:
    """The chain's Cardiology visit on Monday at 08:00, with its fee, and the hospital's connected account."""
    chain = await build_chain(sessions)
    gateway = Gateway()
    crypto = Crypto(FakeKeyStore(), LocalKeyWrapper(os.urandom(32)))
    keys = await crypto.keys(current_tenant())
    account_id, appointment_id, user = uuid.uuid7(), uuid.uuid7(), uuid.uuid7()
    access = keys.seal(ACCESS_TOKEN, account_id, "local-access")
    start = at(MONDAY, 8)
    async with sessions() as session:
        session.add(
            StaffUser(
                id=user,
                username=f"desk-{user.hex[-8:]}",
                display_name="Desk",
                password_hash="x",
                role="admin",
            )
        )
        session.add(
            PaymentGatewayAccount(
                id=account_id,
                provider="razorpay",
                merchant_account_id="acc_north_test",
                access_token_ct=access.ciphertext,
                refresh_token_ct=keys.seal(REFRESH_TOKEN, account_id, "local-refresh").ciphertext,
                webhook_secret_ct=keys.seal(WEBHOOK_SECRET, account_id, "local-secret").ciphertext,
                enc_key_version=access.key_version,
                access_expires_at=datetime.now(UTC) + timedelta(days=10),
                status="active",
            )
        )
        session.add(
            Appointment(
                id=appointment_id,
                patient_id=chain.patients[0],
                doctor_id=chain.kumar,
                branch_id=chain.hebbal,
                department_id=chain.cardio,
                start_time=start,
                end_time=start + timedelta(minutes=30),
                status=status,
                source="staff",
                fee_paise=FEE,
                hold_expires_at=datetime.now(UTC) + timedelta(minutes=15)
                if status == "pending_payment"
                else None,
            )
        )
        await session.commit()

    def staff(permissions: frozenset[str]) -> StaffPrincipal:
        now = datetime.now(UTC)
        return StaffPrincipal(
            user, "desk", "Desk", "admin", uuid.uuid7(), TENANT_1_ID,
            Access([RoleGrant("cashier", permissions, None)]),
            SessionFacts("passkey", now + timedelta(hours=8), mfa_at=now),
        )  # fmt: skip

    clock = Clock()
    runner = GatewayRunner(gateway, crypto, clock=clock)
    return Desk(sessions, gateway, clock, runner, account_id, appointment_id, staff)


async def _intents_of(sessions: Factory, appointment_id: uuid.UUID) -> list[PaymentIntent]:
    async with sessions() as session:
        return list(
            await session.scalars(select(PaymentIntent).where(PaymentIntent.appointment_id == appointment_id))
        )


async def test_two_requests_at_once_make_one_intent_and_a_paid_visit_is_never_charged_again(
    session_factory: Factory,
) -> None:
    desk = await open_desk(session_factory)
    intents, cashier = desk.intents(), desk.staff(COLLECTOR)

    results = await asyncio.gather(
        intents.create(cashier, desk.appointment_id, "desk-click-1"),
        intents.create(cashier, desk.appointment_id, "desk-click-2"),
        return_exceptions=True,
    )

    made = [each for each in results if isinstance(each, IntentCreated)]
    refused = [each for each in results if isinstance(each, Conflict)]
    assert (len(made), len(refused)) == (1, 1), results
    assert refused[0].extensions["reason"] == "already_open"
    stored = await _intents_of(session_factory, desk.appointment_id)
    assert [(each.id, each.amount_paise) for each in stored] == [(made[0].intent.id, FEE)]
    assert desk.gateway.calls == ["create_link"]

    async with session_factory() as session:
        await session.execute(update(PaymentIntent).values(status="paid"))
        await session.commit()
    with pytest.raises(Conflict) as again:
        await intents.create(cashier, desk.appointment_id, "desk-click-3")
    assert again.value.extensions["reason"] == "already_paid"

    # Revision 0041 holds the rule against any other writer too.
    async with session_factory() as session:
        session.add(
            PaymentIntent(
                gateway_account_id=desk.account_id,
                purpose="other",
                appointment_id=desk.appointment_id,
                amount_paise=FEE,
                channel="payment_link",
                expires_at=datetime.now(UTC) + timedelta(hours=1),
                idempotency_key="another-writer",
                request_hash=request_hash({"another": "writer"}),
            )
        )
        with pytest.raises(IntegrityError, match="ux_payment_intents_appointment_live"):
            await session.commit()
    assert len(await _intents_of(session_factory, desk.appointment_id)) == 1


async def test_with_the_breaker_open_the_expiry_still_releases_the_held_slot(
    session_factory: Factory,
) -> None:
    desk = await open_desk(session_factory, status="pending_payment")
    intents = desk.intents()
    async with UnitOfWork(session_factory, current_tenant()) as uow:
        appointment = await uow.session.get(Appointment, desk.appointment_id)
        assert appointment is not None
        held = await PaymentHolds(desk.runner, SqlAuditWriter(AUDIT_KEY)).hold(
            uow, appointment, HoldDecision("hold", 15, desk.account_id)
        )
    assert held is not None
    sent = await intents.send_link(current_tenant(), held.intent_id)
    assert sent is not None
    assert sent.link_sent
    await desk.break_down()

    async with UnitOfWork(session_factory, current_tenant()) as job:
        expired = await intents.expire_due(job, datetime.now(UTC) + timedelta(minutes=20))

    assert expired == 1
    assert desk.gateway.calls == []  # the open breaker made no call, and nothing waited on one
    async with session_factory() as session:
        appointment_status = await session.scalar(
            select(Appointment.status).where(Appointment.id == desk.appointment_id)
        )
        hold = (await session.execute(select(SlotHold.status, SlotHold.release_reason))).one()
        intent_status = await session.scalar(select(PaymentIntent.status))
    assert (appointment_status, tuple(hold), intent_status) == (
        "hold_expired",
        ("expired", "expired"),
        "expired",
    )


async def test_with_the_breaker_open_a_disconnect_still_revokes_and_the_tokens_are_never_used_again(
    session_factory: Factory, settings: Settings
) -> None:
    desk = await open_desk(session_factory)
    accounts = desk.accounts(settings.db_test_platform_schema)
    finance = desk.staff(FINANCE)
    await desk.break_down()

    view = await accounts.disconnect(finance, desk.account_id, expected_version=1)

    assert view.status == "revoked"
    async with session_factory() as session:
        row = await session.get(PaymentGatewayAccount, desk.account_id)
        assert row is not None
        assert (row.status, row.access_token_ct, row.refresh_token_ct) == ("revoked", None, None)
        assert row.webhook_secret_ct is not None  # kept until retire_webhook_secrets
    with pytest.raises(GatewayNotConnected):
        await desk.intents().create(desk.staff(COLLECTOR), desk.appointment_id, "after-revoke")
    async with UnitOfWork(session_factory, current_tenant()) as job:
        assert await accounts.refresh_due(job, datetime.now(UTC)) == 0
    assert desk.gateway.calls == []


async def test_a_disconnected_account_s_webhook_secret_is_retired_a_day_after_its_last_link_expires(
    session_factory: Factory, settings: Settings
) -> None:
    desk = await open_desk(session_factory)
    made = await desk.intents().create(desk.staff(COLLECTOR), desk.appointment_id, "before-revoke")
    accounts = desk.accounts(settings.db_test_platform_schema)
    await accounts.disconnect(desk.staff(FINANCE), desk.account_id, expected_version=1)
    expires = made.intent.expires_at

    async with UnitOfWork(session_factory, current_tenant()) as job:
        # Razorpay may still deliver the link's payment for a day after it closes.
        assert await accounts.retire_webhook_secrets(job, expires + timedelta(hours=23)) == 0
    async with UnitOfWork(session_factory, current_tenant()) as job:
        assert await accounts.retire_webhook_secrets(job, expires + timedelta(hours=24, seconds=1)) == 1

    async with session_factory() as session:
        row = await session.get(PaymentGatewayAccount, desk.account_id)
        assert row is not None
        assert (row.status, row.webhook_secret_ct, row.enc_key_version) == ("revoked", None, None)


async def test_a_doctor_leave_ends_the_open_payment_request_of_each_visit_it_cancels(
    session_factory: Factory,
) -> None:
    desk = await open_desk(session_factory)
    made = await desk.intents().create(desk.staff(COLLECTOR), desk.appointment_id, "before-leave")
    async with session_factory() as session:
        visit = await session.get(Appointment, desk.appointment_id)
        assert visit is not None
        doctor, branch = visit.doctor_id, visit.branch_id
    leaves = AdminService(
        session_factory,
        ClinicSettingsService(session_factory),
        StaffAuthService(session_factory, secret=bytes(32)),
        SqlStaffSessions(session_factory, "platform"),  # a leave ends no session
        clock=lambda: NOW,
    )
    manager = replace(admin(branch), user_id=desk.staff(COLLECTOR).user_id)

    await leaves.create_leave(manager, doctor, MONDAY, "Camp", True, branch)

    [intent] = await _intents_of(session_factory, desk.appointment_id)
    assert (intent.id, intent.status) == (made.intent.id, "cancelled")
    assert intent.link_cancel_pending_since is not None  # the retry job cancels the link at the gateway


async def test_a_doctor_leave_cancels_a_pay_to_confirm_hold_and_frees_its_slot(
    session_factory: Factory,
) -> None:
    desk = await open_desk(session_factory, status="pending_payment")
    async with UnitOfWork(session_factory, current_tenant()) as uow:
        appointment = await uow.session.get(Appointment, desk.appointment_id)
        assert appointment is not None
        doctor, branch = appointment.doctor_id, appointment.branch_id
        held = await PaymentHolds(desk.runner, SqlAuditWriter(AUDIT_KEY)).hold(
            uow, appointment, HoldDecision("hold", 15, desk.account_id)
        )
    assert held is not None
    sent = await desk.intents().send_link(current_tenant(), held.intent_id)
    assert sent is not None
    assert sent.link_sent
    leaves = AdminService(
        session_factory,
        ClinicSettingsService(session_factory),
        StaffAuthService(session_factory, secret=bytes(32)),
        SqlStaffSessions(session_factory, "platform"),  # a leave ends no session
        clock=lambda: NOW,
    )
    manager = replace(admin(branch), user_id=desk.staff(COLLECTOR).user_id)

    _, cancelled = await leaves.create_leave(manager, doctor, MONDAY, "Camp", True, branch)

    assert [row.id for row in cancelled] == [desk.appointment_id]
    async with session_factory() as session:
        status = await session.scalar(select(Appointment.status).where(Appointment.id == desk.appointment_id))
        hold = (await session.execute(select(SlotHold.status))).scalar_one()
    [intent] = await _intents_of(session_factory, desk.appointment_id)
    assert (status, hold, intent.status) == ("cancelled", "released", "cancelled")
    assert intent.link_cancel_pending_since is not None  # nobody can pay for the cancelled visit


async def test_a_resend_retried_with_its_key_sends_the_link_once(session_factory: Factory) -> None:
    desk = await open_desk(session_factory)
    intents, cashier = desk.intents(), desk.staff(COLLECTOR)
    made = await intents.create(cashier, desk.appointment_id, "make-link")
    first = await intents.resend(cashier, made.intent.id, "resend-click-1")

    again = await intents.resend(cashier, made.intent.id, "resend-click-1")  # the desk's retry
    assert (again.version, again.status) == (first.version, "link_sent")
    later = await intents.resend(cashier, made.intent.id, "resend-click-2")
    assert later.version == first.version + 1
    async with session_factory() as session:
        sends = await session.scalar(
            select(func.count())
            .select_from(AuditLog)
            .where(AuditLog.action == "payment.link_sent", AuditLog.entity_id == str(made.intent.id))
        )
    assert sends == 3  # the first link, the first resend and the second key's resend


async def test_a_refresh_with_the_breaker_open_waits_for_the_next_run_and_keeps_the_account(
    session_factory: Factory,
) -> None:
    desk = await open_desk(session_factory)
    accounts = desk.accounts("unused")
    await desk.break_down()

    async with UnitOfWork(session_factory, current_tenant()) as job:
        refreshed = await accounts.refresh_due(job, datetime.now(UTC))

    assert refreshed == 0
    assert desk.gateway.calls == []
    async with session_factory() as session:
        status = await session.scalar(select(PaymentGatewayAccount.status))
    assert status == "active"


async def test_a_failed_link_cancel_blocks_a_new_intent_until_the_retry_succeeds(
    session_factory: Factory,
) -> None:
    desk = await open_desk(session_factory)
    intents, cashier = desk.intents(), desk.staff(COLLECTOR)
    first = await intents.create(cashier, desk.appointment_id, "first-request")
    desk.gateway.down = True  # one timeout: the breaker stays closed, the cancel is simply not confirmed

    cancelled = await intents.cancel(cashier, first.intent.id)

    assert (cancelled.status, cancelled.link_cancel_pending) == ("cancelled", True)
    with pytest.raises(Conflict) as blocked:
        await intents.create(cashier, desk.appointment_id, "second-request")
    assert blocked.value.extensions["reason"] == "cancel_pending"
    async with UnitOfWork(session_factory, current_tenant()) as job:
        assert await intents.retry_link_cancels(job, datetime.now(UTC)) == 0  # still down: still pending
    with pytest.raises(Conflict):
        await intents.create(cashier, desk.appointment_id, "third-request")

    desk.gateway.down = False
    async with UnitOfWork(session_factory, current_tenant()) as job:
        assert await intents.retry_link_cancels(job, datetime.now(UTC)) == 1

    second = await intents.create(cashier, desk.appointment_id, "fourth-request")
    assert second.intent.id != first.intent.id
    assert desk.gateway.calls.count("cancel_link") == 3


async def test_a_cancel_racing_the_link_leaves_no_payable_link_and_blocks_a_new_intent(
    session_factory: Factory,
) -> None:
    desk = await open_desk(session_factory)
    intents, cashier = desk.intents(), desk.staff(COLLECTOR)
    desk.gateway.hold = asyncio.Event()
    desk.gateway.failing = {"cancel_link"}
    creating = asyncio.create_task(intents.create(cashier, desk.appointment_id, "racing"))
    await asyncio.wait_for(desk.gateway.creating.wait(), timeout=60)
    [ended] = await _intents_of(session_factory, desk.appointment_id)

    cancelled = await intents.cancel(cashier, ended.id)  # while the gateway is still making the link

    assert (cancelled.status, cancelled.link_sent, cancelled.link_cancel_pending) == (
        "cancelled",
        False,
        True,
    )
    desk.gateway.hold.set()
    await creating
    [row] = await _intents_of(session_factory, desk.appointment_id)
    link = desk.gateway.links[str(row.id)]
    assert (row.status, row.provider_link_id) == ("cancelled", link)
    assert row.link_cancel_pending_since is not None
    assert link not in desk.gateway.cancelled  # still payable at the gateway, so nothing new is asked for
    with pytest.raises(Conflict) as blocked:
        await intents.create(cashier, desk.appointment_id, "while-payable")
    assert blocked.value.extensions["reason"] == "cancel_pending"

    desk.gateway.failing = set()
    async with UnitOfWork(session_factory, current_tenant()) as job:
        assert await intents.retry_link_cancels(job, datetime.now(UTC)) == 1

    assert link in desk.gateway.cancelled
    after = await intents.create(cashier, desk.appointment_id, "after-confirmed")
    assert after.intent.id != row.id
