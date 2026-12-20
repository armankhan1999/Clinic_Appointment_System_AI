"""Tenant revisions 0017 and 0018: one booking per slot, whatever its status, and no booking on a slot held
for a waitlisted patient (data LLD 3.6, 4.7; E14-S04, E19-S02).

The booking attempts run as the app role, two transactions at a time. All data is synthetic.
"""

import asyncio
import subprocess
import uuid
from collections import Counter
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from clinic.config import Settings
from clinic.services.booking import DOUBLE_BOOKING_CONSTRAINTS, constraint_name
from clinic.shared.tenancy import TENANT_1_ID, TENANT_1_MAIN_BRANCH_ID

from .conftest import run_alembic
from .test_tenant_foundation import reset_engines, schema_tx

START = datetime(2031, 1, 6, 4, 0, tzinfo=UTC)
QUARTER = timedelta(minutes=15)
DOCTOR, PATIENT, STAFF = (uuid.UUID(f"0190a5f2-0000-7000-8000-0000000002{n:02d}") for n in range(3))
PARENTS = (
    "insert into doctors (id, name, specialty) values (:doctor, 'Dr. Iyer', 'General Physician')",
    "insert into patients (id, telegram_user_id, phone, full_name, consent_at, consent_source, "
    "registered_via) values (:patient, 7001, '+919900000001', 'Asha Verma', now(), 'telegram', 'bot')",
    "insert into staff_users (id, email, display_name) values (:staff, 'lead@hospital.example', 'Lead')",
)
BOOK = text(
    "insert into appointments (patient_id, doctor_id, branch_id, start_time, end_time, source) "
    "values (:patient, :doctor, :branch, :start, :end, 'bot')"
)
BOOK_AS = text(
    "insert into appointments (patient_id, doctor_id, branch_id, start_time, end_time, source, status, "
    "hold_expires_at, cancelled_at, cancelled_by_kind, is_overbook, overbook_approved_by, overbook_reason) "
    "values (:patient, :doctor, :branch, :start, :end, 'web', cast(:status as text), "
    "case when :status = 'pending_payment' then now() + interval '15 minutes' end, "
    "case when :status = 'cancelled' then now() end, case when :status = 'cancelled' then 'patient' end, "
    ":overbook, case when :overbook then cast(:staff as uuid) end, case when :overbook then 'emergency' end)"
)
SECOND_BRANCH = text(
    "insert into branches (id, code, name, kind, address, city, state_code, pincode, phone) "
    "values (:x, 'north', 'North', 'clinic', '12 MG Road', 'Pune', 'MH', '411001', '+912000000001')"
)
HOLD = text(
    "insert into slot_holds (branch_id, doctor_id, start_time, end_time, kind, expires_at, idempotency_key) "
    "values (:branch, :doctor, :start, :end, :kind, now() + interval '15 minutes', "
    "cast(gen_random_uuid() as text))"
)


def slot(start: datetime = START, **more: Any) -> dict[str, Any]:
    return {
        "patient": PATIENT, "doctor": DOCTOR, "branch": TENANT_1_MAIN_BRANCH_ID, "staff": STAFF,
        "start": start, "end": start + QUARTER, **more,
    }  # fmt: skip


@pytest.fixture
async def clinic(settings: Settings, clean_db: None, test_engine: AsyncEngine) -> None:
    async with schema_tx(test_engine, settings.db_test_schema, TENANT_1_ID) as conn:
        for statement in PARENTS:
            clause = text(statement)
            names = clause.compile().params
            await conn.execute(clause, {name: value for name, value in slot().items() if name in names})


async def run(conn: AsyncConnection, statement: Any, parameters: dict[str, Any]) -> None:
    names = statement.compile().params
    await conn.execute(statement, {name: value for name, value in parameters.items() if name in names})


async def attempt(engine: AsyncEngine, schema: str, statement: Any, parameters: dict[str, Any]) -> str | None:
    """None when the transaction committed, else the name of the constraint that refused it."""
    try:
        async with schema_tx(engine, schema, TENANT_1_ID) as conn:
            await run(conn, statement, parameters)
    except IntegrityError as exc:
        return constraint_name(exc) or "unnamed"
    return None


