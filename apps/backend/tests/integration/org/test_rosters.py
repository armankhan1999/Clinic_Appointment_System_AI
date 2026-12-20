"""E01-S04: rosters per branch and department, with the overlap, travel-buffer, HIS-master, scope and
affected-booking rules (AC1, AC2, AC4, AC6, AC7). AC3 is in scheduling/test_earliest.py and AC5 in
scheduling/test_earliest_booking.py."""

import uuid
from datetime import time

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from clinic.compliance.infra.audit_log import SqlAuditWriter
from clinic.db.models import Appointment, AuditLog, OutboxEvent
from clinic.identity.app.access import Access, RoleGrant, StaffPrincipal
from clinic.identity.domain.permissions import Permission
from clinic.org.app.rosters import RosterChange, Rosters
from clinic.org.domain.errors import (
    AffectedBookingsError,
    ManagedByHisError,
    RosterOverlapError,
    TravelBufferTooShortError,
)
from clinic.org.domain.roster import Session
from clinic.scheduling.app.booking import BookingRequest
from clinic.services.clinic_settings import ClinicSettingsService
from clinic.shared.errors import NotFound, PreconditionFailed, ValidationProblem

from ..scheduling.chain import AUDIT_KEY, MONDAY, NOW, Chain, at, build_chain, scheduling

Factory = async_sessionmaker[AsyncSession]
MANAGE = frozenset({Permission.DOCTORS_READ.value, Permission.DOCTORS_SCHEDULE_MANAGE.value})


def admin(branch: uuid.UUID | None = None) -> StaffPrincipal:
    return StaffPrincipal(
        user_id=uuid.uuid7(),
        username="admin",
        display_name="Branch Admin",
        role="admin",
        session_id=uuid.uuid7(),
        access=Access([RoleGrant("branch_admin", MANAGE, branch)]),
    )


def rosters(session_factory: Factory) -> Rosters:
    return Rosters(
        session_factory, ClinicSettingsService(session_factory), SqlAuditWriter(AUDIT_KEY), lambda: NOW
    )


def monday(chain: Chain, branch: uuid.UUID, start: tuple[int, int], end: tuple[int, int]) -> Session:
    return Session(branch, chain.ortho, 0, time(*start), time(*end), 30)


