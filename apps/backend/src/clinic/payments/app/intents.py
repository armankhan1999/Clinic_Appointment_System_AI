"""Payment intents: ask a patient to pay a known amount, send the link, and let unpaid holds lapse
(E19-S02-T02, T04, E19-S04-T02; backend LLD 7.3 payment-intents, 8.5 holds.expire).

The amount is never the client's: an appointment's is the fee the booking took from the fee master
(`appointments.fee_paise`, from `FeeMaster.fee_for`). The Idempotency-Key is stored on the intent with the
request's hash, so the same key returns the same intent and link, and the same key for another request is
IDEMPOTENCY_CONFLICT. The intent is committed before the gateway is called; the link is made after, with up
to 3 attempts on the same reference, and the gateway's answer to a duplicate reference is the first link.
After 3 failed attempts a pay-to-confirm hold is released and the patient is asked to try again.

Only a verified capture marks an intent paid (`processing.PaymentProcessor`); nothing here does, and the
browser's return from the payment page changes nothing (E19-S02-AC3).
"""

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from functools import partial
from typing import Final, Literal
from zoneinfo import ZoneInfo

import structlog
from sqlalchemy import ColumnElement, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from clinic.channels.app.outbound import Notice, Outbound
from clinic.channels.domain.errors import TemplateRenderFailed
from clinic.db.models import Appointment, ClinicSettings, Doctor
from clinic.identity.app.access import Place, Reach, StaffPrincipal
from clinic.identity.domain.permissions import Permission
from clinic.identity.infra.scoping import within
from clinic.payments.app.common import GatewayRunner, active_account, holder_for
from clinic.payments.app.ending import end_intent, mark_cancel_pending
from clinic.payments.app.ports import GatewayCallFailed, IntentRef
from clinic.payments.contracts import MIN_PAISE, intent_created, request_hash
from clinic.payments.domain.errors import PaymentRejected, PaymentUnavailable, UpstreamTimeout
from clinic.payments.domain.rules import rules_of
from clinic.payments.domain.state_machine import OPEN_INTENT
from clinic.payments.infra.models import Payment, PaymentEvent, PaymentGatewayAccount, PaymentIntent, Refund
from clinic.platform.app.entitlements import Entitlements
from clinic.services.availability import utc_now
from clinic.services.booking import constraint_name
from clinic.shared.api.idempotency import claim, complete
from clinic.shared.api.pagination import CursorPage, Cursors
from clinic.shared.db.unit_of_work import SessionSource, UnitOfWork
from clinic.shared.errors import Conflict, FieldProblem, IdempotencyConflict, NotFound, ValidationProblem
from clinic.shared.ports import AuditEntry, AuditWriter
from clinic.shared.tenancy import TenantContext, current_tenant

log = structlog.get_logger(__name__)

FEATURE: Final = "F19"
LINK_ATTEMPTS: Final = 3
OTHER_INTENT_HOURS: Final = 24
EXPIRY_BATCH: Final = 200
RESEND_SCOPE: Final = "payments.link_resend"
EXTERNAL_SCOPE: Final = "payments.external"
COUNTER_PAYABLE: Final = ("booked", "booked_pay_at_counter")
# Revision 0041's key: open and paid intents, one per appointment.
LIVE_INTENT: Final = ("created", "link_sent", "paid", "partially_refunded")
LIVE_INTENT_KEY: Final = "ux_payment_intents_appointment_live"
# A mark without a link id is cleared on "no such link" only once no creation can still be running.
RESOLVE_AFTER: Final = timedelta(minutes=2)

type IntentFilter = Literal["open", "paid", "closed", "all"]


@dataclass(frozen=True, slots=True)
class IntentView:
    id: uuid.UUID
    purpose: str
    status: str
    channel: str
    amount_paise: int
    currency: str
    appointment_id: uuid.UUID | None
    appointment_ref: str | None
    branch_id: uuid.UUID | None
    expires_at: datetime
    link_sent: bool
    link_cancel_pending: bool  # ended here, but the gateway has not confirmed its link is cancelled
    created_at: datetime
    version: int


@dataclass(frozen=True, slots=True)
class PaymentLine:
    id: uuid.UUID
    provider_payment_id: str
    method: str
    amount_paise: int
    status: str
    verified_via: str
    captured_at: datetime | None
    refundable_paise: int


@dataclass(frozen=True, slots=True)
class RefundLine:
    id: uuid.UUID
    payment_id: uuid.UUID
    amount_paise: int
    status: str
    rule: str
    needs_approval: bool
    created_at: datetime


@dataclass(frozen=True, slots=True)
class IntentDetail:
    intent: IntentView
    payments: tuple[PaymentLine, ...]
    refunds: tuple[RefundLine, ...]


@dataclass(frozen=True, slots=True)
class IntentCreated:
    intent: IntentView
    replayed: bool


