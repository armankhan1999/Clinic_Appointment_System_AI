"""E01-S08-T03: a slot chosen from the search is re-checked in the booking transaction, and a lost race
answers SLOT_TAKEN with the next three slots of the same search (E01-S08-AC4, E01-S08-AC3)."""

import asyncio

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from clinic.db.models import Appointment, AuditLog, OutboxEvent
from clinic.scheduling.app.availability import EarliestQuery
from clinic.scheduling.app.booking import Booked, BookingRequest
from clinic.scheduling.domain.errors import (
    HisUnavailableError,
    LimitReachedError,
    SlotTaken,
    SlotUnavailableError,
)

from .chain import MONDAY, at, build_chain, scheduling

Factory = async_sessionmaker[AsyncSession]


async def test_ac4_two_bookings_race_for_one_slot_and_the_loser_gets_three_options(
    session_factory: Factory,
) -> None:
    chain = await build_chain(session_factory)
    services = scheduling(session_factory)
    search = EarliestQuery(department_id=chain.ortho, per_branch=3)

    def request(patient: int) -> BookingRequest:
        return BookingRequest(
            patient_id=chain.patients[patient],
            doctor_id=chain.rao,
            branch_id=chain.whitefield,
            start=at(MONDAY, 9),
            channel="contact_centre",
            search=search,
        )

    outcomes = await asyncio.gather(
        services.booking.book(request(0)), services.booking.book(request(1)), return_exceptions=True
    )

    booked = [outcome for outcome in outcomes if isinstance(outcome, Booked)]
    taken = [outcome for outcome in outcomes if isinstance(outcome, SlotTaken)]
    assert len(booked) == 1, outcomes
    assert len(taken) == 1, outcomes
    alternatives = taken[0].extensions["alternatives"]
    # The next three bookable slots of the same search: Indiranagar's unconfirmed HIS slot is never offered,
    # and at 09:30 the two doctors tie on every rule, so their ids keep the order stable.
    assert [(a["doctor_id"], a["start"]) for a in alternatives] == [
        (str(chain.mehta), "2031-03-17T03:30:00Z"),
        (str(chain.rao), "2031-03-17T04:00:00Z"),
        (str(chain.mehta), "2031-03-17T04:00:00Z"),
    ]
    winner = booked[0]
    assert (winner.slot.branch_name, winner.reference[:4], winner.status) == ("Whitefield", "APT-", "booked")
    assert winner.fee_paise is None  # this hospital has no fee rows

    async with session_factory() as session:
        rows = (
            (await session.execute(select(Appointment).where(Appointment.doctor_id == chain.rao)))
            .scalars()
            .all()
        )
        assert [
            (row.start_time, row.branch_id, row.department_id, row.source, row.booking_channel)
            for row in rows
        ] == [(at(MONDAY, 9), chain.whitefield, chain.ortho, "contact_centre", "contact_centre")]
        events = await session.scalar(
            select(func.count())
            .select_from(OutboxEvent)
            .where(OutboxEvent.event_type == "appointment.booked")
        )
        audit = (
            (await session.execute(select(AuditLog).where(AuditLog.action == "appointment.book")))
            .scalars()
            .all()
        )
    assert events == 1
    assert [(row.entity_type, row.entity_id, row.branch_id) for row in audit] == [
        ("appointment", str(rows[0].id), chain.whitefield)
    ]
    assert len(audit[0].after_hash or b"") == 32


async def test_ac3_unconfirmed_slots_off_grid_times_and_limits_are_refused(session_factory: Factory) -> None:
    chain = await build_chain(session_factory)
    booking = scheduling(session_factory).booking
    person = chain.patients[0]

    with pytest.raises(HisUnavailableError):
        await booking.book(
            BookingRequest(person, chain.iyer, chain.indiranagar, at(MONDAY, 8), channel="desk")
        )
    with pytest.raises(SlotUnavailableError):  # 09:10 is not on the 30-minute grid
        await booking.book(
            BookingRequest(person, chain.rao, chain.whitefield, at(MONDAY, 9, 10), channel="desk")
        )
    with pytest.raises(SlotUnavailableError):  # outside the caller's reach
        await booking.book(
            BookingRequest(
                person,
                chain.rao,
                chain.whitefield,
                at(MONDAY, 9),
                channel="desk",
                branch_ids=frozenset({chain.koramangala}),
            )
        )

    first = await booking.book(
        BookingRequest(person, chain.rao, chain.whitefield, at(MONDAY, 9), channel="desk")
    )
    assert first.slot.start == at(MONDAY, 9)
    with pytest.raises(LimitReachedError) as refused:  # one booking per doctor per day (Phase 1 default)
        await booking.book(
            BookingRequest(person, chain.rao, chain.whitefield, at(MONDAY, 9, 30), channel="desk")
        )
    assert refused.value.extensions == {"reason": "same_doctor_same_day"}
    with pytest.raises(SlotTaken) as taken:  # the booked slot is busy: no constraint race needed
        await booking.book(
            BookingRequest(chain.patients[1], chain.rao, chain.whitefield, at(MONDAY, 9), channel="desk")
        )
    assert len(taken.value.extensions["alternatives"]) == 3
