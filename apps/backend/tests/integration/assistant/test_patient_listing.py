"""The assistant books only doctors the directory lists, at live branches, at every step (security review of
f5d912e; E09-S03; E01-S10): the tools answer NOT_FOUND for a draft doctor and for one whose only branch has
its patient channels paused, and the booking made on Confirm checks again in its own transaction.
"""

import uuid
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from clinic.agent.pending import PendingAction, PendingKind
from clinic.agent.tools import (
    AgentServices,
    BookAppointmentArgs,
    CheckAvailabilityArgs,
    ListDoctorsArgs,
    ToolContext,
    book_appointment,
    check_availability,
    list_doctors,
)
from clinic.assistant.tools.org import GetFeeArgs, ListedDoctors, get_fee
from clinic.db.models import Doctor, DoctorSchedule, StaffUser
from clinic.domain.results import ResultCode
from clinic.org.app.directory import Directory, FreeSlot, listed_doctor, patient_roster
from clinic.org.app.fee_master import FeeMaster
from clinic.org.infra.models import Branch, Department, DoctorBranch
from clinic.scheduling.contracts import last_completed_visit
from clinic.services.alerts import AlertService
from clinic.services.availability import AvailabilityService, Listing
from clinic.services.booking import BookingService
from clinic.services.clinic_settings import ClinicSettingsService
from clinic.services.doctors import DoctorService
from clinic.services.faq import FaqService
from clinic.services.handoff import HandoffService
from clinic.shared.api.pagination import Cursors
from clinic.shared.db.unit_of_work import UnitOfWork
from clinic.shared.tenancy import current_tenant

from ..api_harness import add_staff
from ..factories import make_clinic_settings, make_patient
from ..scheduling.chain import _branch

pytestmark = pytest.mark.usefixtures("clean_db")

IST = ZoneInfo("Asia/Kolkata")
HOUR = 9


@dataclass(frozen=True)
class World:
    factory: async_sessionmaker[AsyncSession]
    services: AgentServices
    patient: uuid.UUID
    listed: uuid.UUID  # published, at the open branch
    draft: uuid.UUID  # at the open branch, never published
    paused_only: uuid.UUID  # published, only at the branch whose patient channels are paused
    open_branch: uuid.UUID


async def no_slots(doctor_ids: Collection[uuid.UUID], *, days: int) -> Mapping[uuid.UUID, FreeSlot]:
    return {}


def tomorrow_nine() -> datetime:
    """Tomorrow at 09:00 in the hospital's zone, which every roster below covers."""
    day = datetime.now(IST).date() + timedelta(days=1)
    return datetime.combine(day, time(HOUR), tzinfo=IST).astimezone(UTC)


def services(factory: async_sessionmaker[AsyncSession]) -> AgentServices:
    """The chat assistant's services as `assistant.wiring.chat_assistant` builds them."""
    settings = ClinicSettingsService(factory)
    listing = Listing(doctors=listed_doctor(), rosters=patient_roster())
    directory = Directory(
        factory,
        settings,
        FeeMaster(last_visit=last_completed_visit),
        no_slots,
        Cursors(b"listing-test-cursor-secret-32byte", "assistant-doctors"),
    )
    return AgentServices(
        doctors=DoctorService(factory),
        availability=AvailabilityService(factory, settings, listing=listing),
        booking=BookingService(factory, settings, listing=listing),
        alerts=AlertService(factory),
        faq=FaqService(factory),
        handoff=HandoffService(factory),
        directory=ListedDoctors(directory),
    )


@pytest.fixture
async def world(session_factory: async_sessionmaker[AsyncSession]) -> World:
    open_branch = _branch("whitefield", "Whitefield", "12.969800", "77.750000")
    paused = _branch("hebbal", "Hebbal", "13.035800", "77.597000")
    paused.patient_channels_paused = True
    dept = Department(id=uuid.uuid7(), code="gen", name="General Medicine", specialty_code="general_medicine")
    await add_staff(session_factory, "publisher", "admin")
    async with session_factory() as session:
        publisher = await session.scalar(select(StaffUser.id).where(StaffUser.username == "publisher"))
    published: dict[str, Any] = {
        "profile_status": "published",
        "profile_published_at": datetime.now(UTC),
        "profile_published_by": publisher,
    }
    listed = Doctor(id=uuid.uuid7(), name="Dr. Listed", specialty="General", slug="dr-listed", **published)
    draft = Doctor(id=uuid.uuid7(), name="Dr. Draft", specialty="General", slug="dr-draft")
    paused_only = Doctor(
        id=uuid.uuid7(), name="Dr. Paused", specialty="General", slug="dr-paused", **published
    )
    at = [(listed, open_branch), (draft, open_branch), (paused_only, paused)]
    async with session_factory() as session:
        await make_clinic_settings(session)
        patient = await make_patient(session)
        session.add_all([open_branch, paused, dept, listed, draft, paused_only])
        await session.flush()
        session.add_all(DoctorBranch(doctor_id=d.id, branch_id=b.id) for d, b in at)
        await session.flush()  # the schedules' key is (doctor, branch)
        session.add_all(
            DoctorSchedule(
                doctor_id=d.id, branch_id=b.id, department_id=dept.id, weekday=day,
                start_time=time(HOUR), end_time=time(HOUR + 1), slot_minutes=30,
            )
            for d, b in at
            for day in range(7)
        )  # fmt: skip
        patient_id = patient.id
        await session.commit()
    return World(
        session_factory,
        services(session_factory),
        patient_id,
        listed.id,
        draft.id,
        paused_only.id,
        open_branch.id,
    )


