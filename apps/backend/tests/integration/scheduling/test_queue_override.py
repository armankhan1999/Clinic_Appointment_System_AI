"""The front desk's queue moves against Postgres with row-level security on (E13-S03-AC1 to AC5): a priority
override calls the token next and is audited with its earlier place, a transfer keeps the label and arrival
and tells the patient once, a break pauses Call next, the doctor's role is 403 and another branch is 404."""

import uuid
from datetime import UTC, datetime, time, timedelta

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from clinic.channels.app.outbound import Outbound
from clinic.compliance.infra.consents import SqlConsents
from clinic.db.models import Appointment, DoctorSchedule, Notification
from clinic.identity.app.access import Access, RoleGrant, SessionFacts, StaffPrincipal
from clinic.org.infra.models import DoctorBranch
from clinic.patients.infra.models import AccountHolder, FamilyLink
from clinic.scheduling.app.queue import OpdQueue
from clinic.scheduling.app.queue_desk import DoctorDesk, QueuePaused
from clinic.scheduling.app.queue_moves import QueueMoves, TransferNotices
from clinic.scheduling.infra.models import DoctorDelay, QueueToken
from clinic.services.clinic_settings import ClinicSettingsService
from clinic.shared.errors import Conflict, FeatureNotInPlan, Forbidden, NotFound
from clinic.shared.tenancy import current_tenant

from ..patient_doubles import local_crypto
from .chain import Chain, build_chain, queue_plan
from .test_doctor_desk import CLIENT, NOW, KeptAudit, staff, tap

Factory = async_sessionmaker[AsyncSession]
pytestmark = pytest.mark.usefixtures("seeded_platform")


async def test_a_break_stops_call_next_until_resumed_and_is_audited(session_factory: Factory) -> None:
    chain = await build_chain(session_factory, patients=1)
    async with session_factory() as session:
        start = NOW + timedelta(minutes=10)
        visit = Appointment(
            patient_id=chain.patients[0], doctor_id=chain.rao, branch_id=chain.whitefield,
            department_id=chain.ortho, start_time=start, end_time=start + timedelta(minutes=15),
            source="staff",
        )  # fmt: skip
        session.add(visit)
        await session.commit()
    audit, settings = KeptAudit(), ClinicSettingsService(session_factory)
    queue = OpdQueue(session_factory, settings, audit, entitlements=queue_plan(), clock=lambda: NOW)
    desk = DoctorDesk(session_factory, settings, audit, entitlements=queue_plan(), clock=lambda: NOW)
    nurse = staff(uuid.uuid7())
    await queue.arrive(nurse, visit.id, identifiers_confirmed=True, client=CLIENT)

    first = tap()
    paused = await desk.pause(nurse, chain.rao, chain.whitefield, 20, CLIENT, key=first)
    assert paused.paused_until == NOW + timedelta(minutes=20)
    again = await desk.pause(nurse, chain.rao, chain.whitefield, 20, CLIENT, key=first)
    assert again.pause_id == paused.pause_id, "a retried tap answers the first pause"
    with pytest.raises(Conflict):
        await desk.pause(nurse, chain.rao, chain.whitefield, 15, CLIENT, key=tap())
    with pytest.raises(QueuePaused):
        await desk.call_next(nurse, chain.rao, chain.whitefield, CLIENT, key=tap())
    board = await queue.board(nurse, chain.whitefield, chain.rao)
    assert board.paused_until == NOW + timedelta(minutes=20), "the board shows the break"
    with pytest.raises(NotFound):  # another branch's desk learns nothing of the break
        await queue.board(front_desk(uuid.uuid7(), chain.koramangala), chain.whitefield, chain.rao)

    outside = staff(uuid.uuid7(), chain.koramangala)
    with pytest.raises(NotFound):
        await desk.pause(outside, chain.rao, chain.whitefield, 20, CLIENT, key=tap())
    with pytest.raises(NotFound):
        await desk.pause(nurse, chain.kumar, chain.whitefield, 20, CLIENT, key=tap())
    off = DoctorDesk(session_factory, settings, audit, entitlements=queue_plan(on=False), clock=lambda: NOW)
    with pytest.raises(FeatureNotInPlan):
        await off.pause(nurse, chain.rao, chain.whitefield, 20, CLIENT, key=tap())

    resumed = await desk.resume(nurse, chain.rao, chain.whitefield, CLIENT)
    assert resumed.paused_until is None
    assert (await desk.resume(nurse, chain.rao, chain.whitefield, CLIENT)).paused_until is None, "a repeat"
    assert (await queue.board(nurse, chain.whitefield, chain.rao)).paused_until is None
    called = await desk.call_next(nurse, chain.rao, chain.whitefield, CLIENT, key=tap())
    assert called.status == "called"

    async with session_factory() as session:
        [row] = (await session.scalars(select(DoctorDelay))).all()
        assert (row.reason_code, row.delay_minutes, row.cleared_at) == ("break", 20, NOW)
    actions = [entry.action for entry in audit.entries]
    assert (actions.count("queue.pause"), actions.count("queue.resume")) == (1, 1)


