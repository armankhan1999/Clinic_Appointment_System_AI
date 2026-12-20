"""E01-S08-T02: the earliest free slots per branch, in the neutral order, within the caller's scope
(E01-S08-AC1, AC3, AC5; E01-S04-AC3)."""

from datetime import date

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from clinic.db.models import DoctorLeave
from clinic.org.infra.models import FeeSchedule
from clinic.scheduling.app.availability import EarliestQuery, EarliestResult
from clinic.shared.geo import GeoPoint

from .chain import MONDAY, TUESDAY, at, build_chain, scheduling

KORAMANGALA_AREA = GeoPoint(12.9352, 77.6245)
Factory = async_sessionmaker[AsyncSession]


def summary(result: EarliestResult) -> list[tuple[str, bool, list[str]]]:
    return [
        (
            branch.branch_name,
            branch.unconfirmed,
            [f"{slot.doctor_name} {slot.start:%a %H:%M}" for slot in branch.slots],
        )
        for branch in result.branches
    ]


async def test_ac1_ac3_earliest_per_branch_in_the_neutral_order_and_fees_change_nothing(
    session_factory: Factory,
) -> None:
    chain = await build_chain(session_factory)
    services = scheduling(session_factory)
    query = EarliestQuery(department_id=chain.ortho, days=7, near=KORAMANGALA_AREA, per_branch=2)

    first = await services.availability.earliest(query)

    # Indiranagar's HIS copy is an hour old: its slot is listed first by time but unconfirmed (AC3). At 09:00
    # Koramangala is nearer the caller's area than Whitefield, so it comes before it (AC1). Hebbal has no
    # Orthopaedics and is absent; the times are 08:00 and 09:00 India time, that is 02:30 and 03:30 UTC.
    assert summary(first) == [
        ("Indiranagar", True, ["Dr. Meera Iyer Mon 02:30"]),
        ("Koramangala", False, ["Dr. Arjun Mehta Mon 03:30", "Dr. Arjun Mehta Mon 04:00"]),
        ("Whitefield", False, ["Dr. Kavya Rao Mon 03:30", "Dr. Kavya Rao Mon 04:00"]),
    ]
    assert [slot.bookable for slot in first.slots] == [False, True, True, True, True]
    assert first.order_rule == "time_distance_language"
    kor, wf = first.branches[1], first.branches[2]
    assert kor.distance_km == pytest.approx(0, abs=0.1)
    assert wf.distance_km == pytest.approx(14, abs=1)

    # A much cheaper Whitefield and a dearer Koramangala change nothing (AC1: fees are no input).
    async with session_factory() as session:
        session.add_all(
            [
                FeeSchedule(
                    branch_id=chain.whitefield,
                    visit_type="new",
                    fee_paise=100,
                    effective_from=date(2031, 1, 1),
                ),
                FeeSchedule(
                    branch_id=chain.koramangala,
                    visit_type="new",
                    fee_paise=500_000,
                    effective_from=date(2031, 1, 1),
                ),
            ]
        )
        await session.commit()
    assert summary(await services.availability.earliest(query)) == summary(first)


async def test_ac1_language_breaks_a_tie_and_ac5_scope_limits_the_branches(session_factory: Factory) -> None:
    chain = await build_chain(session_factory, his_synced_minutes_ago=1)
    services = scheduling(session_factory)

    kannada = await services.availability.earliest(
        EarliestQuery(department_id=chain.ortho, language="kn", per_branch=1)
    )
    # No area: distance ties, so the Kannada speaker's 09:00 comes before the Hindi speaker's. The HIS copy
    # is a minute old, so Indiranagar is confirmed and bookable.
    assert summary(kannada) == [
        ("Indiranagar", False, ["Dr. Meera Iyer Mon 02:30"]),
        ("Whitefield", False, ["Dr. Kavya Rao Mon 03:30"]),
        ("Koramangala", False, ["Dr. Arjun Mehta Mon 03:30"]),
    ]

    scoped = await services.availability.earliest(
        EarliestQuery(
            department_id=chain.ortho,
            branch_ids=frozenset({chain.whitefield, chain.koramangala}),
            per_branch=1,
        )
    )
    assert {branch.branch_id for branch in scoped.branches} == {chain.whitefield, chain.koramangala}


async def test_e01_s04_ac3_leave_without_a_branch_hides_the_doctor_at_every_branch(
    session_factory: Factory,
) -> None:
    chain = await build_chain(session_factory)
    services = scheduling(session_factory)
    before = await services.availability.doctor_slots(chain.rao, days=7)
    assert {(slot.branch_id, slot.start) for slot in before} >= {
        (chain.whitefield, at(MONDAY, 9)),
        (chain.koramangala, at(TUESDAY, 9)),
    }

    async with session_factory() as session:
        session.add_all(
            [
                DoctorLeave(doctor_id=chain.rao, leave_date=MONDAY),
                DoctorLeave(doctor_id=chain.rao, leave_date=TUESDAY),
            ]
        )
        await session.commit()

    assert await services.availability.doctor_slots(chain.rao, days=7) == []
    nearest = await services.availability.next_free([chain.rao, chain.mehta], days=7, audience="staff")
    assert set(nearest) == {chain.mehta}
    assert nearest[chain.mehta].start == at(MONDAY, 9)