def context(w: World, staged: list[PendingKind]) -> ToolContext:
    def stage(kind: PendingKind, params: Mapping[str, Any]) -> PendingAction:
        staged.append(kind)
        return PendingAction("token", kind, dict(params))

    return ToolContext(patient_id=w.patient, request_id="listing-test", services=w.services, stage=stage)


async def change(w: World, model: Any, row_id: uuid.UUID, **values: object) -> None:
    async with UnitOfWork(w.factory, current_tenant()) as uow:
        await uow.session.execute(update(model).where(model.id == row_id).values(**values))


async def test_a_listed_doctor_is_offered_and_staged(world: World) -> None:
    staged: list[PendingKind] = []
    ctx = context(world, staged)
    found = await check_availability(ctx, CheckAvailabilityArgs(doctor_id=world.listed, date="tomorrow"))
    booked = await book_appointment(
        ctx, BookAppointmentArgs(doctor_id=world.listed, slot_start=tomorrow_nine())
    )
    assert found.code is ResultCode.OK
    assert booked.code is ResultCode.PENDING_CONFIRMATION
    assert staged == ["book"]


@pytest.mark.parametrize("who", ["draft", "paused_only"])
async def test_a_draft_doctor_and_one_only_at_a_paused_branch_are_not_found(world: World, who: str) -> None:
    doctor_id: uuid.UUID = getattr(world, who)
    staged: list[PendingKind] = []
    ctx = context(world, staged)
    found = await check_availability(ctx, CheckAvailabilityArgs(doctor_id=doctor_id, date="tomorrow"))
    booked = await book_appointment(ctx, BookAppointmentArgs(doctor_id=doctor_id, slot_start=tomorrow_nine()))
    fee = await get_fee(ctx, GetFeeArgs(doctor_id=doctor_id))
    assert (found.code, booked.code, fee.code) == (ResultCode.NOT_FOUND,) * 3
    assert staged == []
    # Even a call that skips the tools: the booking service's own check refuses.
    outcome = await world.services.booking.book(
        patient_id=world.patient, doctor_id=doctor_id, slot_start=tomorrow_nine(), source="bot"
    )
    assert outcome.code is ResultCode.NOT_FOUND


async def test_on_confirm_the_booking_checks_again_unpublished_meanwhile(world: World) -> None:
    staged: list[PendingKind] = []
    ctx = context(world, staged)
    booked = await book_appointment(
        ctx, BookAppointmentArgs(doctor_id=world.listed, slot_start=tomorrow_nine())
    )
    assert booked.code is ResultCode.PENDING_CONFIRMATION
    await change(world, Doctor, world.listed, profile_status="draft")

    outcome = await world.services.booking.book(
        patient_id=world.patient, doctor_id=world.listed, slot_start=tomorrow_nine(), source="bot"
    )
    assert outcome.code is ResultCode.NOT_FOUND


async def test_on_confirm_the_booking_checks_again_branch_paused_meanwhile(world: World) -> None:
    staged: list[PendingKind] = []
    ctx = context(world, staged)
    booked = await book_appointment(
        ctx, BookAppointmentArgs(doctor_id=world.listed, slot_start=tomorrow_nine())
    )
    assert booked.code is ResultCode.PENDING_CONFIRMATION
    await change(world, Branch, world.open_branch, patient_channels_paused=True)

    outcome = await world.services.booking.book(
        patient_id=world.patient, doctor_id=world.listed, slot_start=tomorrow_nine(), source="bot"
    )
    assert outcome.code is ResultCode.NOT_FOUND


async def test_the_phase1_bot_lists_and_books_only_listed_doctors(world: World) -> None:
    """The Phase 1 bot (clinic.runtime) has no directory: its own services carry the same listing."""
    listing = Listing(doctors=listed_doctor(), rosters=patient_roster())
    settings = ClinicSettingsService(world.factory)
    bot = AgentServices(
        doctors=DoctorService(world.factory, listing=listing),
        availability=AvailabilityService(world.factory, settings, listing=listing),
        booking=BookingService(world.factory, settings, listing=listing),
        alerts=AlertService(world.factory),
        faq=FaqService(world.factory),
        handoff=HandoffService(world.factory),
    )
    listed = await list_doctors(
        ToolContext(patient_id=world.patient, request_id="bot", services=bot), ListDoctorsArgs()
    )
    assert [d["doctor_id"] for d in listed.data["doctors"]] == [str(world.listed)]
    staged: list[PendingKind] = []
    ctx = context(world, staged)
    ctx = ToolContext(patient_id=world.patient, request_id="bot", services=bot, stage=ctx.stage)
    for doctor_id in (world.draft, world.paused_only):
        booked = await book_appointment(
            ctx, BookAppointmentArgs(doctor_id=doctor_id, slot_start=tomorrow_nine())
        )
        assert booked.code is ResultCode.NOT_FOUND
    assert staged == []
