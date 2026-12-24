"""Verified gateway events from the webhook inbox, applied once each (E19-S03-T02, T03; backend LLD 10.9).

The gateway process verified the signature and stored the event under the tenant its endpoint's route names
(never a payload field such as notes). Here, in the tenant's transaction:

- A capture of the exact amount of an open intent records the payment, marks the intent paid and confirms
  a pay-to-confirm booking. Nothing else marks anything paid (E19-S02-AC3).
- A capture after the hold ended confirms the booking if its slot is still free; otherwise a full refund
  to the original payment starts by rule (`auto_late_payment`) and finance sees a `paid_not_booked` gap.
- A capture of another amount, or a second capture of a paid intent, records the payment and raises an
  `amount_mismatch` gap; the booking is not confirmed.
- A refund event settles our refund; one that arrives before we know the refund raises, so the inbox tries
  it again (5 times, then failed and replayable) instead of losing it.
- A link that expired or was cancelled at the gateway ends an intent still open.
- `account.app.authorization_revoked` revokes the account at once (E19-S01-AC5).

The status poller (`apply_polled_capture`, E19-S03-AC7) feeds a capture the gateway reports for an open
intent through the same capture rules, as source `reconciliation`, for when a webhook is late or Razorpay
disabled it.

Each applied change is a `payment_events` row and an audit `payment.state_change`. An event id already
applied is skipped, so a replay from the dead-letter queue applies it exactly once.
"""

import hashlib
import uuid
from datetime import date, datetime
from typing import Final, Literal
from zoneinfo import ZoneInfo

import structlog
from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError

from clinic.db.models import Appointment, WebhookInbox
from clinic.payments.app.ending import end_intent
from clinic.payments.app.gateway_accounts import revoke_account
from clinic.payments.app.intents import LIVE_INTENT, lock_intent
from clinic.payments.app.ports import GatewayStatus
from clinic.payments.app.refunds import auto_refund, settle_refund
from clinic.payments.domain.state_machine import (
    CaptureDecision,
    GatewayEvent,
    IntentState,
    ends_open_intent,
    on_capture,
)
from clinic.payments.infra.models import (
    Payment,
    PaymentEvent,
    PaymentGatewayAccount,
    PaymentIntent,
    ReconciliationItem,
    ReconciliationRun,
    Refund,
)
from clinic.payments.infra.razorpay_events import EVENT_ID_HEADER, MalformedEventError, parse_event
from clinic.scheduling.infra.models import SlotHold
from clinic.services.booking import DOUBLE_BOOKING_CONSTRAINTS, constraint_name
from clinic.shared.db.unit_of_work import UnitOfWork
from clinic.shared.events import PAYMENT_CAPTURED
from clinic.shared.outbox import DomainEvent
from clinic.shared.ports import AuditEntry, AuditWriter
from clinic.shared.webhooks.inbox import InboxItem, Outcome

log = structlog.get_logger(__name__)

PROVIDER: Final = "razorpay"
BUSINESS_ZONE: Final = ZoneInfo("Asia/Kolkata")  # gateway settlement days are Indian days
type Source = Literal["webhook", "reconciliation"]  # payments.verified_via and payment_events.source


class RefundNotYetKnownError(Exception):
    """A refund event for a refund we have not stored yet: the inbox tries it again later."""