async def book_twice_until(
    done: asyncio.Event, engine: AsyncEngine, schema: str, first: datetime
) -> Counter[str]:
    """Two transactions per slot, slot after slot, until `done`: exactly one of each pair may commit."""
    refused_by: Counter[str] = Counter()
    start = first
    while not done.is_set():
        pair = await asyncio.gather(*(attempt(engine, schema, BOOK, slot(start)) for _ in range(2)))
        refusals = [name for name in pair if name is not None]
        assert len(refusals) == 1, f"pair {sum(refused_by.values()) + 1}: {pair}"
        refused_by[refusals[0]] += 1
        start += QUARTER
    return refused_by


async def swap_while_booking(
    settings: Settings, engine: AsyncEngine, command: tuple[str, str], first: datetime
) -> Counter[str]:
    done = asyncio.Event()
    async with asyncio.TaskGroup() as group:
        bookings = group.create_task(book_twice_until(done, engine, settings.db_test_schema, first))
        try:
            await asyncio.to_thread(run_alembic, settings, *command)
            await asyncio.sleep(1)  # some pairs under the finished schema as well
        finally:
            done.set()
    return bookings.result()


async def test_no_slot_is_booked_twice_before_during_and_after_the_guard_is_swapped(
    settings: Settings, clinic: None, migrator_engine: AsyncEngine, test_engine: AsyncEngine
) -> None:
    schema = settings.db_test_schema
    try:
        run_alembic(settings, "downgrade", "0017")
        await reset_engines(migrator_engine, test_engine)
        up = await swap_while_booking(settings, test_engine, ("upgrade", "0018"), START)
        down = await swap_while_booking(
            settings, test_engine, ("downgrade", "0017"), START + timedelta(days=300)
        )
    finally:
        run_alembic(settings, "upgrade", "head")
        await reset_engines(migrator_engine, test_engine)

    assert {*up, *down} <= DOUBLE_BOOKING_CONSTRAINTS
    # Both guards refused bookings in each run, so the pairs did span the swap.
    old, new = {"ux_appt_doctor_start_booked", "ex_appt_no_overlap"}, {"ux_appointments_slot_active"}
    for refused_by in (up, down):
        assert refused_by.keys() & old, refused_by
        assert refused_by.keys() & new, refused_by
    async with schema_tx(test_engine, schema, TENANT_1_ID) as conn:
        booked = await conn.execute(
            text("select count(*), count(distinct start_time) from appointments where status = 'booked'")
        )
    total, distinct = booked.one()
    assert total == distinct == up.total() + down.total()


async def test_every_status_that_holds_a_slot_blocks_it_and_the_others_do_not(
    settings: Settings, clinic: None, test_engine: AsyncEngine
) -> None:
    schema = settings.db_test_schema
    start = START
    for status in ("pending_payment", "pending_his", "booked", "booked_pay_at_counter"):
        assert await attempt(test_engine, schema, BOOK_AS, slot(start, status=status, overbook=False)) is None
        refused = await attempt(test_engine, schema, BOOK, slot(start))
        assert refused == "ux_appointments_slot_active", status
        overlap = await attempt(test_engine, schema, BOOK, slot(start + timedelta(minutes=5)))
        assert overlap == "ex_appointments_no_overlap", status
        overbooked = slot(start, status="booked", overbook=True)
        assert await attempt(test_engine, schema, BOOK_AS, overbooked) is None, status
        start += QUARTER
    for status in ("completed", "no_show", "cancelled", "hold_expired", "his_rejected"):
        assert await attempt(test_engine, schema, BOOK_AS, slot(start, status=status, overbook=False)) is None
        assert await attempt(test_engine, schema, BOOK, slot(start)) is None, status
        start += QUARTER


async def test_one_doctor_cannot_be_booked_at_two_branches_at_once(
    settings: Settings, clinic: None, test_engine: AsyncEngine
) -> None:
    """E01-S04-AC7 (CTL-24): the guard keys on the doctor, not the branch, so two bookings racing for the same
    time at two branches cannot both commit, and an overlapping time at the other branch is refused too."""
    schema = settings.db_test_schema
    other = uuid.UUID("0190a5f2-0000-7000-8000-000000000299")
    async with schema_tx(test_engine, schema, TENANT_1_ID) as conn:
        await conn.execute(SECOND_BRANCH, {"x": other})
    pair = await asyncio.gather(
        attempt(test_engine, schema, BOOK, slot()), attempt(test_engine, schema, BOOK, slot(branch=other))
    )
    assert pair.count(None) == 1, pair
    assert {name for name in pair if name is not None} <= set(DOUBLE_BOOKING_CONSTRAINTS), pair
    overlap = await attempt(test_engine, schema, BOOK, slot(START + timedelta(minutes=5), branch=other))
    assert overlap == "ex_appointments_no_overlap"


