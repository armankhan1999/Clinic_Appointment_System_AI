"""Waiting-hall screens against Postgres with row-level security on (E13-S04-AC1, AC2, AC4): the code works
once and only for 10 minutes, a paired screen cannot be re-coded, revoking clears its token, only hashes are
stored, another branch's admin gets 404 and the front desk 403. The TV finds its tenant through the 0057
lookups, reads only the calls of its rooms (labels, rooms and states, nothing of a sensitive department),
and is refused the same way before pairing and after a revoke; Call next puts the doctor's room on the
token. Sensitive departments fail closed: a token without a department whose doctor is in one, a token in
one, and a token whose department cannot be told are all left out."""

import re
import uuid
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from clinic.config import Settings
from clinic.identity.app.access import Access, RoleGrant, SessionFacts, StaffPrincipal
from clinic.org.infra.models import BranchDepartment, DoctorBranch, DoctorDepartment
from clinic.scheduling.app.displays import CalledToken, Displays, device_token_hash
from clinic.scheduling.app.queue_desk import DoctorDesk
from clinic.scheduling.infra.display_lookup import SqlDisplayLookup
from clinic.scheduling.infra.models import DisplayDevice, QueueToken
from clinic.services.clinic_settings import ClinicSettingsService
from clinic.shared.errors import FeatureNotInPlan, Forbidden, NotFound, Unauthenticated, ValidationProblem
from clinic.shared.tenancy import current_tenant

from .chain import build_chain, queue_plan
from .test_doctor_desk import CLIENT, NOW, KeptAudit, staff, tap

Factory = async_sessionmaker[AsyncSession]
pytestmark = pytest.mark.usefixtures("seeded_platform")


MANAGE = frozenset({"queue.displays.manage"})


def admin(branch: uuid.UUID, permissions: frozenset[str] = MANAGE) -> StaffPrincipal:
    now = datetime.now(UTC)
    return StaffPrincipal(
        uuid.uuid7(), "ba", "Branch admin", "admin", uuid.uuid7(), current_tenant().tenant_id,
        Access([RoleGrant("branch_admin", permissions, branch)]),
        SessionFacts("passkey", now + timedelta(hours=8), mfa_at=now),
    )  # fmt: skip


async def stored(session_factory: Factory, device_id: uuid.UUID) -> DisplayDevice:
    async with session_factory() as session:
        device = await session.scalar(select(DisplayDevice).where(DisplayDevice.id == device_id))
        assert device is not None
        return device


async def test_a_screen_pairs_once_with_a_fresh_code_and_stops_when_revoked(session_factory: Factory) -> None:
    chain = await build_chain(session_factory, patients=0)
    clock = [NOW]
    audit = KeptAudit()
    settings = ClinicSettingsService(session_factory)
    displays = Displays(
        session_factory, audit, entitlements=queue_plan(), clock=lambda: clock[0], settings=settings
    )
    ba = admin(chain.whitefield)

    key = tap()
    screen = await displays.create(ba, chain.whitefield, "Hall A", ["14", "15", "14"], CLIENT, key=key)
    assert (screen.status, screen.rooms) == ("pairing", ("14", "15"))
    assert screen.display_path == f"/queue/display/{screen.device_id}"
    again = await displays.create(ba, chain.whitefield, "Hall A", ["14", "15", "14"], CLIENT, key=key)
    assert again.device_id == screen.device_id, "a retried create answers the first screen"
    assert len(await displays.list(ba, None)) == 1

    first = await displays.issue_code(screen.device_id)
    assert re.fullmatch(r"[0-9]{6}", first.code)
    assert first.expires_at == NOW + timedelta(minutes=10)
    second = await displays.issue_code(screen.device_id)  # the TV asked again: the first code is dead
    row = await stored(session_factory, screen.device_id)
    assert row.device_token_hash == device_token_hash(second.device_token), "only the token's hash is kept"
    assert row.pairing_code_hash is not None
    assert len(row.pairing_code_hash) == 32

    with pytest.raises(ValidationProblem):
        await displays.pair(ba, screen.device_id, f"{(int(second.code) + 1) % 1_000_000:06d}", CLIENT)
    if first.code != second.code:
        with pytest.raises(ValidationProblem):  # the second request replaced it
            await displays.pair(ba, screen.device_id, first.code, CLIENT)

    outsider = admin(chain.koramangala)
    with pytest.raises(NotFound):
        await displays.pair(outsider, screen.device_id, second.code, CLIENT)
    with pytest.raises(NotFound):
        await displays.revoke(outsider, screen.device_id, CLIENT)
    assert await displays.list(outsider, None) == [], "another branch's admin sees none of its screens"
    desk = admin(chain.whitefield, frozenset({"queue.read", "queue.operate"}))
    with pytest.raises(Forbidden):
        await displays.pair(desk, screen.device_id, second.code, CLIENT)
    off = Displays(
        session_factory, audit, entitlements=queue_plan(on=False), clock=lambda: clock[0], settings=settings
    )
    with pytest.raises(FeatureNotInPlan):
        await off.pair(ba, screen.device_id, second.code, CLIENT)

    clock[0] = NOW + timedelta(minutes=10)
    with pytest.raises(ValidationProblem):  # expired at exactly 10 minutes
        await displays.pair(ba, screen.device_id, second.code, CLIENT)
    fresh = await displays.issue_code(screen.device_id)
    paired = await displays.pair(ba, screen.device_id, fresh.code, CLIENT)
    assert (paired.status, paired.paired_at) == ("active", clock[0])
    with pytest.raises(ValidationProblem):  # the code works once
        await displays.pair(ba, screen.device_id, fresh.code, CLIENT)
    with pytest.raises(NotFound):  # a paired screen cannot be given a new token by asking again
        await displays.issue_code(screen.device_id)
    row = await stored(session_factory, screen.device_id)
    assert (row.pairing_code_hash, row.device_token_hash) == (None, device_token_hash(fresh.device_token))

    await displays.revoke(ba, screen.device_id, CLIENT)
    await displays.revoke(ba, screen.device_id, CLIENT)  # a repeat writes nothing
    row = await stored(session_factory, screen.device_id)
    assert (row.status, row.device_token_hash) == ("revoked", None)
    assert [each.action for each in audit.entries] == ["display.create", "display.pair", "display.revoke"]
    assert audit.entries[0].args["rooms"] == ["14", "15"]


