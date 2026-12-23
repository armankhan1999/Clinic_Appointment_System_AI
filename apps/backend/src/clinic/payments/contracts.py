"""What other contexts may use of payments (backend LLD 6.1, 6.9).

Scheduling's `Booking` asks `PaymentHolds` inside its own transaction whether a slot waits for payment
(E19-S02-T02, E19-S10-T01):

- `decide` reads the rules at hold time: the department's pay-to-confirm switch and hold (else the
  hospital's), the hospital's gateway account and its breaker. A free visit (under 100 paise) never waits.
  When the gateway cannot take the payment (no active account, or its breaker open) the hospital's fallback
  applies: Pay at counter books `booked_pay_at_counter`, Pause refuses with PAYMENT_UNAVAILABLE and books
  nothing. No payment state is ever guessed (CTL-35).
- `hold` runs after the appointment row is written: one `slot_holds` row of kind payment and one intent of
  purpose `opd_pay_to_confirm` for the fee the booking took from the fee master.
- `send_link` runs after the booking commits, so a gateway call never holds the slot's locks: the link is
  made and sent to the patient (`Intents.send_link`). When the gateway refuses it or does not answer three
  times the hold is released and the patient is told to try again (E19-S02-T04).
"""

import hashlib
import json
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Final, Literal, Protocol

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from clinic.db.models import Appointment, ClinicSettings
from clinic.org.infra.models import BranchDepartment
from clinic.payments.app.common import GatewayRunner, active_account
from clinic.payments.domain.errors import GatewayNotConnected, PaymentUnavailable
from clinic.payments.domain.rules import rules_of
from clinic.payments.infra.models import PaymentIntent
from clinic.scheduling.infra.models import SlotHold
from clinic.shared.db.unit_of_work import UnitOfWork
from clinic.shared.ports import AuditEntry, AuditWriter
from clinic.shared.tenancy import TenantContext

MIN_PAISE: Final = 100  # the smallest amount a gateway takes (payment_intents CHECK)
PAY_AT_COUNTER: Final = "pay_at_counter"


@dataclass(frozen=True, slots=True)
class HoldDecision:
    """`hold_minutes` set: hold the slot for payment with `gateway_account_id`. `fallback` set: the gateway
    cannot take it now and the hospital's fallback books the slot to be paid at the counter."""

    kind: Literal["hold", "fallback"]
    hold_minutes: int | None = None
    gateway_account_id: uuid.UUID | None = None
    reason: str | None = None


@dataclass(frozen=True, slots=True)
class HeldPayment:
    intent_id: uuid.UUID
    amount_paise: int
    expires_at: datetime


class LinkSender(Protocol):
    async def send_link(self, ctx: TenantContext, intent_id: uuid.UUID) -> object | None:
        """The intent's link made and sent; None when the gateway refused it or did not answer."""
        ...


