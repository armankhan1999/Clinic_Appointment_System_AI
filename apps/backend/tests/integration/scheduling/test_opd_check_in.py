"""OPD check-in (E13-S01): two identifiers first (AC4), one token per visit however often it is tapped (AC3),
walk-ins in the same sequence and the 2 : 1 call order (AC1, AC2), out-of-reach visits are 404, and the
audit row holds ids only (AC6)."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from clinic.db.models import Appointment
from clinic.identity.app.access import Access, RoleGrant, SessionFacts, StaffPrincipal
from clinic.identity.app.staff_auth import Client
from clinic.scheduling.app.queue import IdentifiersRequired, OpdQueue
from clinic.scheduling.infra.models import QueueToken
from clinic.services.clinic_settings import ClinicSettingsService
from clinic.shared.errors import NotFound
from clinic.shared.ports import AuditEntry
from clinic.shared.tenancy import current_tenant

from .chain import build_chain

Factory = async_sessionmaker[AsyncSession]
pytestmark = pytest.mark.usefixtures("seeded_platform")
ARRIVED = datetime(2031, 3, 17, 4, 20, tzinfo=UTC)  # Monday 09:50 in Bengaluru
CLIENT = Client(ip="203.0.113.5", user_agent="check-in-test")


class KeptAudit:
    def __init__(self) -> None:
        self.entries: list[AuditEntry] = []

    def write(self, session: AsyncSession, entry: AuditEntry) -> None:
        self.entries.append(entry)


def desk(branch: uuid.UUID | None = None) -> StaffPrincipal:
    now = datetime.now(UTC)
    grant = RoleGrant("receptionist", frozenset({"appointments.arrive", "queue.read"}), branch)
    return StaffPrincipal(
        uuid.uuid7(), "desk", "Desk", "receptionist", uuid.uuid7(), current_tenant().tenant_id,
        Access([grant]), SessionFacts("passkey", now + timedelta(hours=8), mfa_at=now),
    )  # fmt: skip


async def test_check_in_needs_two_identifiers_and_issues_one_token_per_visit_in_call_order(
    session_factory: Factory,
) -> None:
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
        session.add_all(visits)
        await session.commit()
        booked = [visit.id for visit in visits]
    audit = KeptAudit()
    queue = OpdQueue(session_factory, ClinicSettingsService(session_factory), audit, clock=lambda: ARRIVED)
    staff = desk()

    with pytest.raises(IdentifiersRequired):
        await queue.arrive(staff, booked[0], identifiers_confirmed=False, client=CLIENT)
    async with session_factory() as session:
        assert await session.scalar(select(func.count()).select_from(QueueToken)) == 0, "AC4: nothing written"

    token, new = await queue.arrive(staff, booked[0], identifiers_confirmed=True, client=CLIENT)
    again, again_new = await queue.arrive(staff, booked[0], identifiers_confirmed=True, client=CLIENT)
    later, _ = await queue.arrive(staff, booked[1], identifiers_confirmed=True, client=CLIENT)
    walk_in, _ = await queue.walk_in(
        staff, patient_id=walker, doctor_id=chain.rao, branch_id=chain.whitefield,
        identifiers_confirmed=True, client=CLIENT,
    )  # fmt: skip
    walk_in_again, walk_in_new = await queue.walk_in(
        staff, patient_id=walker, doctor_id=chain.rao, branch_id=chain.whitefield,
        identifiers_confirmed=True, client=CLIENT,
    )  # fmt: skip

    assert (new, token.label, token.arrived_opd_at, token.kind) == (True, "OPD-001", ARRIVED, "appointment")
    assert (again.token_id, again_new) == (token.token_id, False), "AC3: the same token, nothing new"
    assert (later.label, walk_in.label, walk_in.kind) == ("OPD-002", "OPD-003", "walk_in")
    assert (walk_in_again.token_id, walk_in_new) == (walk_in.token_id, False)
    order = await queue.waiting(staff, chain.whitefield, chain.rao)
    assert [(entry.position, entry.token.label) for entry in order] == [
        (1, "OPD-001"),
        (2, "OPD-002"),
        (3, "OPD-003"),
    ], "two booked patients, then the walk-in"
    assert [entry.action for entry in audit.entries] == ["queue.check_in"] * 3
    people = {str(person) for person in chain.patients}
    assert not any(person in str(entry.args) for entry in audit.entries for person in people), "AC6"

    with pytest.raises(NotFound):
        await queue.arrive(desk(chain.koramangala), booked[1], identifiers_confirmed=True, client=CLIENT)
