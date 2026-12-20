"""E01-S04-T03: leave at one branch or at all of them. A branch's leave touches only that branch's bookings
and needs only that branch; a leave at every branch needs every branch the doctor works at (AC3, AC6)."""

import uuid
from dataclasses import replace

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from clinic.db.models import Appointment, DoctorLeave, OutboxEvent, StaffUser
from clinic.identity.infra.staff_sessions import SqlStaffSessions
from clinic.scheduling.app.booking import BookingRequest
from clinic.services.admin import AdminService
from clinic.services.clinic_settings import ClinicSettingsService
from clinic.services.staff_auth import StaffAuthService
from clinic.services.staff_ops import OperationRefusedError
from clinic.shared.errors import Forbidden

from ..api_harness import add_staff
from ..org.test_rosters import admin
from .chain import MONDAY, NOW, at, build_chain, scheduling

Factory = async_sessionmaker[AsyncSession]


def leaves(session_factory: Factory) -> AdminService:
    auth = StaffAuthService(session_factory, secret=bytes(32))
    sessions = SqlStaffSessions(session_factory, "platform")  # a leave ends no session
    settings = ClinicSettingsService(session_factory)
    return AdminService(session_factory, settings, auth, sessions, clock=lambda: NOW)


async def test_a_branch_leave_needs_that_branch_and_touches_only_its_bookings(
    session_factory: Factory,
) -> None:
    chain = await build_chain(session_factory, patients=1)
    await scheduling(session_factory).booking.book(
        BookingRequest(
            patient_id=chain.patients[0],
            doctor_id=chain.rao,
            branch_id=chain.whitefield,
            start=at(MONDAY, 9),
            channel="desk",
        )
    )
    service = leaves(session_factory)
    await add_staff(session_factory, "leaveadmin", "admin")  # leaves name the staff user who added them
    async with session_factory() as session:
        staff_id = await session.scalar(select(StaffUser.id).where(StaffUser.username == "leaveadmin"))
    assert staff_id is not None
    whitefield_only = replace(admin(chain.whitefield), user_id=staff_id)
    koramangala_only = replace(admin(chain.koramangala), user_id=staff_id)

    # Dr Rao also works at Koramangala, so a Whitefield admin may not take him off everywhere.
    with pytest.raises(Forbidden):
        await service.preview_leave(whitefield_only, chain.rao, MONDAY)
    with pytest.raises(OperationRefusedError) as hidden:
        await service.create_leave(koramangala_only, chain.rao, MONDAY, "Camp", True, chain.whitefield)
    assert hidden.value.code == "NOT_FOUND"

    assert await service.preview_leave(koramangala_only, chain.rao, MONDAY, chain.koramangala) == []
    affected = await service.preview_leave(whitefield_only, chain.rao, MONDAY, chain.whitefield)
    assert len(affected) == 1

    saved, cancelled = await service.create_leave(
        koramangala_only, chain.rao, MONDAY, "Camp", True, chain.koramangala
    )
    assert (saved["branch_id"], cancelled) == (chain.koramangala, [])
    async with session_factory() as session:
        statuses = (await session.scalars(select(Appointment.status))).all()
        leave = await session.scalar(select(DoctorLeave).where(DoctorLeave.id == saved["id"]))
        added = select(OutboxEvent.event_type).where(OutboxEvent.event_type == "leave.added")
        events = (await session.scalars(added)).all()
    assert statuses == ["booked"], "the Whitefield booking is not touched by Koramangala's leave"
    assert leave is not None
    assert leave.branch_id == chain.koramangala
    assert events == ["leave.added"]

    with pytest.raises(OperationRefusedError) as removal:
        await service.delete_leave(whitefield_only, chain.rao, uuid.UUID(str(saved["id"])))
    assert removal.value.code == "NOT_FOUND", "another branch's leave is not this admin's to remove"