class PaymentHolds:
    def __init__(self, runner: GatewayRunner, audit: AuditWriter, links: LinkSender | None = None) -> None:
        self._runner = runner
        self._audit = audit
        self._links = links

    async def decide(
        self,
        uow: UnitOfWork,
        *,
        branch_id: uuid.UUID,
        department_id: uuid.UUID | None,
        fee_paise: int | None,
    ) -> HoldDecision | None:
        """None: book as usual. Raises PAYMENT_UNAVAILABLE when the fallback is Pause."""
        if department_id is None or fee_paise is None or fee_paise < MIN_PAISE:
            return None
        session = uow.session
        rule = (
            await session.execute(
                select(BranchDepartment.pay_to_confirm, BranchDepartment.payment_hold_minutes).where(
                    BranchDepartment.branch_id == branch_id,
                    BranchDepartment.department_id == department_id,
                    BranchDepartment.status == "active",
                )
            )
        ).first()
        if rule is None or not rule.pay_to_confirm:
            return None
        doc = await session.scalar(select(ClinicSettings.settings_doc))
        rules = rules_of(doc or {})
        reason: str
        try:
            account = await active_account(session, branch_id)
        except GatewayNotConnected:
            reason = "gateway_not_connected"
        else:
            if not self._runner.is_open(uow.context.tenant_id, account.id):
                return HoldDecision("hold", rule.payment_hold_minutes or rules.hold_minutes, account.id)
            reason = "breaker_open"
        if rules.fallback != PAY_AT_COUNTER:
            raise PaymentUnavailable(
                "Online payment is not working right now, so this slot cannot be booked. "
                "Ask the hospital to call you back.",
                callback_offered=True,
            )
        return HoldDecision("fallback", reason=reason)

    @staticmethod
    def status_for(decision: HoldDecision | None) -> str:
        if decision is None:
            return "booked"
        return "pending_payment" if decision.kind == "hold" else "booked_pay_at_counter"

    def hold_until(self, decision: HoldDecision, now: datetime) -> datetime | None:
        if decision.kind != "hold" or decision.hold_minutes is None:
            return None
        return now + timedelta(minutes=decision.hold_minutes)

    async def hold(
        self, uow: UnitOfWork, appointment: Appointment, decision: HoldDecision
    ) -> HeldPayment | None:
        """The hold row and the intent, or the fallback's audit, in the booking's transaction."""
        session = uow.session
        if decision.kind == "fallback":
            appointment.staff_attention_reason = PAY_AT_COUNTER
            self._audit.write(
                session,
                AuditEntry(
                    action="payments.fallback_used",
                    entity_type="appointment",
                    entity_id=str(appointment.id),
                    patient_id=appointment.patient_id,
                    branch_id=appointment.branch_id,
                    args={"fallback": PAY_AT_COUNTER, "reason": decision.reason or "unknown"},
                ),
            )
            return None
        if appointment.hold_expires_at is None or appointment.fee_paise is None:
            raise ValueError("a held appointment has its hold expiry and its fee")
        if decision.gateway_account_id is None:
            raise ValueError("a hold names its gateway account")
        key = f"opd_pay_to_confirm:{appointment.id}"
        session.add(
            SlotHold(
                branch_id=appointment.branch_id,
                doctor_id=appointment.doctor_id,
                start_time=appointment.start_time,
                end_time=appointment.end_time,
                kind="payment",
                appointment_id=appointment.id,
                expires_at=appointment.hold_expires_at,
                idempotency_key=key,
            )
        )
        intent = PaymentIntent(
            id=uuid.uuid7(),
            gateway_account_id=decision.gateway_account_id,
            purpose="opd_pay_to_confirm",
            appointment_id=appointment.id,
            patient_id=appointment.patient_id,
            account_holder_id=appointment.booked_by_account_holder_id,
            amount_paise=appointment.fee_paise,
            channel="payment_link",
            expires_at=appointment.hold_expires_at,
            idempotency_key=key,
            request_hash=request_hash(
                {"appointment_id": appointment.id, "amount_paise": appointment.fee_paise, "purpose": "opd"}
            ),
        )
        session.add(intent)
        await session.flush()
        self._audit.write(session, intent_created(intent, "booking"))
        return HeldPayment(intent.id, intent.amount_paise, intent.expires_at)

    async def send_link(self, ctx: TenantContext, payment: HeldPayment) -> bool:
        """After the booking committed: False when no link could be made, so the hold was released."""
        if self._links is None:
            raise RuntimeError("this app holds slots for payment without sending payment links")
        return await self._links.send_link(ctx, payment.intent_id) is not None


def request_hash(body: dict[str, object]) -> bytes:
    return hashlib.sha256(json.dumps(body, sort_keys=True, default=str).encode()).digest()


def intent_created(intent: PaymentIntent, source: str) -> AuditEntry:
    """`payment.intent_create` (E19-S02-AC7): ids, the amount in paise and the purpose only."""
    return AuditEntry(
        action="payment.intent_create",
        entity_type="payment_intent",
        entity_id=str(intent.id),
        patient_id=intent.patient_id,
        args={
            "intent_id": str(intent.id),
            "appointment_id": str(intent.appointment_id) if intent.appointment_id else None,
            "amount_paise": intent.amount_paise,
            "purpose": intent.purpose,
            "source": source,
        },
    )


async def held_payment(session: AsyncSession, appointment_id: uuid.UUID) -> HeldPayment | None:
    """The open pay-to-confirm intent of an appointment, for a replayed booking."""
    row = await session.scalar(
        select(PaymentIntent).where(
            PaymentIntent.appointment_id == appointment_id,
            PaymentIntent.purpose == "opd_pay_to_confirm",
            PaymentIntent.status.in_(("created", "link_sent")),
        )
    )
    return None if row is None else HeldPayment(row.id, row.amount_paise, row.expires_at)
