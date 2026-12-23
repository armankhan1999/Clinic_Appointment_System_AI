"""What other contexts may use of scheduling (backend LLD 6.1, 6.9).

The assistant, the patient app and the staff screens find and book slots through `Availability` and `Booking`
only; none of them queries slots itself.
"""

from datetime import datetime
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from clinic.db.models import Appointment
from clinic.scheduling.app.availability import (
    Availability,
    BranchOffers,
    EarliestQuery,
    EarliestResult,
    SlotOffer,
)
from clinic.scheduling.app.booking import Booked, Booking, BookingChannel, BookingRequest
from clinic.scheduling.app.queue import IdentifiersRequired, TokenView, check_in_booked
from clinic.scheduling.app.queue_desk import QueuePaused, his_consult_started
from clinic.scheduling.domain.errors import (
    HisUnavailableError,
    LimitReachedError,
    SlotTaken,
    SlotUnavailableError,
)
from clinic.scheduling.domain.ranking import ORDER_RULE

__all__ = [
    "ORDER_RULE",
    "Availability",
    "Booked",
    "Booking",
    "BookingChannel",
    "BookingRequest",
    "BranchOffers",
    "EarliestQuery",
    "EarliestResult",
    "HisUnavailableError",
    "IdentifiersRequired",
    "LimitReachedError",
    "QueuePaused",
    "SlotOffer",
    "SlotTaken",
    "SlotUnavailableError",
    "TokenView",
    "check_in_booked",
    "his_consult_started",
    "last_completed_visit",
]


async def last_completed_visit(
    session: AsyncSession, *, person_id: UUID, doctor_id: UUID, before: datetime
) -> datetime | None:
    """When the person's last completed visit with the doctor began, for the free follow-up rule
    (E09-S02-AC4). Served by ix_appointments_tenant_outcome (tenant_id, status, start_time)."""
    return await session.scalar(
        select(func.max(Appointment.start_time)).where(
            Appointment.patient_id == person_id,
            Appointment.doctor_id == doctor_id,
            Appointment.status == "completed",
            Appointment.start_time < before,
        )
    )
