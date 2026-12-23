"""E01-S06-AC3 and AC4 (E01-S06-T02), with the security review of the ticket move, on a controllable clock.

North Hospital's Koramangala clinic is a separate legal entity in the record-group cases (../hospitals.py).
The escalation SMS is not connected yet (no staff SMS sender or DLT template), so AC3 is checked for the
console state and the audit row only.
"""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from clinic.channels.app.alerts import raise_emergency
from clinic.channels.app.escalation import KIND, EmergencyEscalation, escalation_key
from clinic.channels.infra.models import Conversation
from clinic.compliance.infra.audit_log import SqlAuditWriter
from clinic.db.models import ScheduledJob
from clinic.identity.app.staff_auth import staff_context
from clinic.services.staff_ops import OperationRefusedError
from clinic.shared.db.unit_of_work import UnitOfWork
from clinic.shared.events import TIMER_FIRED
from clinic.shared.messaging.envelope import Envelope
from clinic.shared.tenancy import current_tenant, tenant_scope
from clinic.shared.timers import Timers

from ..hospitals import Hospitals, hospitals
from ..test_staff_sign_in_api import world
from .chats import chat, desk_ops, person, ticket

__all__ = ["hospitals", "world"]

T0 = datetime(2031, 1, 6, 4, 30, tzinfo=UTC)
REASON = "Patient wants the Koramangala physiotherapy desk"


async def test_ac3_an_unacknowledged_alert_escalates_after_two_minutes_and_an_acknowledged_one_never(
    hospitals: Hospitals,
) -> None:
    north = hospitals.world.north
    late_chat, seen_chat = await chat(hospitals, "whitefield"), await chat(hospitals, "whitefield")
    audit = SqlAuditWriter(b"test-secret")
    desk = await hospitals.principal("front_desk_executive", "whitefield")
    timers = Timers({KIND: EmergencyEscalation(clock=lambda: T0 + timedelta(minutes=2))})
    with tenant_scope(staff_context(north, desk.user_id)):
        async with UnitOfWork(hospitals.factory, current_tenant()) as uow:
            late = await raise_emergency(
                uow, audit, await uow.session.get_one(Conversation, late_chat), "chest_pain", now=T0
            )
            seen = await raise_emergency(
                uow, audit, await uow.session.get_one(Conversation, seen_chat), "chest_pain", now=T0
            )
        assert late is not None
        assert seen is not None
        await desk_ops(hospitals, T0 + timedelta(minutes=1)).acknowledge_alert(desk, seen)
        async with UnitOfWork(hospitals.factory, current_tenant()) as uow:
            assert await timers.fire_due(uow, T0 + timedelta(minutes=1, seconds=59)) == 0
        async with UnitOfWork(hospitals.factory, current_tenant()) as uow:
            assert await timers.fire_due(uow, T0 + timedelta(minutes=2)) == 1
        async with UnitOfWork(hospitals.factory, current_tenant()) as uow:
            jobs = {
                job.idempotency_key: (job.id, job.status, job.due_at)
                for job in await uow.session.scalars(
                    select(ScheduledJob).where(ScheduledJob.job_kind == KIND)
                )
            }
        fired, _, due = jobs[escalation_key(late)]
        async with UnitOfWork(hospitals.factory, current_tenant()) as uow:
            await timers.run(
                Envelope(
                    event_id=uuid.uuid7(),
                    type=TIMER_FIRED.type,
                    version=1,
                    tenant_id=north,
                    occurred_at=T0,
                    aggregate_type="scheduled_job",
                    aggregate_id=fired,
                    traceparent=None,
                    payload={"scheduled_job_id": str(fired)},
                ),
                uow,
            )
        panel = await desk_ops(hospitals, T0 + timedelta(minutes=3)).attention(desk)
    assert (due, jobs[escalation_key(seen)][1]) == (T0 + timedelta(minutes=2), "cancelled")
    [shown] = panel.alerts
    assert (shown.id, shown.escalated_at, shown.branch_name) == (
        late,
        T0 + timedelta(minutes=2),
        "Whitefield",
    )
    [escalated] = await hospitals.audit(north, "emergency_alert.escalated")
    assert escalated == {
        "alert_id": str(late),
        "branch_id": str(hospitals.ids["whitefield"]),
        "sms": "not_connected",
    }