DAY = NOW.astimezone(ZoneInfo("Asia/Kolkata")).date()


def token(patient: uuid.UUID, branch: uuid.UUID, label: str, number: int, **columns: object) -> QueueToken:
    called = columns.pop("status", "called") == "called"
    return QueueToken(
        branch_id=branch, patient_id=patient, service_date=DAY, token_label=label, sequence_no=number,
        kind="walk_in", arrived_opd_at=NOW - timedelta(minutes=30), status="called" if called else "waiting",
        called_at=NOW - timedelta(minutes=number) if called else None, **columns,
    )  # fmt: skip


async def test_a_paired_tv_reads_only_its_rooms_calls_and_is_refused_after_a_revoke(
    session_factory: Factory, settings: Settings
) -> None:
    chain = await build_chain(session_factory, patients=4)
    first, second, third, fourth = chain.patients
    lookup = SqlDisplayLookup(session_factory, settings.db_test_schema)
    displays = Displays(
        session_factory, KeptAudit(), entitlements=queue_plan(), clock=lambda: NOW,
        settings=ClinicSettingsService(session_factory), lookup=lookup,
    )  # fmt: skip
    ba = admin(chain.whitefield)
    hall = await displays.create(ba, chain.whitefield, "Hall A", ["14"], CLIENT, key=tap())
    branch = await displays.create(ba, chain.whitefield, "Entrance", [], CLIENT, key=tap())

    assert await displays.waiting_screen(hall.device_id) == current_tenant().tenant_id
    with pytest.raises(NotFound):
        await displays.waiting_screen(uuid.uuid7())
    issued = await displays.issue_code(hall.device_id)
    for refused in (None, "", "x" * 101, "not-a-token", issued.device_token):  # unpaired: the same refusal
        with pytest.raises(Unauthenticated):
            await displays.paired_screen(refused)
    await displays.pair(ba, hall.device_id, issued.code, CLIENT)
    with pytest.raises(NotFound):  # a paired screen's id tells a stranger nothing
        await displays.waiting_screen(hall.device_id)
    screen = await displays.paired_screen(issued.device_token)
    assert (screen.tenant_id, screen.device_id) == (current_tenant().tenant_id, hall.device_id)
    entrance = await displays.issue_code(branch.device_id)
    await displays.pair(ba, branch.device_id, entrance.code, CLIENT)
    whole = await displays.paired_screen(entrance.device_token)

    async with session_factory() as session:
        # Cardiology is sensitive at Whitefield. Dr Kumar's primary department is cardiology, Dr Rao's ortho;
        # Dr Mehta's primary is ortho and he also sits in cardiology.
        session.add(
            BranchDepartment(branch_id=chain.whitefield, department_id=chain.cardio, is_sensitive=True)
        )
        session.add(DoctorDepartment(doctor_id=chain.mehta, department_id=chain.cardio, is_primary=False))
        wf = chain.whitefield
        session.add_all([
            token(first, wf, "OPD-001", 1, room="14", doctor_id=chain.rao),
            token(second, wf, "OPD-002", 2, room="15", doctor_id=chain.rao),
            token(third, wf, "OPD-003", 3, room="14", doctor_id=chain.kumar),
            token(first, wf, "OPD-005", 5, room="14", doctor_id=chain.rao, department_id=chain.cardio),
            token(second, wf, "OPD-006", 6, room="14"),
            token(third, wf, "OPD-007", 7, room="14", doctor_id=chain.mehta, department_id=chain.ortho),
            token(fourth, wf, "OPD-004", 4, status="waiting", doctor_id=chain.rao),
        ])  # fmt: skip
        await session.execute(
            update(DoctorBranch)
            .where(DoctorBranch.doctor_id == chain.rao, DoctorBranch.branch_id == chain.whitefield)
            .values(room="14")
        )
        await session.commit()
    assert set(CalledToken.__dataclass_fields__) == {"label", "room", "status", "called_at"}, "no names"
    feed = await displays.feed(screen)
    assert (feed.name, feed.rooms) == ("Hall A", ("14",))
    # OPD-003: no department, doctor in cardiology; OPD-005: in cardiology; OPD-006: no department or doctor;
    # OPD-007: in ortho, but its doctor also sits in cardiology.
    assert [(each.label, each.room) for each in feed.called] == [("OPD-001", "14")], (
        "room 14, nothing sensitive"
    )
    assert [each.label for each in (await displays.feed(whole)).called] == ["OPD-001", "OPD-002"]

    desk = DoctorDesk(
        session_factory, ClinicSettingsService(session_factory), KeptAudit(), entitlements=queue_plan(),
        clock=lambda: NOW,
    )  # fmt: skip
    called = await desk.call_next(staff(uuid.uuid7()), chain.rao, chain.whitefield, CLIENT, key=tap())
    assert (called.label, called.room) == ("OPD-004", "14"), "Call next names the doctor's room"
    assert [each.label for each in (await displays.feed(screen)).called] == ["OPD-004", "OPD-001"]
    assert (await stored(session_factory, hall.device_id)).last_seen_at == NOW

    await displays.revoke(ba, hall.device_id, CLIENT)
    with pytest.raises(Unauthenticated):
        await displays.paired_screen(issued.device_token)
    with pytest.raises(Unauthenticated):  # a stream that holds the screen stops at its next read
        await displays.feed(screen)
    assert (await displays.feed(whole)).called, "the other screen keeps working"