def front_desk(user_id: uuid.UUID, branch: uuid.UUID | None = None) -> StaffPrincipal:
    now = datetime.now(UTC)
    permissions = frozenset({"appointments.arrive", "queue.operate", "queue.read", "queue.prioritise"})
    return StaffPrincipal(
        user_id, "desk", "Desk", "receptionist", uuid.uuid7(), current_tenant().tenant_id,
        Access([RoleGrant("front_desk_executive", permissions, branch)]),
        SessionFacts("passkey", now + timedelta(hours=8), mfa_at=now),
    )  # fmt: skip


async def booked(session_factory: Factory, chain: Chain, *minutes: int) -> list[uuid.UUID]:
    """Visits with Dr Rao at Whitefield this morning, `minutes` after NOW, one per patient."""
    async with session_factory() as session:
        visits = [
            Appointment(
                patient_id=person, doctor_id=chain.rao, branch_id=chain.whitefield, department_id=chain.ortho,
                start_time=NOW + timedelta(minutes=offset), end_time=NOW + timedelta(minutes=offset + 15),
                source="staff",
            )
            for person, offset in zip(chain.patients, minutes, strict=False)
        ]  # fmt: skip
        session.add_all(visits)
        await session.commit()
        return [visit.id for visit in visits]


async def test_a_priority_override_calls_the_token_next_and_keeps_its_earlier_place(
    session_factory: Factory,
) -> None:
    chain = await build_chain(session_factory, patients=2)
    first, second = await booked(session_factory, chain, 10, 25)
    audit, settings = KeptAudit(), ClinicSettingsService(session_factory)
    queue = OpdQueue(session_factory, settings, audit, entitlements=queue_plan(), clock=lambda: NOW)
    desk = DoctorDesk(session_factory, settings, audit, entitlements=queue_plan(), clock=lambda: NOW)
    moves = QueueMoves(
        session_factory, settings, audit, entitlements=queue_plan(), clock=lambda: NOW,
        notices=TransferNotices(None),
    )  # fmt: skip
    clerk = front_desk(uuid.uuid7())
    await queue.arrive(clerk, first, identifiers_confirmed=True, client=CLIENT)
    later, _ = await queue.arrive(clerk, second, identifiers_confirmed=True, client=CLIENT)

    with pytest.raises(Forbidden):  # AC4: a doctor's role cannot move a patient up
        await moves.prioritise(staff(uuid.uuid7()), later.token_id, "elderly", CLIENT)
    with pytest.raises(NotFound):  # AC5: another branch's desk
        await moves.prioritise(front_desk(uuid.uuid7(), chain.koramangala), later.token_id, "elderly", CLIENT)
    moved = await moves.prioritise(clerk, later.token_id, "elderly", CLIENT)
    assert (moved.kind, moved.priority_reason, moved.label) == ("priority", "elderly", later.label)
    again = await moves.prioritise(clerk, later.token_id, "elderly", CLIENT)
    assert again.version == moved.version, "the same reason again changes nothing"
    board = await queue.board(clerk, chain.whitefield, chain.rao)
    assert board.waiting[0].token.token_id == later.token_id

    [entry] = [each for each in audit.entries if each.action == "queue.priority_override"]
    assert (entry.args["reason"], entry.args["previous_position"], entry.args["previous_kind"]) == (
        "elderly", 2, "appointment",
    )  # fmt: skip
    called = await desk.call_next(clerk, chain.rao, chain.whitefield, CLIENT, key=tap())
    assert called.token_id == later.token_id
    with pytest.raises(Conflict):  # a called patient is no longer waiting to be moved up
        await moves.prioritise(clerk, later.token_id, "pregnancy", CLIENT)


