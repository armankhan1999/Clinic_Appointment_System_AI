"""E09-S02-T03: every booking stores the fee version that applies on the visit date (E09-S02-AC3, AC5), and a
follow-up inside the free window is booked at 0 paise while day 8 is charged (E09-S02-AC4)."""

from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from clinic.db.models import Appointment
from clinic.org.infra.models import FeeSchedule
from clinic.scheduling.app.booking import BookingRequest

from .chain import MONDAY, TUESDAY, at, build_chain, scheduling

Factory = async_sessionmaker[AsyncSession]


async def test_ac3_a_booking_today_for_after_a_price_change_stores_the_new_version(
    session_factory: Factory,
) -> None:
    chain = await build_chain(session_factory)
    old = FeeSchedule(
        department_id=chain.ortho,
        visit_type="new",
        fee_paise=80_000,
        effective_from=date(2031, 1, 1),
        effective_to=TUESDAY,  # the first day the old price no longer holds
    )
    new = FeeSchedule(department_id=chain.ortho, visit_type="new", fee_paise=100_000, effective_from=TUESDAY)
    async with session_factory() as session:
        session.add_all([old, new])
        await session.commit()
    booking = scheduling(session_factory).booking

    monday = await booking.book(
        BookingRequest(chain.patients[0], chain.rao, chain.whitefield, at(MONDAY, 9), channel="desk")
    )
    tuesday = await booking.book(
        BookingRequest(chain.patients[1], chain.rao, chain.koramangala, at(TUESDAY, 9), channel="desk")
    )

    assert (monday.fee_schedule_id, monday.fee_paise, monday.currency) == (old.id, 80_000, "INR")
    assert (tuesday.fee_schedule_id, tuesday.fee_paise) == (new.id, 100_000)
    async with session_factory() as session:
        rows = await session.execute(select(Appointment.id, Appointment.fee_schedule_id))
        stored = dict(rows.all())
    assert stored == {monday.appointment_id: old.id, tuesday.appointment_id: new.id}


async def test_ac4_a_follow_up_is_free_on_day_7_and_charged_on_day_8(session_factory: Factory) -> None:
    chain = await build_chain(session_factory)
    last_visit = at(MONDAY - timedelta(days=7), 9)  # Monday 10 March, completed
    follow_up = FeeSchedule(
        doctor_id=chain.rao,
        visit_type="follow_up",
        fee_paise=50_000,
        follow_up_window_days=7,
        effective_from=date(2031, 1, 1),
    )
    async with session_factory() as session:
        session.add(follow_up)
        session.add_all(
            [
                Appointment(
                    patient_id=person,
                    doctor_id=chain.rao,
                    branch_id=chain.whitefield,
                    start_time=last_visit,
                    end_time=last_visit + timedelta(minutes=30),
                    status="completed",
                    source="staff",
                )
                for person in chain.patients
            ]
        )
        await session.commit()
    booking = scheduling(session_factory).booking

    day_7 = await booking.book(
        BookingRequest(
            chain.patients[0],
            chain.rao,
            chain.whitefield,
            at(MONDAY, 9),
            channel="desk",
            visit_type="follow_up",
        )
    )
    day_8 = await booking.book(
        BookingRequest(
            chain.patients[1],
            chain.rao,
            chain.koramangala,
            at(TUESDAY, 9),
            channel="desk",
            visit_type="follow_up",
        )
    )

    assert (day_7.fee_schedule_id, day_7.fee_paise) == (follow_up.id, 0)
    assert (day_8.fee_schedule_id, day_8.fee_paise) == (follow_up.id, 50_000)