async def test_a_slot_goes_to_the_waitlist_or_to_a_booking_never_to_both(
    settings: Settings, clinic: None, test_engine: AsyncEngine
) -> None:
    schema = settings.db_test_schema
    winners: Counter[str] = Counter()
    for number in range(8):
        # The hold starts five minutes before the booking: the two overlap without being equal.
        taken = slot(START + number * 4 * QUARTER)
        held = slot(taken["start"] - timedelta(minutes=5), kind="waitlist")
        calls = [
            attempt(test_engine, schema, BOOK, taken),
            attempt(test_engine, schema, HOLD, held),
        ]
        booking, hold = await asyncio.gather(*(calls if number % 2 else reversed(calls)))
        if not number % 2:
            booking, hold = hold, booking
        assert (booking, hold) in {("appointments_slot_guard", None), (None, "slot_holds_guard")}
        winners["booking" if booking is None else "hold"] += 1
    assert winners.total() == 8
    assert "appointments_slot_guard" in DOUBLE_BOOKING_CONSTRAINTS


async def test_the_guard_follows_updates_and_lets_a_converted_hold_book(
    settings: Settings, clinic: None, test_engine: AsyncEngine
) -> None:
    schema = settings.db_test_schema
    free, held = slot(START), slot(START + 4 * QUARTER, kind="waitlist")
    assert await attempt(test_engine, schema, BOOK, free) is None
    assert await attempt(test_engine, schema, HOLD, held) is None
    move = text("update appointments set start_time = :start, end_time = :end")
    assert await attempt(test_engine, schema, move, held) == "appointments_slot_guard"
    move_hold = text("update slot_holds set start_time = :start, end_time = :end")
    assert await attempt(test_engine, schema, move_hold, free) == "slot_holds_guard"
    # An overbook hold sits beside the roster, outside the guard.
    assert await attempt(test_engine, schema, HOLD, {**free, "kind": "overbook"}) is None
    async with schema_tx(test_engine, schema, TENANT_1_ID) as conn:
        await conn.execute(text("update slot_holds set status = 'converted' where kind = 'waitlist'"))
        await run(conn, BOOK, held)


async def test_a_stricter_isolation_level_is_refused(
    settings: Settings, clinic: None, test_engine: AsyncEngine
) -> None:
    """There the check would read a snapshot older than the lock and let a double booking through."""
    async with test_engine.connect() as raw:
        conn = await raw.execution_options(isolation_level="REPEATABLE READ")
        async with conn.begin():
            await conn.execute(
                text(
                    "select set_config('search_path', :schema, true), "
                    "set_config('app.tenant_id', :tenant, true)"
                ),
                {"schema": settings.db_test_schema, "tenant": str(TENANT_1_ID)},
            )
            with pytest.raises(DBAPIError) as caught:
                await run(conn, BOOK, slot())
    assert getattr(caught.value.orig, "sqlstate", None) == "25000"


async def test_downgrades_stop_at_rows_the_old_guard_cannot_express(
    settings: Settings, clinic: None, migrator_engine: AsyncEngine, test_engine: AsyncEngine
) -> None:
    schema = settings.db_test_schema
    try:
        paid = slot(status="pending_payment", overbook=False)
        assert await attempt(test_engine, schema, BOOK_AS, paid) is None
        run_alembic(settings, "downgrade", "0018")
        with pytest.raises(subprocess.CalledProcessError) as caught:
            run_alembic(settings, "-x", "allow_data_loss=0018", "downgrade", "0017")
        assert "0018 downgrade refused: 1 appointment(s)" in caught.value.stderr
        async with schema_tx(migrator_engine, schema, TENANT_1_ID) as conn:
            await conn.execute(text("update appointments set status = 'booked', hold_expires_at = null"))
        run_alembic(settings, "downgrade", "0017")
        with pytest.raises(subprocess.CalledProcessError) as caught:
            run_alembic(settings, "-x", "allow_data_loss=0017", "downgrade", "0016")
        assert "0017 downgrade refused: 1 appointment(s) have a source" in caught.value.stderr
    finally:
        run_alembic(settings, "upgrade", "head")
        await reset_engines(migrator_engine, test_engine)