class PaymentProcessor:
    """The `razorpay` processor of the inbox-payments queue."""

    def __init__(self, audit: AuditWriter) -> None:
        self._audit = audit

    async def __call__(self, uow: UnitOfWork, item: InboxItem) -> Outcome:
        event = parse_event(item.body, {EVENT_ID_HEADER: item.provider_event_id})
        if event is None:
            return "ignored"
        session = uow.session
        seen = await session.scalar(
            select(PaymentEvent.id).where(
                PaymentEvent.source == "webhook", PaymentEvent.provider_event_id == event.provider_event_id
            )
        )
        if seen is not None or await _replayed(uow, item):
            return "ignored"
        account = await session.scalar(
            select(PaymentGatewayAccount)
            .where(
                PaymentGatewayAccount.provider == PROVIDER,
                PaymentGatewayAccount.merchant_account_id == event.account_ref,
            )
            .with_for_update()
        )
        if account is None or event.account_ref is None:
            # The gateway process stores only bodies signed for the routed account; this names none of ours.
            log.error("payment_event_account_unknown", provider_event_id=event.provider_event_id)
            return "ignored"
        if event.kind == "captured":
            return await self._captured(uow, event, item.id, account)
        if event.kind in ("refund_processed", "refund_failed"):
            return await self._refund(uow, event, account)
        if event.kind in ("link_expired", "link_cancelled"):
            intent = await _intent_for(uow, event)
            if intent is None or intent.gateway_account_id != account.id:
                return "ignored"
            if intent.link_cancel_pending_since is not None:
                intent.link_cancel_pending_since = None  # the gateway says the link can no longer be paid
            if not ends_open_intent(event.kind, intent.status):
                await session.flush()
                return "processed"
            await end_intent(
                session,
                intent,
                "expired" if event.kind == "link_expired" else "cancelled",
                self._audit,
                actor="gateway",
            )
            return "processed"
        if event.kind == "authorization_revoked":
            # Only the account the signed body names; a revocation from before its latest connection is old.
            connected = account.connected_at or account.created_at
            if account.status == "revoked" or event.occurred_at < connected:
                log.warning("payment_revocation_ignored", gateway_account_id=str(account.id))
                return "ignored"
            await revoke_account(uow, account, self._audit, source="gateway")
            return "processed"
        if event.kind == "failed":
            intent = await _intent_for(uow, event)
            if intent is None or intent.gateway_account_id != account.id:
                return "ignored"
            # The patient may try again on the same link until it expires; only the event is kept.
            await _record_event(
                uow, event, item.id, intent_id=intent.id, old=intent.status, new=intent.status
            )
            return "processed"
        return "ignored"

    async def apply_polled_capture(
        self, uow: UnitOfWork, account: PaymentGatewayAccount, status: GatewayStatus, intent_id: uuid.UUID
    ) -> bool:
        """A capture the gateway reports for our reference, applied like its webhook; True when it changed
        anything. A payment already recorded, say from the webhook, is not applied again."""
        if not status.paid or status.provider_payment_id is None or status.amount_paise is None:
            return False
        now: datetime = (await uow.session.execute(select(func.now()))).scalar_one()
        event = GatewayEvent(
            provider_event_id=f"poll:{status.provider_payment_id}"[:255],
            kind="captured",
            occurred_at=status.captured_at or now,
            reference=str(intent_id),
            account_ref=account.merchant_account_id,
            provider_payment_id=status.provider_payment_id,
            amount_paise=status.amount_paise,
            currency=status.currency,
            method=status.method,
        )
        return await self._captured(uow, event, None, account, source="reconciliation") == "processed"

    async def _captured(
        self,
        uow: UnitOfWork,
        event: GatewayEvent,
        inbox_id: uuid.UUID | None,
        account: PaymentGatewayAccount,
        *,
        source: Source = "webhook",
    ) -> Outcome:
        session = uow.session
        intent = await _intent_for(uow, event)
        if intent is None or event.provider_payment_id is None or intent.gateway_account_id != account.id:
            log.error("payment_capture_unmatched", provider_event_id=event.provider_event_id)
            return "ignored"
        if event.amount_paise is None:
            # A capture without a readable amount is never confirmed or guessed: retried, then replayable.
            raise MalformedEventError("capture without an amount")
        known = await session.scalar(
            select(Payment.id).where(
                Payment.gateway_account_id == intent.gateway_account_id,
                Payment.provider_payment_id == event.provider_payment_id,
            )
        )
        if known is not None:
            return "ignored"
        decision = on_capture(
            IntentState(intent.status, intent.amount_paise, intent.currency),
            event.amount_paise,
            event.currency,
        )
        payment = Payment(
            id=uuid.uuid7(),
            payment_intent_id=intent.id,
            gateway_account_id=intent.gateway_account_id,
            provider_payment_id=event.provider_payment_id,
            method=event.method or "other",
            amount_paise=event.amount_paise,
            status="captured",
            captured_at=event.occurred_at,
            verified_via=source,
        )
        session.add(payment)
        await session.flush()
        old = intent.status
        other_live = None
        if decision is CaptureDecision.LATE and intent.appointment_id is not None:
            other_live = await session.scalar(
                select(PaymentIntent.id)
                .where(
                    PaymentIntent.appointment_id == intent.appointment_id,
                    PaymentIntent.id != intent.id,
                    PaymentIntent.status.in_(LIVE_INTENT),
                )
                .limit(1)
            )
        if decision is CaptureDecision.DUPLICATE or other_live is not None:
            # Paid twice for one visit: the second payment goes back in full by rule, and finance sees it.
            refund = await auto_refund(uow, payment, "auto_late_payment", self._audit)
            await _gap(uow, intent, payment, "paid_not_booked", event.occurred_at, refund_id=refund.id)
            log.error("payment_duplicate_refunded", intent_id=str(intent.id), refund_id=str(refund.id))
            await _record_event(
                uow,
                event,
                inbox_id,
                intent_id=intent.id,
                payment_id=payment.id,
                old=old,
                new=old,
                source=source,
            )
            self._audit.write(session, _state_change(intent, old, old, "duplicate_refunded"))
            return "processed"
        if decision is CaptureDecision.MISMATCH:
            await _gap(uow, intent, payment, "amount_mismatch", event.occurred_at)
            log.error("payment_amount_mismatch", intent_id=str(intent.id), decision=str(decision))
            await _record_event(
                uow,
                event,
                inbox_id,
                intent_id=intent.id,
                payment_id=payment.id,
                old=old,
                new=old,
                source=source,
            )
            self._audit.write(session, _state_change(intent, old, old, str(decision)))
            return "processed"
        intent.status = "paid"
        intent.link_cancel_pending_since = None  # the link was used: nothing is left to cancel
        intent.version += 1
        booked = await self._confirm(uow, intent, late=decision is CaptureDecision.LATE)
        if not booked:
            # Paid for a visit we could not book (its slot went, or it was cancelled meanwhile): back in full.
            refund = await auto_refund(uow, payment, "auto_late_payment", self._audit)
            await _gap(uow, intent, payment, "paid_not_booked", event.occurred_at, refund_id=refund.id)
        else:  # the receipt (E19-S06), after this commits
            uow.outbox.add(
                DomainEvent.of(
                    PAYMENT_CAPTURED, payment.id, {"payment_id": payment.id, "payment_intent_id": intent.id}
                )
            )
        await session.flush()
        await _record_event(
            uow,
            event,
            inbox_id,
            intent_id=intent.id,
            payment_id=payment.id,
            old=old,
            new="paid",
            source=source,
        )
        self._audit.write(session, _state_change(intent, old, "paid", str(decision)))
        return "processed"

    async def _confirm(self, uow: UnitOfWork, intent: PaymentIntent, *, late: bool) -> bool:
        """Book the paid appointment. True when it is booked; False when its slot went meanwhile."""
        if intent.appointment_id is None:
            return True
        session = uow.session
        appointment = await session.scalar(
            select(Appointment).where(Appointment.id == intent.appointment_id).with_for_update()
        )
        if appointment is None:
            return False
        if appointment.status in ("booked", "booked_pay_at_counter", "completed"):
            return True
        waiting = ("pending_payment", "hold_expired") if late else ("pending_payment",)
        if appointment.status not in waiting:
            return False
        try:
            async with session.begin_nested():
                await session.execute(
                    update(Appointment)
                    .where(Appointment.id == appointment.id)
                    .values(status="booked", hold_expires_at=None)
                )
        except IntegrityError as error:
            if constraint_name(error) not in DOUBLE_BOOKING_CONSTRAINTS:
                raise
            return False
        await session.execute(
            update(SlotHold)
            .where(SlotHold.appointment_id == appointment.id, SlotHold.status == "active")
            .values(status="converted", release_reason="converted")
        )
        self._audit.write(
            session,
            AuditEntry(
                action="appointment.payment_confirmed",
                entity_type="appointment",
                entity_id=str(appointment.id),
                patient_id=appointment.patient_id,
                branch_id=appointment.branch_id,
                args={"intent_id": str(intent.id), "late": late},
            ),
        )
        return True

    async def _refund(self, uow: UnitOfWork, event: GatewayEvent, account: PaymentGatewayAccount) -> Outcome:
        session = uow.session
        refund = None
        by_receipt = False
        if event.provider_refund_id is not None:
            refund = await session.scalar(
                select(Refund).where(Refund.provider_refund_id == event.provider_refund_id).with_for_update()
            )
        if refund is None and event.refund_reference is not None:
            try:
                ours = uuid.UUID(event.refund_reference)
            except ValueError:
                ours = None
            if ours is not None:
                refund = await session.scalar(select(Refund).where(Refund.id == ours).with_for_update())
                by_receipt = refund is not None
        if refund is None:
            raise RefundNotYetKnownError
        payment = await session.get(Payment, refund.payment_id)
        if (
            payment is None
            or payment.gateway_account_id != account.id
            or event.amount_paise != refund.amount_paise
            or event.provider_payment_id != payment.provider_payment_id
            or (by_receipt and refund.provider_refund_id not in (None, event.provider_refund_id))
        ):
            # Not the refund we asked for: it stays unsettled, and finance sees the gateway's figures.
            log.error("payment_refund_mismatch", refund_id=str(refund.id))
            if payment is not None:
                intent = await session.get_one(PaymentIntent, payment.payment_intent_id)
                await _gap(
                    uow,
                    intent,
                    payment,
                    "refund_mismatch",
                    event.occurred_at,
                    refund_id=refund.id,
                    actual_paise=event.amount_paise,
                )
            return "processed"
        await settle_refund(
            uow,
            refund,
            "processed" if event.kind == "refund_processed" else "failed",
            event.provider_refund_id,
            self._audit,
            source="webhook",
            provider_event_id=event.provider_event_id,
        )
        return "processed"