async def test_a_token_without_a_department_shows_only_where_the_branch_marks_none_sensitive(
    session_factory: Factory, settings: Settings
) -> None:
    """D-97 (the user's decision of 31 Dec 2026): a call whose department cannot be told shows while the
    branch marks no department sensitive, and is left out as soon as one is; a call in a known, ordinary
    department keeps showing."""
    chain = await build_chain(session_factory, patients=2)
    first, second = chain.patients
    lookup = SqlDisplayLookup(session_factory, settings.db_test_schema)
    displays = Displays(
        session_factory, KeptAudit(), entitlements=queue_plan(), clock=lambda: NOW,
        settings=ClinicSettingsService(session_factory), lookup=lookup,
    )  # fmt: skip
    ba = admin(chain.koramangala)
    made = await displays.create(ba, chain.koramangala, "Koramangala hall", [], CLIENT, key=tap())
    issued = await displays.issue_code(made.device_id)
    await displays.pair(ba, made.device_id, issued.code, CLIENT)
    screen = await displays.paired_screen(issued.device_token)
    kor = chain.koramangala
    async with session_factory() as session:
        session.add_all([
            token(first, kor, "OPD-001", 1, room="3"),  # no department and no doctor: cannot be told
            token(second, kor, "OPD-002", 2, room="4", doctor_id=chain.mehta, department_id=chain.ortho),
        ])  # fmt: skip
        await session.commit()
    labels = [each.label for each in (await displays.feed(screen)).called]
    assert labels == ["OPD-001", "OPD-002"], "nothing at Koramangala is sensitive, so the unknown call shows"

    async with session_factory() as session:
        session.add(BranchDepartment(branch_id=kor, department_id=chain.cardio, is_sensitive=True))
        await session.commit()
    labels = [each.label for each in (await displays.feed(screen)).called]
    assert labels == ["OPD-002"], "with a sensitive department at the branch, the unknown call is left out"
