"""The doctor's desk (E13-S02): Call next follows the call order, the roster role decides what Start means and
only a consultant stops the KPI 22 clock (AC2), an HIS start is never overwritten (AC4), two skips mark the
token left (AC3), a break pauses the queue, and other branches are 404 (AC6)."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from clinic.db.models import Appointment, Doctor, StaffUser
from clinic.identity.app.access import Access, RoleGrant, SessionFacts, StaffPrincipal
from clinic.identity.app.staff_auth import Client
from clinic.scheduling.app.queue import OpdQueue
from clinic.scheduling.app.queue_desk import DoctorDesk, QueuePaused, his_consult_started
from clinic.scheduling.infra.models import DoctorDelay, QueueToken
from clinic.services.clinic_settings import ClinicSettingsService
from clinic.shared.errors import Conflict, NotFound
from clinic.shared.ports import AuditEntry
from clinic.shared.tenancy import current_tenant

from .chain import build_chain, queue_plan

Factory = async_sessionmaker[AsyncSession]
pytestmark = pytest.mark.usefixtures("seeded_platform")
NOW = datetime(2031, 3, 17, 4, 20, tzinfo=UTC)  # Monday 09:50 in Bengaluru
CLIENT = Client(ip="203.0.113.5", user_agent="desk-test")


def tap() -> str:
    """A fresh Idempotency-Key, as the screen sends one per tap."""
    return str(uuid.uuid7())


class KeptAudit:
    def __init__(self) -> None:
        self.entries: list[AuditEntry] = []

    def write(self, session: AsyncSession, entry: AuditEntry) -> None:
        self.entries.append(entry)


def staff(user_id: uuid.UUID, branch: uuid.UUID | None = None) -> StaffPrincipal:
    now = datetime.now(UTC)
    grant = RoleGrant("doctor", frozenset({"appointments.arrive", "queue.operate", "queue.read"}), branch)
    return StaffPrincipal(
        user_id, "doc", "Doc", "receptionist", uuid.uuid7(), current_tenant().tenant_id, Access([grant]),
        SessionFacts("passkey", now + timedelta(hours=8), mfa_at=now),
    )  # fmt: skip


async def test_call_next_start_and_skips_follow_the_rules_and_stay_in_scope(session_factory: Factory) -> None:
    chain = await build_chain(session_factory, patients=3)
    first, second, walker = chain.patients
    ten = datetime(2031, 3, 17, 4, 30, tzinfo=UTC)
    async with session_factory() as session:
        visits = [
            Appointment(
                patient_id=person, doctor_id=chain.rao, branch_id=chain.whitefield, department_id=chain.ortho,
                start_time=start, end_time=start + timedelta(minutes=15), source="staff",
            )
            for person, start in ((first, ten), (second, ten + timedelta(minutes=15)))
        ]  # fmt: skip
        consultant = StaffUser(
            username="dr.rao", display_name="Dr Rao", role="receptionist", doctor_id=chain.rao
        )
        resident = StaffUser(
            username="dr.mehta", display_name="Dr Mehta", role="receptionist", doctor_id=chain.mehta
        )
        session.add_all([*visits, consultant, resident])
        await session.flush()
        await session.execute(update(Doctor).where(Doctor.id == chain.mehta).values(roster_role="resident"))
        await session.commit()
        booked = [visit.id for visit in visits]
        rao, mehta = staff(consultant.id), staff(resident.id)
    audit = KeptAudit()
    settings = ClinicSettingsService(session_factory)
    queue = OpdQueue(session_factory, settings, audit, entitlements=queue_plan(), clock=lambda: NOW)
    desk = DoctorDesk(session_factory, settings, audit, entitlements=queue_plan(), clock=lambda: NOW)
    for visit in booked:
        await queue.arrive(rao, visit, identifiers_confirmed=True, client=CLIENT)
    await queue.walk_in(
        rao, patient_id=walker, doctor_id=chain.rao, branch_id=chain.whitefield,
        identifiers_confirmed=True, client=CLIENT,
    )  # fmt: skip

    with pytest.raises(NotFound):
        await desk.call_next(
            staff(consultant.id, chain.koramangala), chain.rao, chain.whitefield, CLIENT, key=tap()
        )
    first_tap = tap()
    one = await desk.call_next(rao, chain.rao, chain.whitefield, CLIENT, key=first_tap)
    assert (one.label, one.status) == ("OPD-001", "called")
    # Security review: a retried tap with the same key answers the same token and calls nobody else.
    retried = await desk.call_next(rao, chain.rao, chain.whitefield, CLIENT, key=first_tap)
    assert (retried.token_id, retried.status) == (one.token_id, "called")
    with pytest.raises(NotFound):
        await desk.start(staff(consultant.id, chain.koramangala), one.token_id, CLIENT)
    await desk.start(mehta, one.token_id, CLIENT)
    async with session_factory() as session:
        token = await session.get_one(QueueToken, one.token_id)
        assert (token.pre_assessment_at, token.consultant_started_at) == (NOW, None), "AC2: no KPI stop"
    await desk.start(rao, one.token_id, CLIENT)
    async with session_factory() as session:
        assert not await his_consult_started(session, booked[0], NOW - timedelta(minutes=1))
        await session.commit()
        token = await session.get_one(QueueToken, one.token_id)
        assert (token.consultant_started_at, token.started_by_role, token.consultant_started_source) == (
            NOW,
            "consultant",
            "doctor_tap",
        )
    await desk.set_status(rao, one.token_id, "done", CLIENT)

    two = await desk.call_next(rao, chain.rao, chain.whitefield, CLIENT, key=tap())
    his_at = NOW - timedelta(minutes=2)
    async with session_factory() as session:
        assert await his_consult_started(session, booked[1], his_at)
        await session.commit()
    await desk.start(rao, two.token_id, CLIENT)
    async with session_factory() as session:
        token = await session.get_one(QueueToken, two.token_id)
        assert (token.consultant_started_at, token.consultant_started_source) == (his_at, "his"), "AC4"

    three = await desk.call_next(rao, chain.rao, chain.whitefield, CLIENT, key=tap())
    assert three.label == "OPD-003"
    assert (await desk.set_status(rao, three.token_id, "skip", CLIENT)).status == "skipped"
    assert (await desk.set_status(rao, three.token_id, "skip", CLIENT)).status == "skipped", "a repeat"
    board = await queue.board(rao, chain.whitefield, chain.rao)
    assert [e.token.token_id for e in board.with_doctor] == [two.token_id], "in consultation, after a reload"
    assert ([e.token.token_id for e in board.recall], board.waiting) == ([three.token_id], [])
    assert (await desk.set_status(rao, three.token_id, "recall", CLIENT)).status == "called"
    assert (await desk.set_status(rao, three.token_id, "skip", CLIENT)).status == "no_show", "AC3: left"
    with pytest.raises(Conflict):
        await desk.call_next(rao, chain.rao, chain.whitefield, CLIENT, key=tap())

    async with session_factory() as session:
        session.add(
            DoctorDelay(
                doctor_id=chain.rao, branch_id=chain.whitefield, service_date=NOW.date(), delay_minutes=15,
                reason_code="break", announced_by=consultant.id, announced_at=NOW - timedelta(minutes=1),
            )
        )  # fmt: skip
        await session.commit()
    with pytest.raises(QueuePaused):
        await desk.call_next(rao, chain.rao, chain.whitefield, CLIENT, key=tap())
    actions = [entry.action for entry in audit.entries]
    assert actions.count("queue.call_next") == 3
    assert actions.count("queue.start") == 3
    assert all(set(entry.args) <= {"token_id", "roster_role", "action", "from", "kind", "appointment_id"}
               for entry in audit.entries)  # fmt: skip