async def _replayed(uow: UnitOfWork, item: InboxItem) -> bool:
    """The same signed body arrived earlier under another event id: the id header is not signed."""
    earlier = await uow.session.scalar(
        select(WebhookInbox.id)
        .where(
            WebhookInbox.provider == item.provider,
            WebhookInbox.payload_sha256 == hashlib.sha256(item.body).digest(),
            WebhookInbox.id < item.id,
        )
        .limit(1)
    )
    return earlier is not None


async def _intent_for(uow: UnitOfWork, event: GatewayEvent) -> PaymentIntent | None:
    """The intent the event names, by our reference (the intent id), else by the gateway's link or QR id;
    locked after its appointment, as every writer of intents locks them (`lock_intent`)."""
    session = uow.session
    intent_id = None
    if event.reference is not None:
        try:
            intent_id = uuid.UUID(event.reference)
        except ValueError:
            intent_id = None
        if intent_id is not None:
            intent_id = await session.scalar(select(PaymentIntent.id).where(PaymentIntent.id == intent_id))
    if intent_id is None and event.link_ref is not None:
        intent_id = await session.scalar(
            select(PaymentIntent.id).where(
                (PaymentIntent.provider_link_id == event.link_ref)
                | (PaymentIntent.provider_order_id == event.link_ref)
            )
        )
    return None if intent_id is None else await lock_intent(session, intent_id)