async def test_overlap_buffer_his_scope_and_version_rules(session_factory: Factory) -> None:
    chain = await build_chain(session_factory, patients=0)
    service = rosters(session_factory)
    everywhere, whitefield_only, koramangala_only = admin(), admin(chain.whitefield), admin(chain.koramangala)

    before = await service.read(everywhere, chain.rao)
    assert before.version == 1
    assert {(s.branch_id, s.weekday, s.start) for s in before.sessions} == {
        (chain.whitefield, 0, time(9)),
        (chain.koramangala, 1, time(9)),
    }

    def at_koramangala(*extra: Session) -> RosterChange:
        tuesday = Session(chain.koramangala, chain.ortho, 1, time(9), time(10), 30)
        return RosterChange(chain.rao, chain.koramangala, (tuesday, *extra))

    with pytest.raises(RosterOverlapError) as overlap:
        await service.save(everywhere, at_koramangala(monday(chain, chain.koramangala, (9, 30), (12, 0))), 1)
    assert overlap.value.extensions["session"] == {
        "branch_id": str(chain.whitefield),
        "department_id": str(chain.ortho),
        "weekday": 0,
        "start": "09:00",
        "end": "10:00",
    }, "AC1 names the Whitefield session"

    with pytest.raises(TravelBufferTooShortError) as buffer:
        await service.save(everywhere, at_koramangala(monday(chain, chain.koramangala, (10, 15), (12, 0))), 1)
    assert buffer.value.extensions["buffer_minutes"] == 30
    assert buffer.value.extensions["session"]["branch_id"] == str(chain.whitefield)

    with pytest.raises(RosterOverlapError) as hidden_overlap:
        await service.save(
            koramangala_only, at_koramangala(monday(chain, chain.koramangala, (9, 30), (12, 0))), 1
        )
    with pytest.raises(RosterOverlapError) as hidden_buffer:
        await service.save(
            koramangala_only, at_koramangala(monday(chain, chain.koramangala, (10, 15), (12, 0))), 1
        )
    for refused in (hidden_overlap.value, hidden_buffer.value):
        assert "session" not in refused.extensions, "AC7: a clash at a branch out of reach is not described"
        assert refused.detail == "The doctor has another commitment at that time."
    assert (hidden_buffer.value.code, hidden_buffer.value.extensions) == (
        hidden_overlap.value.code,
        hidden_overlap.value.extensions,
    ), "a hidden overlap and a hidden short buffer are the same answer"

    with pytest.raises(ValidationProblem) as elsewhere:
        await service.save(everywhere, at_koramangala(monday(chain, chain.whitefield, (14, 0), (15, 0))), 1)
    assert [(e["pointer"], e["code"]) for e in elsewhere.value.extensions["errors"]] == [
        ("/sessions/1/branch_id", "branch_mismatch")
    ], "a session cannot name a branch other than the roster's"

    with pytest.raises(ValidationProblem) as invalid:
        await service.save(
            everywhere,
            at_koramangala(
                Session(chain.koramangala, chain.cardio, 3, time(9), time(10), 30),
                Session(chain.koramangala, None, 4, time(11), time(10), 30),
            ),
            1,
        )
    assert {(e["pointer"], e["code"]) for e in invalid.value.extensions["errors"]} == {
        ("/sessions/1/department_id", "department_not_at_branch"),
        ("/sessions/2/end", "end_before_start"),
    }

    saved = await service.save(
        everywhere, at_koramangala(monday(chain, chain.koramangala, (10, 30), (12, 0))), 1
    )
    same_branch = await service.save(
        everywhere,
        RosterChange(
            chain.rao,
            chain.whitefield,
            (
                monday(chain, chain.whitefield, (8, 0), (9, 0)),
                monday(chain, chain.whitefield, (9, 0), (10, 0)),
            ),
        ),
        2,
    )
    assert (saved.roster.version, same_branch.roster.version) == (2, 3), (
        "AC2: the same branch needs no buffer"
    )

    with pytest.raises(PreconditionFailed):
        await service.save(everywhere, at_koramangala(), 2)
    iyer_session = Session(chain.indiranagar, chain.ortho, 2, time(9), time(10), 20)
    with pytest.raises(ManagedByHisError):
        await service.save(everywhere, RosterChange(chain.iyer, chain.indiranagar, (iyer_session,)), 1)
    with pytest.raises(NotFound):
        await service.save(whitefield_only, at_koramangala(), 3)
    with pytest.raises(NotFound):
        await service.read(whitefield_only, chain.rao, chain.koramangala)
    scoped = await service.read(whitefield_only, chain.rao)
    assert {s.branch_id for s in scoped.sessions} == {chain.whitefield}, "AC7: other branches stay hidden"

    async with session_factory() as session:
        audited = await session.scalar(
            select(func.count()).select_from(AuditLog).where(AuditLog.action == "roster.changed")
        )
        events = await session.scalar(
            select(func.count()).select_from(OutboxEvent).where(OutboxEvent.event_type == "roster.changed")
        )
    assert (audited, events) == (2, 2), (
        "AC7: each permitted change is audited and announced, refusals are not"
    )


async def test_ac4_bookings_outside_the_new_hours_need_confirmation_and_go_to_the_front_desk(
    session_factory: Factory,
) -> None:
    chain = await build_chain(session_factory)
    booking = scheduling(session_factory).booking
    for patient, minute in ((0, 0), (1, 30)):
        await booking.book(
            BookingRequest(
                patient_id=chain.patients[patient],
                doctor_id=chain.rao,
                branch_id=chain.whitefield,
                start=at(MONDAY, 9, minute),
                channel="desk",
            )
        )
    service = rosters(session_factory)
    later = RosterChange(chain.rao, chain.whitefield, (monday(chain, chain.whitefield, (9, 30), (10, 30)),))

    listed = await service.preview(admin(), later)
    assert [item.start for item in listed] == [at(MONDAY, 9)]
    with pytest.raises(AffectedBookingsError) as refused:
        await service.save(admin(), later, 1)
    assert refused.value.extensions["reason"] == "affected_bookings"
    assert [item["start"] for item in refused.value.extensions["affected"]] == ["2031-03-17T03:30:00Z"]

    saved = await service.save(
        admin(), RosterChange(later.doctor_id, later.branch_id, later.sessions, True), 1
    )
    assert [item.appointment_id for item in saved.queued] == [listed[0].appointment_id]
    async with session_factory() as session:
        rows = (
            await session.execute(
                select(Appointment.start_time, Appointment.status, Appointment.staff_attention_reason)
            )
        ).all()
    assert sorted((start, status, reason) for start, status, reason in rows) == [
        (at(MONDAY, 9), "booked", "roster_changed"),
        (at(MONDAY, 9, 30), "booked", None),
    ], "AC4: queued for the front desk, nothing cancelled"