async def test_ac4_a_ticket_and_its_chat_move_to_koramangala_and_the_move_is_audited(
    hospitals: Hospitals,
) -> None:
    """AC4; the security review: the chat moves with the ticket in the same transaction."""
    north = hospitals.world.north
    patient = await person(hospitals, "+919812345611")
    conversation = await chat(hospitals, "whitefield", patient)
    moved = await ticket(hospitals, "whitefield", patient=patient, conversation=conversation)
    whitefield = await hospitals.principal("front_desk_executive", "whitefield")
    koramangala = await hospitals.principal("front_desk_executive", "koramangala")
    ops = desk_ops(hospitals, T0)
    with tenant_scope(staff_context(north, whitefield.user_id)):
        answer = await ops.move_ticket(whitefield, moved, hospitals.ids["koramangala"], REASON)
        assert [t.id for t in (await ops.attention(whitefield)).tickets] == []
        with pytest.raises(OperationRefusedError) as gone:  # no longer in Whitefield's reach
            await ops.move_ticket(whitefield, moved, hospitals.ids["whitefield"], REASON)
        [arrived] = (await ops.attention(koramangala)).tickets
    assert (answer["branch_id"], gone.value.code) == (hospitals.ids["koramangala"], "NOT_FOUND")
    assert (arrived.id, arrived.branch_name) == (moved, "Koramangala")
    [chat_row] = await hospitals.run(
        north, "select branch_id, work_queue_id from conversations where id = :id", id=conversation
    )
    assert (chat_row.branch_id, chat_row.work_queue_id) == (hospitals.ids["koramangala"], None)
    [audit] = await hospitals.audit(north, "handoff.moved")
    assert audit["from_branch_id"] == str(hospitals.ids["whitefield"])
    assert audit["to_branch_id"] == str(hospitals.ids["koramangala"])
    assert REASON not in str(audit)
    assert len(audit["reason_sha256"]) == 64


async def test_a_ticket_never_moves_into_another_record_group_unless_records_are_shared(
    hospitals: Hospitals,
) -> None:
    """Security review: Koramangala is another legal entity, so neither a person's ticket nor a ticket of a
    Whitefield chat whose person is unknown may go there; once the chain shares records, both may."""
    north = hospitals.world.north
    await hospitals.run(north, "update branches set legal_entity_code = 'kor_llp' where code = 'koramangala'")
    patient = await person(hospitals, "+919812345612")
    of_person = await ticket(hospitals, "whitefield", patient=patient, conversation=None)
    unknown = await ticket(
        hospitals, "whitefield", patient=None, conversation=await chat(hospitals, "whitefield")
    )
    chain_desk = await hospitals.principal("front_desk_executive")  # every branch
    ops = desk_ops(hospitals, T0)
    with tenant_scope(staff_context(north, chain_desk.user_id)):
        for each in (of_person, unknown):
            with pytest.raises(OperationRefusedError) as refused:
                await ops.move_ticket(chain_desk, each, hospitals.ids["koramangala"], REASON)
            assert refused.value.code == "NOT_FOUND"
        targets = [branch.name for branch in await ops.move_targets(chain_desk, of_person)]
        moved = await ops.move_ticket(chain_desk, of_person, hospitals.ids["main"], REASON)
        assert (targets, moved["status"]) == (["Main"], "open")  # Whitefield is where it is
        await hospitals.run(
            north,
            "update clinic_settings set settings_doc = settings_doc "
            "|| jsonb_build_object('share_patient_record_across_branches', true)",
        )
        for each in (of_person, unknown):
            await ops.move_ticket(chain_desk, each, hospitals.ids["koramangala"], REASON)
    rows = await hospitals.run(
        north, "select branch_id from handoff_tickets where id in (:a, :b)", a=of_person, b=unknown
    )
    assert {row.branch_id for row in rows} == {hospitals.ids["koramangala"]}


async def test_a_ticket_with_no_branch_cannot_pull_a_chat_of_another_record_group(
    hospitals: Hospitals,
) -> None:
    """Security review: the ticket has no branch, but its chat is Koramangala's (another legal entity).
    A Whitefield desk sees the ticket, yet may neither move it into its own group nor take a chat it does not
    reach; a Koramangala desk may route it within Koramangala's group."""
    north = hospitals.world.north
    await hospitals.run(north, "update branches set legal_entity_code = 'kor_llp' where code = 'koramangala'")
    conversation = await chat(hospitals, "koramangala")
    unrouted = await ticket(hospitals, None, patient=None, conversation=conversation)
    whitefield = await hospitals.principal("front_desk_executive", "whitefield")
    chain = await hospitals.principal("front_desk_executive")
    koramangala = await hospitals.principal("front_desk_executive", "koramangala")
    ops = desk_ops(hospitals, T0)
    with tenant_scope(staff_context(north, whitefield.user_id)):
        for who in (whitefield, chain):
            with pytest.raises(OperationRefusedError) as refused:
                await ops.move_ticket(who, unrouted, hospitals.ids["whitefield"], REASON)
            assert refused.value.code == "NOT_FOUND"
        moved = await ops.move_ticket(koramangala, unrouted, hospitals.ids["koramangala"], REASON)
    assert moved["branch_id"] == hospitals.ids["koramangala"]
    [chat_row] = await hospitals.run(
        north, "select branch_id from conversations where id = :id", id=conversation
    )
    assert chat_row.branch_id == hospitals.ids["koramangala"]