@dataclass(frozen=True, slots=True)
class CounterQr:
    """The counter's QR. `upi_payload` is the UPI string the screen draws; None on a replay, whose QR was
    already shown (the gateway makes each QR once)."""

    intent: IntentView
    upi_payload: str | None
    closes_at: datetime
    replayed: bool


class Intents:
    def __init__(
        self,
        router: SessionSource,
        runner: GatewayRunner,
        entitlements: Entitlements,
        audit: AuditWriter,
        outbound: Outbound | None,
        cursors: Cursors,
        *,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self._router = router
        self._runner = runner
        self._entitlements = entitlements
        self._audit = audit
        self._outbound = outbound
        self._cursors = cursors
        self._clock = clock

    # --- staff ---------------------------------------------------------------------------------------------

    async def create(
        self, principal: StaffPrincipal, appointment_id: uuid.UUID, idempotency_key: str
    ) -> IntentCreated:
        """POST /payment-intents for an appointment of the caller's branches: its fee, by payment link."""
        await self._entitlements.require(FEATURE)
        reach = principal.access.authorize(Permission.PAYMENTS_COLLECT)
        ctx = current_tenant()
        async with UnitOfWork(self._router, ctx) as uow:
            session = uow.session
            # Locked first: a second request for this appointment waits here and then finds this one's intent.
            appointment = await _appointment_within(session, appointment_id, reach, lock=True)
            principal.access.authorize(
                Permission.PAYMENTS_COLLECT, Place(appointment.branch_id, appointment.department_id)
            )
            purpose = "opd_pay_to_confirm" if appointment.status == "pending_payment" else "other"
            if appointment.status not in ("pending_payment", "booked", "booked_pay_at_counter"):
                raise Conflict("This appointment is not waiting for a payment.", reason="not_payable")
            amount = appointment.fee_paise or 0
            if amount < MIN_PAISE:
                raise ValidationProblem(
                    "There is nothing to pay for this appointment.",
                    [FieldProblem("/appointment_id", "nothing_to_pay", "This visit has no fee to collect.")],
                )
            fingerprint = request_hash(
                {"appointment_id": appointment.id, "amount_paise": amount, "purpose": purpose}
            )
            existing = await _by_key(session, idempotency_key)
            if existing is not None:
                if existing.request_hash != fingerprint:
                    raise IdempotencyConflict(
                        "This Idempotency-Key was already used for a different payment.", reason="key_reused"
                    )
                return IntentCreated(await _view(session, existing), replayed=True)
            await _refuse_live_intent(session, appointment.id)
            account = await active_account(session, appointment.branch_id)
            now = self._clock()
            expires = (
                appointment.hold_expires_at
                if purpose == "opd_pay_to_confirm" and appointment.hold_expires_at
                else now + timedelta(hours=OTHER_INTENT_HOURS)
            )
            intent_id = uuid.uuid7()
            try:
                async with session.begin_nested():
                    inserted = await session.scalar(
                        insert(PaymentIntent)
                        .values(
                            id=intent_id,
                            tenant_id=ctx.tenant_id,
                            gateway_account_id=account.id,
                            purpose=purpose,
                            appointment_id=appointment.id,
                            patient_id=appointment.patient_id,
                            account_holder_id=appointment.booked_by_account_holder_id,
                            amount_paise=amount,
                            channel="payment_link",
                            expires_at=expires,
                            idempotency_key=idempotency_key,
                            request_hash=fingerprint,
                            created_by=principal.user_id,
                            updated_by=principal.user_id,
                        )
                        .on_conflict_do_nothing(index_elements=["tenant_id", "idempotency_key"])
                        .returning(PaymentIntent.id)
                    )
            except IntegrityError as error:
                if constraint_name(error) != LIVE_INTENT_KEY:
                    raise
                await _refuse_live_intent(session, appointment.id)
                raise Conflict(
                    "A payment request for this appointment is already open.", reason="already_open"
                ) from error
            if inserted is None:  # a parallel request with the same key committed first
                raise IdempotencyConflict("This request is still being processed.", reason="in_progress")
            row = await session.get(PaymentIntent, intent_id)
            if row is None:
                raise NotFound()
            self._audit.write(session, intent_created(row, "staff"))
            created = await _view(session, row)
        sent = await self.send_link(ctx, created.id)
        return IntentCreated(sent or created, replayed=False)

    async def resend(
        self, principal: StaffPrincipal, intent_id: uuid.UUID, idempotency_key: str
    ) -> IntentView:
        """POST /payment-intents/{id}/links: make the link if it failed before, and send it again. A retry
        with the same Idempotency-Key sends nothing again and answers the intent as it is now."""
        await self._entitlements.require(FEATURE)
        reach = principal.access.authorize(Permission.PAYMENTS_COLLECT)
        ctx = current_tenant()
        async with UnitOfWork(self._router, ctx) as uow:
            row = await _intent_within(uow.session, intent_id, reach)
            replay = await claim(
                uow.session,
                scope=RESEND_SCOPE,
                key=idempotency_key,
                actor=f"staff:{principal.user_id}",
                body={"intent_id": str(intent_id)},
            )
            if replay is not None:
                return await _view(uow.session, row)
            if row.status not in OPEN_INTENT:
                raise Conflict("This payment request is no longer open.", reason="intent_closed")
            await complete(
                uow.session,
                scope=RESEND_SCOPE,
                key=idempotency_key,
                status=200,
                resource_type="payment_intent",
                resource_id=intent_id,
            )
        sent = await self.send_link(ctx, intent_id, again=True)
        if sent is None:
            raise PaymentRejected("The payment link could not be made. Take the payment at the counter.")
        return sent

    async def list(
        self, principal: StaffPrincipal, which: IntentFilter, cursor: str | None, limit: int
    ) -> CursorPage[IntentView]:
        await self._entitlements.require(FEATURE)
        reach = principal.access.authorize(Permission.PAYMENTS_READ)
        after = self._cursors.decode(cursor) if cursor else None
        statuses: dict[IntentFilter, tuple[str, ...] | None] = {
            "open": tuple(OPEN_INTENT),
            "paid": ("paid", "partially_refunded", "refunded"),
            "closed": ("expired", "cancelled", "failed"),
            "all": None,
        }
        async with UnitOfWork(self._router, current_tenant()) as uow:
            query = (
                select(PaymentIntent)
                .outerjoin(Appointment, Appointment.id == PaymentIntent.appointment_id)
                .where(_reached(reach))
                .order_by(PaymentIntent.id.desc())
                .limit(limit + 1)
            )
            wanted = statuses[which]
            if wanted is not None:
                query = query.where(PaymentIntent.status.in_(wanted))
            if after is not None:
                query = query.where(PaymentIntent.id < after)
            rows = list(await uow.session.scalars(query))
            views = [await _view(uow.session, row) for row in rows]
            return self._cursors.page(views, limit, [row.id for row in rows])

    async def version_of(self, principal: StaffPrincipal, intent_id: uuid.UUID) -> int:
        """The intent's version, which every status change bumps, for the counter's live stream (E19-S05-T03);
        404 outside the caller's reach."""
        await self._entitlements.require(FEATURE)
        reach = principal.access.authorize(Permission.PAYMENTS_READ)
        async with UnitOfWork(self._router, current_tenant()) as uow:
            return (await _intent_within(uow.session, intent_id, reach)).version

    async def detail(self, principal: StaffPrincipal, intent_id: uuid.UUID) -> IntentDetail:
        await self._entitlements.require(FEATURE)
        reach = principal.access.authorize(Permission.PAYMENTS_READ)
        async with UnitOfWork(self._router, current_tenant()) as uow:
            session = uow.session
            row = await _intent_within(session, intent_id, reach)
            payments = list(
                await session.scalars(
                    select(Payment).where(Payment.payment_intent_id == row.id).order_by(Payment.created_at)
                )
            )
            refunds = list(
                await session.scalars(
                    select(Refund)
                    .where(Refund.payment_id.in_([each.id for each in payments]))
                    .order_by(Refund.created_at)
                )
            )
            taken = {each.id: 0 for each in payments}
            for refund in refunds:
                if refund.status not in ("failed", "rejected"):
                    taken[refund.payment_id] += refund.amount_paise
            return IntentDetail(
                await _view(session, row),
                tuple(
                    PaymentLine(
                        id=each.id,
                        provider_payment_id=each.provider_payment_id,
                        method=each.method,
                        amount_paise=each.amount_paise,
                        status=each.status,
                        verified_via=each.verified_via,
                        captured_at=each.captured_at,
                        refundable_paise=max(0, each.amount_paise - taken[each.id])
                        if each.verified_via != "external"
                        else 0,
                    )
                    for each in payments
                ),
                tuple(
                    RefundLine(
                        id=each.id,
                        payment_id=each.payment_id,
                        amount_paise=each.amount_paise,
                        status=each.status,
                        rule=each.rule,
                        needs_approval=each.needs_approval,
                        created_at=each.created_at,
                    )
                    for each in refunds
                ),
            )

    async def cancel(self, principal: StaffPrincipal, intent_id: uuid.UUID) -> IntentView:
        """POST /payment-intents/{id}/cancel: an unpaid request ends, its link is cancelled at the gateway.
        The answer's `link_cancel_pending` says the gateway has not confirmed that yet: the link may still be
        paid, so the appointment takes no new request until it does (the retry job keeps asking)."""
        await self._entitlements.require(FEATURE)
        reach = principal.access.authorize(Permission.PAYMENTS_COLLECT)
        ctx = current_tenant()
        async with UnitOfWork(self._router, ctx) as uow:
            await _intent_within(uow.session, intent_id, reach)
            row = await lock_intent(uow.session, intent_id)
            if row is None:
                raise NotFound("Payment request not found.")
            if row.status in OPEN_INTENT:
                await end_intent(
                    uow.session, row, "cancelled", self._audit, actor="staff", link_to_cancel=True
                )
            pending = row.link_cancel_pending_since is not None
        if pending:
            await self._cancel_link(ctx, intent_id)
        async with UnitOfWork(self._router, ctx) as uow:
            found = await uow.session.get(PaymentIntent, intent_id, populate_existing=True)
            if found is None:
                raise NotFound("Payment request not found.")
            return await _view(uow.session, found)

    # --- after commit: the link ----------------------------------------------------------------------------

    async def send_link(
        self, ctx: TenantContext, intent_id: uuid.UUID, *, again: bool = False
    ) -> IntentView | None:
        """Make the intent's link (3 attempts on the same reference) and send it to the patient. None when the
        gateway refused or did not answer 3 times: a pay-to-confirm hold is then released."""
        async with UnitOfWork(self._router, ctx) as uow:
            row = await uow.session.get(PaymentIntent, intent_id)
            if row is None or row.status not in OPEN_INTENT:
                return None if row is None else await _view(uow.session, row)
            account = await _account_of(uow, row)
            call = await self._runner.call_for(uow, account)
            reference = IntentRef(row.id, row.amount_paise, row.currency, row.purpose)
            expires, has_link, attempts = (
                row.expires_at,
                row.provider_link_id is not None,
                row.create_attempts,
            )
        link = None
        unknown = False  # an attempt may have made a link we never heard of
        if not has_link:
            while attempts < LINK_ATTEMPTS and link is None:
                attempts += 1
                try:
                    link = await self._runner.run(
                        ctx.tenant_id,
                        account.id,
                        "create_link",
                        lambda: self._runner.gateway.create_link(
                            call, reference, expire_by=expires, upi_only=True
                        ),
                    )
                except GatewayCallFailed as error:
                    unknown = unknown or error.unknown
                    if error.rejected:
                        attempts = LINK_ATTEMPTS
                except PaymentUnavailable:
                    attempts = LINK_ATTEMPTS  # the breaker is open: no call would be made
        orphan = False
        async with UnitOfWork(self._router, ctx) as uow:
            session = uow.session
            row = await lock_intent(session, intent_id)
            if row is None:
                return None
            if link is not None and row.provider_link_id is None:
                row.provider_link_id = link.link_ref
            if row.status not in OPEN_INTENT:
                # Ended meanwhile (a cancel, an expiry): a link made now is payable at the gateway, so it is
                # kept, marked and cancelled after this commits.
                if link is not None or unknown:
                    await mark_cancel_pending(session, row)
                    orphan = True
                view = await _view(session, row)
            else:
                row.create_attempts = min(attempts, LINK_ATTEMPTS)
                if row.provider_link_id is None:
                    if row.create_attempts >= LINK_ATTEMPTS:
                        await end_intent(
                            uow.session, row, "failed", self._audit, actor="system", link_to_cancel=unknown
                        )
                        await self._tell(uow, row, None, failed=True)
                    return None
                view = None
        if view is not None:
            if orphan:
                await self._cancel_link(ctx, intent_id)
            return view
        async with UnitOfWork(self._router, ctx) as uow:
            session = uow.session
            row = await lock_intent(session, intent_id)
            if row is None or row.status not in OPEN_INTENT:
                return None if row is None else await _view(session, row)
            url = link.url if link is not None else None
            if url is not None or again:
                channel = await self._tell(uow, row, url, failed=False)
                row.status = "link_sent"
                row.version += 1
                self._audit.write(
                    session,
                    AuditEntry(
                        action="payment.link_sent",
                        entity_type="payment_intent",
                        entity_id=str(row.id),
                        patient_id=row.patient_id,
                        args={"intent_id": str(row.id), "channel": channel or "none"},
                    ),
                )
            await session.flush()
            return await _view(session, row)

    async def _tell(
        self, uow: UnitOfWork, row: PaymentIntent, url: str | None, *, failed: bool
    ) -> str | None:
        """The patient's message: the link, or 'try again'. Its channel, or None when none could take it."""
        if self._outbound is None or row.appointment_id is None:
            return None
        session = uow.session
        appointment = await session.get(Appointment, row.appointment_id)
        if appointment is None:
            return None
        holder = await holder_for(session, appointment)
        if holder is None:
            return None
        zone = ZoneInfo(await session.scalar(select(ClinicSettings.timezone)) or "Asia/Kolkata")
        doctor = await session.scalar(select(Doctor.name).where(Doctor.id == appointment.doctor_id))
        start = appointment.start_time.astimezone(zone)
        values = {
            "amount": f"Rs {row.amount_paise // 100}.{row.amount_paise % 100:02d}",
            "doctor": doctor or "",
            "date": start.strftime("%d %b %Y"),
            "time": start.strftime("%I:%M %p").lstrip("0"),
            "reference": appointment.ref,
            "expires": row.expires_at.astimezone(zone).strftime("%I:%M %p").lstrip("0"),
        }
        if url is not None:
            values["link"] = url
        kind = "payment_failed" if failed else "payment_link"
        try:
            async with session.begin_nested():
                sent = await self._outbound.notify(
                    uow,
                    Notice(
                        purpose="alert" if failed else "payment_link",
                        account_holder_id=holder,
                        values=values,
                        patient_id=appointment.patient_id,
                        branch_id=appointment.branch_id,
                        appointment_id=appointment.id,
                        urgent=True,
                        idempotency_key=f"{kind}:{row.id}:{row.version}",
                    ),
                )
        except TemplateRenderFailed:
            log.warning("payment_message_not_rendered", intent_id=str(row.id))
            return None
        return sent.channel

    async def _cancel_link(self, ctx: TenantContext, intent_id: uuid.UUID) -> bool:
        """Ask the gateway to cancel an ended intent's link, after our change is committed. Only the
        gateway's answer clears the pending mark. Without a link id (its creation timed out, or was still in
        flight) the link is first looked up by our reference; none there clears the mark only once no
        creation can still be running (RESOLVE_AFTER)."""
        async with UnitOfWork(self._router, ctx) as uow:
            row = await uow.session.get(PaymentIntent, intent_id)
            if row is None or row.link_cancel_pending_since is None:
                return True
            account = await _account_by_id(uow.session, row.gateway_account_id)
            if account is None or account.access_token_ct is None:
                return False  # disconnected: the mark stays until the link's own expiry passes
            call = await self._runner.call_for(uow, account)
            link_ref, since = row.provider_link_id, row.link_cancel_pending_since
            account_id, is_qr = account.id, row.channel == "counter_qr"
        if link_ref is None:
            try:
                found = await self._runner.run(
                    ctx.tenant_id,
                    account_id,
                    "fetch_by_reference",
                    partial(self._runner.gateway.fetch_by_reference, call, str(intent_id)),
                )
            except GatewayCallFailed, PaymentUnavailable:
                return False
            if found is not None and found.link_ref is not None:
                link_ref = found.link_ref
                async with UnitOfWork(self._router, ctx) as uow:
                    await uow.session.execute(
                        update(PaymentIntent)
                        .where(PaymentIntent.id == intent_id, PaymentIntent.provider_link_id.is_(None))
                        .values(provider_link_id=link_ref)
                    )
            elif found is not None and found.paid:
                return False  # paid already: the capture's webhook settles it; nothing to cancel
            else:
                async with UnitOfWork(self._router, ctx) as uow:
                    cleared = await uow.session.execute(
                        update(PaymentIntent)
                        .where(
                            PaymentIntent.id == intent_id,
                            PaymentIntent.provider_link_id.is_(None),
                            PaymentIntent.link_cancel_pending_since == since,
                            PaymentIntent.link_cancel_pending_since <= func.now() - RESOLVE_AFTER,
                        )
                        .values(link_cancel_pending_since=None)
                        .returning(PaymentIntent.id)
                    )
                    return cleared.first() is not None
        close = self._runner.gateway.close_qr if is_qr else self._runner.gateway.cancel_link
        done = await self._runner.attempt(
            ctx.tenant_id, account_id, "close_qr" if is_qr else "cancel_link", partial(close, call, link_ref)
        )
        if not done:
            log.warning("payment_link_cancel_pending", intent_id=str(intent_id))
            return False
        async with UnitOfWork(self._router, ctx) as uow:
            closed = await uow.session.scalar(
                update(PaymentIntent)
                .where(PaymentIntent.id == intent_id, PaymentIntent.link_cancel_pending_since == since)
                .values(link_cancel_pending_since=None)
                .returning(PaymentIntent)
            )
            if is_qr and closed is not None:
                self._audit.write(uow.session, _qr_audit("payment.qr_close", closed))
        return True

    # --- the counter (E19-S05) -----------------------------------------------------------------------------

    async def show_qr(
        self, principal: StaffPrincipal, appointment_id: uuid.UUID, idempotency_key: str
    ) -> CounterQr:
        """POST /counter-qr: a single-use UPI QR for the visit's fee, made by the gateway with the intent's id
        as its reference and closing after the hospital's counter time. A gateway that cannot make one is 409
        (reason qr_not_supported: send a link instead). When the gateway fails, the intent ends at once, so
        none is left open: no answer is 504 UPSTREAM_TIMEOUT, a refusal PAYMENT_REJECTED."""
        await self._entitlements.require(FEATURE)
        reach = principal.access.authorize(Permission.PAYMENTS_COUNTER)
        if not self._runner.gateway.capabilities().single_use_qr:
            raise Conflict(
                "This gateway cannot show a QR for an exact amount. Send a payment link instead.",
                reason="qr_not_supported",
            )
        ctx = current_tenant()
        async with UnitOfWork(self._router, ctx) as uow:
            session = uow.session
            appointment = await _appointment_within(session, appointment_id, reach, lock=True)
            principal.access.authorize(
                Permission.PAYMENTS_COUNTER, Place(appointment.branch_id, appointment.department_id)
            )
            amount = appointment.fee_paise or 0
            fingerprint = request_hash(
                {"appointment_id": appointment.id, "amount_paise": amount, "purpose": "counter"}
            )
            existing = await _by_key(session, idempotency_key)
            if existing is not None:
                if existing.request_hash != fingerprint:
                    raise IdempotencyConflict(
                        "This Idempotency-Key was already used for a different payment.", reason="key_reused"
                    )
                return CounterQr(await _view(session, existing), None, existing.expires_at, replayed=True)
            if appointment.status not in COUNTER_PAYABLE:
                raise Conflict("This appointment is not waiting for a payment.", reason="not_payable")
            if amount < MIN_PAISE:
                raise ValidationProblem(
                    "There is nothing to pay for this appointment.",
                    [FieldProblem("/appointment_id", "nothing_to_pay", "This visit has no fee to collect.")],
                )
            await _refuse_live_intent(session, appointment.id)
            account = await active_account(session, appointment.branch_id)
            settings_doc = await session.scalar(select(ClinicSettings.settings_doc))
            closes = self._clock() + timedelta(minutes=rules_of(settings_doc or {}).counter_qr_minutes)
            row = PaymentIntent(
                id=uuid.uuid7(),
                tenant_id=ctx.tenant_id,
                gateway_account_id=account.id,
                purpose="counter",
                appointment_id=appointment.id,
                patient_id=appointment.patient_id,
                account_holder_id=appointment.booked_by_account_holder_id,
                amount_paise=amount,
                channel="counter_qr",
                expires_at=closes,
                idempotency_key=idempotency_key,
                request_hash=fingerprint,
            )
            session.add(row)
            await session.flush()
            self._audit.write(session, intent_created(row, "staff"))
            call = await self._runner.call_for(uow, account)
            reference = IntentRef(row.id, row.amount_paise, row.currency, row.purpose)
            intent_id, account_id = row.id, account.id
        try:
            qr = await self._runner.run(
                ctx.tenant_id,
                account_id,
                "create_upi_qr",
                partial(self._runner.gateway.create_upi_qr, call, reference, close_by=closes),
            )
        except GatewayCallFailed as error:
            await self._end_unshown(ctx, intent_id)
            if error.unknown:
                raise UpstreamTimeout("The payment gateway did not answer. Try again.") from error
            raise PaymentRejected(
                "The gateway could not make a QR. Send a payment link or take the payment on the HIS."
            ) from error
        except PaymentUnavailable:
            await self._end_unshown(ctx, intent_id)
            raise
        async with UnitOfWork(self._router, ctx) as uow:
            session = uow.session
            shown = await lock_intent(session, intent_id)
            if shown is None:
                raise NotFound("Payment request not found.")
            shown.provider_link_id = qr.qr_ref
            ended = shown.status not in OPEN_INTENT  # cancelled while the gateway made it: close it again
            if ended:
                await mark_cancel_pending(session, shown)
            else:
                shown.status = "link_sent"
                shown.version += 1
                self._audit.write(session, _qr_audit("payment.qr_create", shown))
            await session.flush()
            view = await _view(session, shown)
        if ended:
            await self._cancel_link(ctx, intent_id)
            raise Conflict("This payment request was cancelled.", reason="intent_closed")
        return CounterQr(view, qr.image_payload, qr.closes_at, replayed=False)

    async def record_external(
        self,
        principal: StaffPrincipal,
        intent_id: uuid.UUID,
        his_receipt_ref: str,
        method: Literal["card", "other"],
        idempotency_key: str,
    ) -> IntentView:
        """POST /payment-intents/{id}/external: cash or card taken on the HIS against a counter intent, with
        the HIS receipt number, recorded as verified_via external. It never marks a gateway payment paid: the
        intent's QR is closed at the gateway, and a capture that still arrives is a duplicate to refund."""
        await self._entitlements.require(FEATURE)
        reach = principal.access.authorize(Permission.PAYMENTS_COUNTER)
        ctx = current_tenant()
        async with UnitOfWork(self._router, ctx) as uow:
            session = uow.session
            await _intent_within(session, intent_id, reach)
            row = await lock_intent(session, intent_id)
            if row is None:
                raise NotFound("Payment request not found.")
            replay = await claim(
                session,
                scope=EXTERNAL_SCOPE,
                key=idempotency_key,
                actor=f"staff:{principal.user_id}",
                body={"intent_id": str(intent_id), "his_receipt_ref": his_receipt_ref, "method": method},
            )
            if replay is not None:
                return await _view(session, row)
            if row.channel != "counter_qr":
                raise Conflict("Only a counter payment can be recorded from the HIS.", reason="not_counter")
            if row.status not in OPEN_INTENT:
                raise Conflict("This payment request is no longer open.", reason="intent_closed")
            now = await session.scalar(select(func.now()))
            payment_id = uuid.uuid7()
            try:
                async with session.begin_nested():
                    session.add(
                        Payment(
                            id=payment_id,
                            payment_intent_id=row.id,
                            gateway_account_id=row.gateway_account_id,
                            provider_payment_id=f"his:{his_receipt_ref}",
                            method=method,
                            amount_paise=row.amount_paise,
                            status="captured",
                            captured_at=now,
                            verified_via="external",
                            his_receipt_ref=his_receipt_ref,
                        )
                    )
                    await session.flush()
            except IntegrityError as error:
                if constraint_name(error) != "uq_payments_provider":
                    raise
                raise Conflict(
                    "This HIS receipt number is already recorded.", reason="receipt_recorded"
                ) from error
            old = row.status
            row.status = "paid"
            row.version += 1
            if row.provider_link_id is not None:
                await mark_cancel_pending(session, row)
            session.add(
                PaymentEvent(
                    payment_intent_id=row.id,
                    payment_id=payment_id,
                    source="api_response",
                    event_type="payment.external",
                    old_status=old,
                    new_status="paid",
                    amount_paise=row.amount_paise,
                    occurred_at=now,
                )
            )
            await complete(
                session,
                scope=EXTERNAL_SCOPE,
                key=idempotency_key,
                status=200,
                resource_type="payment",
                resource_id=payment_id,
            )
            self._audit.write(
                session,
                AuditEntry(
                    action="payment.external_recorded",
                    entity_type="payment",
                    entity_id=str(payment_id),
                    patient_id=row.patient_id,
                    args={"intent_id": str(row.id), "method": method, "amount_paise": row.amount_paise},
                ),
            )
            pending = row.link_cancel_pending_since is not None
            view = await _view(session, row)
        if pending:
            await self._cancel_link(ctx, intent_id)
        return view

    async def _end_unshown(self, ctx: TenantContext, intent_id: uuid.UUID) -> None:
        """The QR was not made, or its answer was lost: the intent ends now, so the cashier can try again at
        once. A QR the lost answer made was never on screen, so no one can pay it, and the gateway closes it
        itself at its close time."""
        async with UnitOfWork(self._router, ctx) as uow:
            row = await lock_intent(uow.session, intent_id)
            if row is not None and row.status in OPEN_INTENT:
                await end_intent(uow.session, row, "failed", self._audit, actor="system")

    # --- jobs ----------------------------------------------------------------------------------------------

    async def expire_due(self, uow: UnitOfWork, now: datetime) -> int:
        """`holds.expire` (every minute): unpaid intents past their expiry end, their holds are released and
        the patient is told the booking was not completed (E19-S02-AC4). That is committed in its own
        transaction first, so no gateway answer can keep a slot held; the links are cancelled afterwards."""
        async with UnitOfWork(self._router, uow.context) as own:
            due = list(
                await own.session.scalars(
                    select(PaymentIntent.id)
                    .where(PaymentIntent.status.in_(OPEN_INTENT), PaymentIntent.expires_at <= now)
                    .order_by(PaymentIntent.expires_at)
                    .limit(EXPIRY_BATCH)
                )
            )
            rows = []
            pending: list[uuid.UUID] = []
            for intent_id in due:
                row = await lock_intent(own.session, intent_id)
                if row is None or row.status not in OPEN_INTENT or row.expires_at > now:
                    continue  # paid or ended meanwhile
                rows.append(row)
                await end_intent(
                    own.session, row, "expired", self._audit, actor="system", link_to_cancel=True
                )
                await self._tell(own, row, None, failed=True)
                if row.link_cancel_pending_since is not None:
                    pending.append(row.id)
        for intent_id in pending:
            await self._cancel_link(uow.context, intent_id)
        return len(rows)

    async def retry_link_cancels(self, uow: UnitOfWork, now: datetime) -> int:
        """`payments.link_cancel_retry` (every 5 minutes): ask again for each unconfirmed link cancel until
        the gateway confirms it, or the link's own expiry passes and nobody can pay it any more."""
        async with UnitOfWork(self._router, uow.context) as own:
            await own.session.execute(
                update(PaymentIntent)
                .where(PaymentIntent.link_cancel_pending_since.is_not(None), PaymentIntent.expires_at <= now)
                .values(link_cancel_pending_since=None)
            )
            due = list(
                await own.session.scalars(
                    select(PaymentIntent.id)
                    .where(PaymentIntent.link_cancel_pending_since.is_not(None))
                    .order_by(PaymentIntent.link_cancel_pending_since)
                    .limit(EXPIRY_BATCH)
                )
            )
        confirmed = 0
        for intent_id in due:
            confirmed += 1 if await self._cancel_link(uow.context, intent_id) else 0
        return confirmed


async def _refuse_live_intent(session: AsyncSession, appointment_id: uuid.UUID) -> None:
    """An appointment is charged once: not while a request is open, never again once paid, and not while an
    ended request's link may still be paid at the gateway. One query, under the appointment's lock."""
    live = (
        await session.execute(
            select(PaymentIntent.id, PaymentIntent.status)
            .where(
                PaymentIntent.appointment_id == appointment_id,
                PaymentIntent.status.in_(LIVE_INTENT)
                | (
                    PaymentIntent.link_cancel_pending_since.is_not(None)
                    & (PaymentIntent.expires_at > func.now())
                ),
            )
            .limit(1)
        )
    ).first()
    if live is None:
        return
    if live.status in OPEN_INTENT:
        raise Conflict(
            "A payment request for this appointment is already open.",
            reason="already_open",
            intent_id=str(live.id),
        )
    if live.status in LIVE_INTENT:
        raise Conflict("This appointment is already paid.", reason="already_paid", intent_id=str(live.id))
    raise Conflict(
        "The last payment link for this appointment may still be paid; the gateway has not confirmed it is "
        "cancelled. Try again in a few minutes.",
        reason="cancel_pending",
        intent_id=str(live.id),
    )


def _qr_audit(action: str, row: PaymentIntent) -> AuditEntry:
    return AuditEntry(
        action=action,
        entity_type="payment_intent",
        entity_id=str(row.id),
        patient_id=row.patient_id,
        args={"intent_id": str(row.id), "amount_paise": row.amount_paise},
    )


async def lock_intent(session: AsyncSession, intent_id: uuid.UUID) -> PaymentIntent | None:
    """The intent, locked after its appointment: every writer of intents takes the appointment's lock first
    (create, send_link, cancel, expiry, the capture processor), so its checks see one order of events."""
    appointment_id = await session.scalar(
        select(PaymentIntent.appointment_id).where(PaymentIntent.id == intent_id)
    )
    if appointment_id is not None:
        await session.execute(
            select(Appointment.id).where(Appointment.id == appointment_id).with_for_update()
        )
    found: PaymentIntent | None = await session.scalar(
        select(PaymentIntent)
        .where(PaymentIntent.id == intent_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    return found


async def _by_key(session: AsyncSession, key: str) -> PaymentIntent | None:
    found: PaymentIntent | None = await session.scalar(
        select(PaymentIntent).where(PaymentIntent.idempotency_key == key)
    )
    return found


def _reached(reach: Reach) -> ColumnElement[bool]:
    """Intents of an appointment at a branch the caller reaches; others belong to the whole hospital."""
    return within(reach, branch=Appointment.branch_id, department=Appointment.department_id)


async def _appointment_within(
    session: AsyncSession, appointment_id: uuid.UUID, reach: Reach, *, lock: bool = False
) -> Appointment:
    query = select(Appointment).where(
        Appointment.id == appointment_id,
        within(reach, branch=Appointment.branch_id, department=Appointment.department_id),
    )
    found = await session.scalar(query.with_for_update() if lock else query)
    if found is None:
        raise NotFound("Appointment not found.")
    return found


async def _intent_within(
    session: AsyncSession, intent_id: uuid.UUID, reach: Reach, *, lock: bool = False
) -> PaymentIntent:
    query = (
        select(PaymentIntent)
        .outerjoin(Appointment, Appointment.id == PaymentIntent.appointment_id)
        .where(PaymentIntent.id == intent_id, _reached(reach))
    )
    found = await session.scalar(query.with_for_update(of=PaymentIntent) if lock else query)
    if found is None:
        raise NotFound("Payment request not found.")
    return found


async def _account_of(uow: UnitOfWork, row: PaymentIntent) -> PaymentGatewayAccount:
    account = await _account_by_id(uow.session, row.gateway_account_id)
    if account is None:
        raise NotFound()
    return account


async def _account_by_id(session: AsyncSession, account_id: uuid.UUID) -> PaymentGatewayAccount | None:
    return await session.get(PaymentGatewayAccount, account_id)


async def _view(session: AsyncSession, row: PaymentIntent) -> IntentView:
    appointment = (
        (
            await session.execute(
                select(Appointment.ref, Appointment.branch_id).where(Appointment.id == row.appointment_id)
            )
        ).first()
        if row.appointment_id
        else None
    )
    return IntentView(
        id=row.id,
        purpose=row.purpose,
        status=row.status,
        channel=row.channel,
        amount_paise=row.amount_paise,
        currency=row.currency,
        appointment_id=row.appointment_id,
        appointment_ref=appointment.ref if appointment else None,
        branch_id=appointment.branch_id if appointment else None,
        expires_at=row.expires_at,
        link_sent=row.provider_link_id is not None,
        link_cancel_pending=row.link_cancel_pending_since is not None,
        created_at=row.created_at,
        version=row.version,
    )