async def _record_event(
    uow: UnitOfWork,
    event: GatewayEvent,
    inbox_id: uuid.UUID | None,
    *,
    intent_id: uuid.UUID,
    old: str,
    new: str,
    payment_id: uuid.UUID | None = None,
    source: Source = "webhook",
) -> None:
    uow.session.add(
        PaymentEvent(
            payment_intent_id=intent_id,
            payment_id=payment_id,
            source=source,
            provider_event_id=event.provider_event_id,
            event_type=f"payment.{event.kind}",
            old_status=old,
            new_status=new,
            amount_paise=event.amount_paise,
            webhook_inbox_id=inbox_id,
            occurred_at=event.occurred_at,
        )
    )
    await uow.session.flush()


async def _gap(
    uow: UnitOfWork,
    intent: PaymentIntent,
    payment: Payment,
    category: str,
    at: datetime,
    *,
    refund_id: uuid.UUID | None = None,
    actual_paise: int | None = None,
) -> None:
    """A reconciliation item for finance, in the run of the payment's business day. `actual_paise` is the
    gateway's figure when it is not the payment's own amount."""
    session = uow.session
    business_date: date = at.astimezone(BUSINESS_ZONE).date()
    await session.execute(
        insert(ReconciliationRun)
        .values(
            tenant_id=uow.context.tenant_id,
            gateway_account_id=intent.gateway_account_id,
            business_date=business_date,
        )
        .on_conflict_do_nothing()
    )
    run_id = await session.scalar(
        select(ReconciliationRun.id).where(
            ReconciliationRun.gateway_account_id == intent.gateway_account_id,
            ReconciliationRun.business_date == business_date,
        )
    )
    session.add(
        ReconciliationItem(
            reconciliation_run_id=run_id,
            category=category,
            payment_intent_id=intent.id,
            payment_id=payment.id,
            refund_id=refund_id,
            appointment_id=intent.appointment_id,
            provider_payment_id=payment.provider_payment_id,
            expected_paise=intent.amount_paise,
            actual_paise=payment.amount_paise if actual_paise is None else actual_paise,
        )
    )
    await session.flush()


def _state_change(intent: PaymentIntent, old: str, new: str, decision: str) -> AuditEntry:
    return AuditEntry(
        action="payment.state_change",
        entity_type="payment_intent",
        entity_id=str(intent.id),
        patient_id=intent.patient_id,
        args={"intent_id": str(intent.id), "from": old, "to": new, "decision": decision, "actor": "gateway"},
    )