async def test_a_transfer_keeps_the_label_and_arrival_and_tells_the_patient_once(
    session_factory: Factory,
) -> None:
    chain = await build_chain(session_factory, patients=1)
    [visit] = await booked(session_factory, chain, 10)
    holder = uuid.uuid7()
    async with session_factory() as session:
        session.add_all(
            [
                DoctorBranch(doctor_id=chain.iyer, branch_id=chain.whitefield),
                DoctorBranch(doctor_id=chain.mehta, branch_id=chain.whitefield),  # no session there today
                AccountHolder(id=holder, telegram_user_id=7_301, preferred_locale="en"),
            ]
        )
        await session.flush()  # a roster row needs the doctor's branch first
        session.add_all(
            [
                DoctorSchedule(
                    doctor_id=chain.iyer, branch_id=chain.whitefield, department_id=chain.ortho, weekday=0,
                    start_time=time(9), end_time=time(13),
                ),
                FamilyLink(account_holder_id=holder, patient_id=chain.patients[0], relationship="self"),
            ]
        )  # fmt: skip
        await session.commit()
    audit, settings = KeptAudit(), ClinicSettingsService(session_factory)
    queue = OpdQueue(session_factory, settings, audit, entitlements=queue_plan(), clock=lambda: NOW)
    desk = DoctorDesk(session_factory, settings, audit, entitlements=queue_plan(), clock=lambda: NOW)
    outbound = Outbound(local_crypto(), SqlConsents(), settings, clock=lambda: NOW)
    moves = QueueMoves(
        session_factory, settings, audit, entitlements=queue_plan(), clock=lambda: NOW,
        notices=TransferNotices(outbound),
    )  # fmt: skip
    clerk = front_desk(uuid.uuid7())
    token, _ = await queue.arrive(clerk, visit, identifiers_confirmed=True, client=CLIENT)

    with pytest.raises(Forbidden):  # AC4
        await moves.transfer(staff(uuid.uuid7()), token.token_id, chain.iyer, "14", CLIENT, key=tap())
    with pytest.raises(NotFound):  # AC5: a doctor who does not work at the branch
        await moves.transfer(clerk, token.token_id, chain.kumar, "14", CLIENT, key=tap())
    outside = front_desk(uuid.uuid7(), chain.koramangala)
    with pytest.raises(NotFound):
        await moves.transfer(outside, token.token_id, chain.iyer, "14", CLIENT, key=tap())
    with pytest.raises(Conflict) as absent:
        await moves.transfer(clerk, token.token_id, chain.mehta, "14", CLIENT, key=tap())
    assert absent.value.extensions["reason"] == "doctor_not_in"
    with pytest.raises(Conflict) as same:
        await moves.transfer(clerk, token.token_id, chain.rao, "14", CLIENT, key=tap())
    assert same.value.extensions["reason"] == "same_doctor"

    key = tap()
    moved = await moves.transfer(clerk, token.token_id, chain.iyer, "14", CLIENT, key=key)
    assert (moved.doctor_id, moved.label, moved.arrived_opd_at, moved.room, moved.status) == (
        chain.iyer, token.label, token.arrived_opd_at, "14", "waiting",
    )  # fmt: skip
    retried = await moves.transfer(clerk, token.token_id, chain.iyer, "14", CLIENT, key=key)
    assert retried.version == moved.version, "a retry answers the first transfer"
    assert [e.token.token_id for e in (await queue.board(clerk, chain.whitefield, chain.iyer)).waiting] == [
        token.token_id
    ]
    assert (await queue.board(clerk, chain.whitefield, chain.rao)).waiting == []
    async with session_factory() as session:
        notices = await session.scalar(
            select(func.count())
            .select_from(Notification)
            .where(Notification.kind == "queue_update", Notification.patient_id == chain.patients[0])
        )
        kept = await session.get_one(QueueToken, token.token_id)
    assert notices == 1, "one message to the patient, none on the retry"
    assert (kept.sequence_no, kept.transferred_from_id) == (1, None)
    [moved_entry] = [entry for entry in audit.entries if entry.action == "queue.transfer"]
    assert (moved_entry.args["room"], moved_entry.args["to_doctor_id"]) == ("14", str(chain.iyer))

    await desk.call_next(clerk, chain.iyer, chain.whitefield, CLIENT, key=tap())
    with pytest.raises(Conflict) as called:
        await moves.transfer(clerk, token.token_id, chain.rao, "3", CLIENT, key=tap())
    assert called.value.extensions["reason"] == "not_waiting"
