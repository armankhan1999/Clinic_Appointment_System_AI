"""Rights requests: intake with the 90-day clock, verification first, the 20, 60 and 80-day reminders and
tenant isolation (E02-S04-AC1 to AC3 and AC7), with a controllable clock."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from clinic.compliance.app.privacy_mail import PrivacyMail
from clinic.compliance.app.rights import DUE, TARGET, TIMER_KIND, RightsDeadline, RightsRequests
from clinic.config import Settings
from clinic.shared.db.unit_of_work import UnitOfWork
from clinic.shared.errors import Forbidden, NotFound
from clinic.shared.tenancy import current_tenant
from clinic.shared.timers import Timer

from ..test_identity_tables import add_tenant_b
from ..test_tenant_foundation import TENANT_B_ID, schema_tx
from .test_consent_desk import person
from .test_privacy_settings import ORIGIN, KeptAudit, KeptMail, in_test_schema, principal, staff

Factory = async_sessionmaker[AsyncSession]
NOW = datetime(2031, 3, 3, 9, 30, tzinfo=UTC)
DPO = frozenset({"rights_requests.create", "rights_requests.manage", "tenant.read"})
DESK = frozenset({"rights_requests.create", "tenant.read"})


async def rows(sessions: Factory, sql: str, **values: object) -> list[tuple[object, ...]]:
    async with UnitOfWork(sessions, current_tenant()) as uow:
        await in_test_schema(uow)
        result = await uow.session.execute(text(sql), values)
        return [tuple(row) for row in result.all()] if sql.lstrip().startswith("select") else []


async def test_ac1_ac2_a_logged_request_gets_its_clock_timers_and_reference_and_waits_for_verification(
    session_factory: Factory,
) -> None:
    audit = KeptAudit()
    rights = RightsRequests(session_factory, audit, clock=lambda: NOW)
    desk = principal(await staff(session_factory, "desk@hospital.example"), "front_desk", DESK)
    person_id, holder_id = await person(session_factory, None)
    arrived = NOW - timedelta(days=2)

    by_email = await rights.log_by_staff(desk, "access", "email", person_id, ORIGIN, received_at=arrived)
    from_app = await rights.log_by_holder(
        holder_id, "correction", "web", person_id, ORIGIN, signed_in_with_otp=True
    )
    from_chat = await rights.log_by_holder(
        holder_id, "access", "telegram", None, ORIGIN, signed_in_with_otp=False
    )

    assert (by_email.kind, by_email.channel, by_email.received_at) == ("access", "email", arrived)
    assert (by_email.due_at, by_email.target_at) == (arrived + DUE, arrived + TARGET)
    assert by_email.reference.startswith("RR-")
    assert len({by_email.reference, from_app.reference, from_chat.reference}) == 3
    assert (by_email.status, from_app.status, from_chat.status) == (
        "awaiting_verification",
        "verified",
        "awaiting_verification",
    )
    timers = await rows(
        session_factory,
        "select job_kind, due_at from scheduled_jobs where subject_id = :id order by due_at",
        id=by_email.id,
    )
    assert timers == [(TIMER_KIND, arrived + timedelta(days=day)) for day in (20, 60, 80)]
    assert [entry.action for entry in audit.entries] == ["rights_request.logged"] * 3

    later = await rights.log_by_staff(
        desk, "erasure", "desk", None, ORIGIN, received_at=NOW + timedelta(days=1)
    )
    assert later.received_at == NOW  # a request cannot arrive in the future
    with pytest.raises(NotFound):  # a person the holder is not linked to
        await rights.log_by_holder(holder_id, "access", "web", uuid.uuid7(), ORIGIN, signed_in_with_otp=True)
    with pytest.raises(Forbidden):
        await rights.list(desk, page=1, page_size=50)


async def test_ac3_the_dpo_is_reminded_at_20_days_and_the_chain_admins_alerted_at_60_and_80(
    session_factory: Factory,
) -> None:
    rights = RightsRequests(session_factory, KeptAudit(), clock=lambda: NOW)
    dpo = principal(await staff(session_factory, "meena@hospital.example"), "data_protection_officer", DPO)
    await staff(session_factory, "owner@hospital.example", chain_admin=True)
    await rows(
        session_factory,
        "insert into privacy_contacts (role, name, email) "
        "values ('dpo', 'Meena Joshi', 'dpo@hospital.example')",
    )
    request = await rights.log_by_staff(dpo, "access", "desk", None, ORIGIN)
    closed = await rights.log_by_staff(dpo, "grievance", "post", None, ORIGIN)
    await rows(session_factory, "update rights_requests set status = 'closed' where id = :id", id=closed.id)
    mail = KeptMail()
    deadline = RightsDeadline(PrivacyMail(mail), KeptAudit())

    async def fire(request_id: uuid.UUID, day: int) -> list[str]:
        mail.sent.clear()
        timer = Timer(TIMER_KIND, None, "rights_request", request_id, NOW + timedelta(days=day))
        async with UnitOfWork(session_factory, current_tenant()) as uow:
            await deadline(timer, uow)
        return sorted(m.to for m in mail.sent)

    assert await fire(request.id, 20) == ["dpo@hospital.example"]
    assert await fire(request.id, 20) == []  # a retried timer of the same day does not repeat itself
    assert await fire(request.id, 60) == ["dpo@hospital.example", "owner@hospital.example"]
    assert await fire(request.id, 80) == ["dpo@hospital.example", "owner@hospital.example"]
    assert request.reference in mail.sent[0].subject
    assert await fire(closed.id, 20) == []
    shown = await rights.get(dpo, request.id)
    assert shown.escalation_level == 3
    assert [event.event for event in shown.events] == [
        "logged",
        "reminded_day_20",
        "reminded_day_60",
        "reminded_day_80",
    ]


async def test_ac7_the_dpo_sees_only_their_hospitals_requests(
    settings: Settings, session_factory: Factory, migrator_engine: AsyncEngine
) -> None:
    rights = RightsRequests(session_factory, KeptAudit(), clock=lambda: NOW)
    dpo = principal(await staff(session_factory, "meena@hospital.example"), "data_protection_officer", DPO)
    mine = await rights.log_by_staff(dpo, "access", "desk", None, ORIGIN)
    schema = settings.db_test_schema
    await add_tenant_b(migrator_engine, schema)
    theirs = uuid.uuid7()
    async with schema_tx(migrator_engine, schema, TENANT_B_ID) as conn:
        await conn.execute(
            text(
                "insert into rights_requests (tenant_id, id, reference, kind, channel, due_at, target_at) "
                "values (:t, :id, 'RR-THEIRS', 'access', 'desk', now() + interval '90 days', now())"
            ),
            {"t": TENANT_B_ID, "id": theirs},
        )

    listed = await rights.list(dpo, page=1, page_size=50)
    assert [view.id for view in listed.items] == [mine.id]
    with pytest.raises(NotFound):
        await rights.get(dpo, theirs)
