"""One Confirm books several family members' visits (E06-S04-AC2, AC3): each in its own transaction, so a slot
taken before the tap refuses that visit alone with fresh slots, and limits count per person."""

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from clinic.db.models import Appointment
from clinic.scheduling.app.availability import EarliestQuery
from clinic.scheduling.app.booking import BookingRequest

from .chain import MONDAY, at, build_chain, scheduling

Factory = async_sessionmaker[AsyncSession]


async def test_a_taken_slot_refuses_only_its_visit_and_limits_count_per_person(
    session_factory: Factory,
) -> None:
    chain = await build_chain(session_factory, patients=3)
    booking = scheduling(session_factory).booking
    search = EarliestQuery(department_id=chain.ortho, per_branch=3)
    rohan, asha, stranger = chain.patients

    def visit(person: uuid.UUID, hour: int, minute: int = 0) -> BookingRequest:
        return BookingRequest(
            person,
            chain.rao,
            chain.whitefield,
            at(MONDAY, hour, minute),
            channel="contact_centre",
            search=search,
        )

    # Someone else takes 09:00 while the caregiver reads the summary.
    await booking.book(visit(stranger, 9))
    outcomes = await booking.book_staged([visit(rohan, 9), visit(asha, 9, 30), visit(asha, 10)])

    taken, booked, limited = outcomes
    assert taken.booked is None
    assert taken.refusal is not None
    assert taken.refusal.code == "SLOT_TAKEN"
    assert len(taken.refusal.extensions["alternatives"]) == 3
    assert booked.booked is not None
    assert booked.refusal is None
    # Asha's second visit with the same doctor that day meets her own limit, not Rohan's.
    assert limited.refusal is not None
    assert (limited.refusal.code, limited.refusal.extensions) == (
        "LIMIT_REACHED",
        {"reason": "same_doctor_same_day"},
    )
    async with session_factory() as session:
        kept = (await session.scalars(select(Appointment.patient_id).order_by(Appointment.start_time))).all()
    assert kept == [stranger, asha]
