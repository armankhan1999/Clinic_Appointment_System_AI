"""How an open payment intent ends unpaid, for the intent service, the payments processor and the
appointment changes that take a visit away (cancel, reschedule). It imports no service, so scheduling code may
call it inside its own transaction."""

import secrets
import uuid
from typing import Final, Literal

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from clinic.compliance.infra.audit_log import SqlAuditWriter
from clinic.db.models import Appointment
from clinic.payments.domain.state_machine import OPEN_INTENT
from clinic.payments.infra.models import PaymentEvent, PaymentIntent
from clinic.scheduling.infra.models import SlotHold
from clinic.shared.ports import AuditEntry, AuditWriter

# Its rows carry no before or after state, so the hash key is never used.
_STATELESS_AUDIT: Final = SqlAuditWriter(secrets.token_bytes(32))


async def end_open_intents(session: AsyncSession, appointment_id: uuid.UUID, *, actor: str) -> int:
    """In the transaction that cancels or reschedules an appointment, with the appointment already locked:
    its open payment requests end, and their links are marked to be cancelled at the gateway (the retry job
    asks after this commits), so nobody can pay for a visit that is gone. How many ended."""
    rows = list(
        await session.scalars(
            select(PaymentIntent)
            .where(PaymentIntent.appointment_id == appointment_id, PaymentIntent.status.in_(OPEN_INTENT))
            .with_for_update()
        )
    )
    for row in rows:
        await end_intent(session, row, "cancelled", _STATELESS_AUDIT, actor=actor, link_to_cancel=True)
    return len(rows)


async def end_intent(
    session: AsyncSession,
    row: PaymentIntent,
    status: Literal["expired", "cancelled", "failed"],
    audit: AuditWriter,
    *,
    actor: str,
    link_to_cancel: bool = False,
) -> None:
    """An open intent ends unpaid: a pay-to-confirm appointment's hold is released and its slot freed. With
    `link_to_cancel`, its link is marked as still to be cancelled at the gateway, in this transaction. The
    caller holds the appointment's lock, then the intent's (`lock_intent`)."""
    old = row.status
    row.status = status
    row.version += 1
    if link_to_cancel:
        # Also without a link id: its creation may be in flight, or timed out after the gateway made it.
        await mark_cancel_pending(session, row)
    session.add(
        PaymentEvent(
            payment_intent_id=row.id,
            source="api_response",
            event_type=f"intent.{status}",
            old_status=old,
            new_status=status,
            occurred_at=await session.scalar(select(func.now())),
        )
    )
    if row.purpose == "opd_pay_to_confirm" and row.appointment_id is not None:
        await session.execute(
            update(Appointment)
            .where(Appointment.id == row.appointment_id, Appointment.status == "pending_payment")
            .values(status="hold_expired", hold_expires_at=None)
        )
        await session.execute(
            update(SlotHold)
            .where(SlotHold.appointment_id == row.appointment_id, SlotHold.status == "active")
            .values(
                status="expired" if status == "expired" else "released",
                release_reason="expired" if status == "expired" else "payment_failed",
            )
        )
    await session.flush()
    audit.write(
        session,
        AuditEntry(
            action="payment.state_change",
            entity_type="payment_intent",
            entity_id=str(row.id),
            patient_id=row.patient_id,
            args={"intent_id": str(row.id), "from": old, "to": status, "actor": actor},
        ),
    )


async def mark_cancel_pending(session: AsyncSession, row: PaymentIntent) -> bool:
    """Mark the intent's link as still to be cancelled at the gateway; True when it was not marked yet."""
    if row.link_cancel_pending_since is not None:
        return False
    row.link_cancel_pending_since = await session.scalar(select(func.now()))
    await session.flush()
    return True
