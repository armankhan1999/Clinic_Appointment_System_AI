"""E19-S02-T04 (E19-S02-AC3): a patient's booking in a department that takes payment first holds the slot,
and its payment link is made after the booking commits. When the gateway does not answer three times the hold
is released at once, so the slot is free again and nothing is left to pay."""

from dataclasses import dataclass
from datetime import date

from sqlalchemy import select, update

from clinic.compliance.infra.audit_log import SqlAuditWriter
from clinic.db.models import Appointment, Patient
from clinic.org.app.fee_master import FeeMaster
from clinic.org.infra.models import BranchDepartment, FeeSchedule
from clinic.payments.contracts import PaymentHolds
from clinic.payments.infra.models import PaymentIntent
from clinic.scheduling.api.deps import build_scheduling
from clinic.scheduling.app.booking import Booking, BookingRequest
from clinic.scheduling.contracts import last_completed_visit
from clinic.scheduling.infra.models import SlotHold
from clinic.services.clinic_settings import ClinicSettingsService

from ..scheduling.chain import MONDAY, NOW, at, queue_plan
from .test_payment_safety import AUDIT_KEY, FEE, Desk, Factory, open_desk


@dataclass(frozen=True)
class PayFirst:
    desk: Desk
    booking: Booking
    request: BookingRequest  # another patient's 08:30 with the same doctor, from the patient app


async def _pay_first(sessions: Factory) -> PayFirst:
    """The desk's Cardiology visit keeps 08:00; Hebbal's Cardiology now takes payment first, at the fee
    master's price."""
    desk = await open_desk(sessions)
    async with sessions() as session:
        visit = await session.get(Appointment, desk.appointment_id)
        assert visit is not None
        other = await session.scalar(select(Patient.id).where(Patient.id != visit.patient_id))
        assert other is not None
        session.add(
            FeeSchedule(
                department_id=visit.department_id,
                visit_type="new",
                fee_paise=FEE,
                effective_from=date(2031, 1, 1),
            )
        )
        await session.execute(
            update(BranchDepartment)
            .where(
                BranchDepartment.branch_id == visit.branch_id,
                BranchDepartment.department_id == visit.department_id,
            )
            .values(pay_to_confirm=True, payment_hold_minutes=15)
        )
        await session.commit()
    services = build_scheduling(
        sessions,
        ClinicSettingsService(sessions),
        FeeMaster(last_visit=last_completed_visit),
        SqlAuditWriter(AUDIT_KEY),
        entitlements=queue_plan(),
        clock=lambda: NOW,
        payments=PaymentHolds(desk.runner, SqlAuditWriter(AUDIT_KEY), desk.intents()),
    )
    request = BookingRequest(other, visit.doctor_id, visit.branch_id, at(MONDAY, 8, 30), channel="web")
    return PayFirst(desk, services.booking, request)


async def test_the_booking_holds_the_slot_and_the_link_is_sent_after_it_commits(
    session_factory: Factory,
) -> None:
    pay = await _pay_first(session_factory)

    booked = await pay.booking.book(pay.request)

    assert booked.status == "pending_payment"
    assert booked.payment is not None
    assert booked.payment.amount_paise == FEE  # the fee master's price, never the client's
    assert pay.desk.gateway.calls.count("create_link") == 1
    async with session_factory() as session:
        intent = await session.get(PaymentIntent, booked.payment.intent_id)
        hold = await session.scalar(select(SlotHold).where(SlotHold.appointment_id == booked.appointment_id))
    assert intent is not None
    assert hold is not None
    assert (intent.status, intent.provider_link_id is not None) == ("link_sent", True)
    assert (hold.kind, hold.status, hold.expires_at) == ("payment", "active", intent.expires_at)


async def test_a_link_the_gateway_never_makes_releases_the_hold_and_frees_the_slot(
    session_factory: Factory,
) -> None:
    pay = await _pay_first(session_factory)
    pay.desk.gateway.failing.add("create_link")

    booked = await pay.booking.book(pay.request)

    assert (booked.status, booked.payment) == ("hold_expired", None)
    assert pay.desk.gateway.calls.count("create_link") == 3  # the same reference each time
    async with session_factory() as session:
        status = await session.scalar(
            select(Appointment.status).where(Appointment.id == booked.appointment_id)
        )
        hold = await session.scalar(
            select(SlotHold.status).where(SlotHold.appointment_id == booked.appointment_id)
        )
        intent = await session.scalar(
            select(PaymentIntent.status).where(PaymentIntent.appointment_id == booked.appointment_id)
        )
    assert (status, hold, intent) == ("hold_expired", "released", "failed")
    pay.desk.gateway.failing.clear()
    again = await pay.booking.book(pay.request)  # the slot is free again, for this patient or anyone
    assert again.status == "pending_payment"
