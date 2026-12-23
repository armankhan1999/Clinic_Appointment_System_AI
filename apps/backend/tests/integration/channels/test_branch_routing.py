"""E01-S06-AC1, AC2 and AC5 (E01-S06-T01): alerts and tickets reach the staff of their branch, and a chat with
no branch hands off to the tenant's central queue marked 'Branch not chosen'."""

import uuid
from datetime import UTC, datetime

import pytest

from clinic.channels.app.alerts import raise_emergency
from clinic.channels.app.inbox import open_handoff
from clinic.channels.infra.models import Conversation
from clinic.compliance.infra.audit_log import SqlAuditWriter
from clinic.identity.app.staff_auth import staff_context
from clinic.services.staff_ops import OperationRefusedError
from clinic.shared.db.unit_of_work import UnitOfWork
from clinic.shared.tenancy import current_tenant, tenant_scope

from ..hospitals import TENANT, Hospitals, hospitals, pointers
from ..test_staff_sign_in_api import world
from .chats import chat, desk_ops

__all__ = ["hospitals", "world"]

NOW = datetime(2031, 1, 6, 4, 30, tzinfo=UTC)
AUDIT = SqlAuditWriter(b"test-secret")


async def test_ac1_ac5_a_whitefield_alert_reaches_whitefield_and_chain_staff_only(
    hospitals: Hospitals,
) -> None:
    north = hospitals.world.north
    conversation = await chat(hospitals, "whitefield")
    whitefield = await hospitals.principal("front_desk_executive", "whitefield")
    koramangala = await hospitals.principal("front_desk_executive", "koramangala")
    chain = await hospitals.principal("front_desk_executive")
    ops = desk_ops(hospitals, NOW)
    with tenant_scope(staff_context(north, whitefield.user_id)):
        async with UnitOfWork(hospitals.factory, current_tenant()) as uow:
            alert = await raise_emergency(
                uow, AUDIT, await uow.session.get_one(Conversation, conversation), "chest_pain", now=NOW
            )
        seen = {
            name: [each.id for each in (await ops.attention(who)).alerts]
            for name, who in (("whitefield", whitefield), ("koramangala", koramangala), ("chain", chain))
        }
        with pytest.raises(OperationRefusedError) as by_id:  # AC5: another branch's alert by id
            await ops.acknowledge_alert(koramangala, alert or uuid.uuid7())
    assert seen == {"whitefield": [alert], "koramangala": [], "chain": [alert]}
    assert by_id.value.code == "NOT_FOUND"


async def test_ac2_a_chat_with_no_branch_hands_off_to_the_central_queue(hospitals: Hospitals) -> None:
    north, queue, branch_queue = hospitals.world.north, uuid.uuid7(), uuid.uuid7()
    await hospitals.run(
        north,
        "insert into work_queues (id, branch_id, name, kind) values (:central, null, 'Central desk', "
        "'contact_centre'), (:branch_queue, :whitefield, 'Whitefield desk', 'front_desk')",
        central=queue,
        branch_queue=branch_queue,
        whitefield=hospitals.ids["whitefield"],
    )
    refused = await hospitals.patch(TENANT, {"handoff_central_queue_id": str(branch_queue)})
    assert refused.status_code == 422, refused.text
    assert pointers(refused) == {"/handoff_central_queue_id": "not_a_central_queue"}
    saved = await hospitals.patch(TENANT, {"handoff_central_queue_id": str(queue)})
    assert saved.status_code == 200, saved.text
    assert saved.json()["settings"]["handoff.central_queue_id"]["value"] == str(queue)

    nowhere, at_whitefield = await chat(hospitals, None), await chat(hospitals, "whitefield")
    koramangala = await hospitals.principal("front_desk_executive", "koramangala")
    with tenant_scope(staff_context(north, koramangala.user_id)):
        async with UnitOfWork(hospitals.factory, current_tenant()) as uow:
            central = await open_handoff(uow, AUDIT, nowhere, "patient_requested", now=NOW)
            local = await open_handoff(uow, AUDIT, at_whitefield, "patient_requested", now=NOW)
        panel = await desk_ops(hospitals, NOW).attention(koramangala)
    rows = {
        row.id: (row.branch_id, row.work_queue_id)
        for row in await hospitals.run(north, "select id, branch_id, work_queue_id from handoff_tickets")
    }
    assert rows == {central: (None, queue), local: (hospitals.ids["whitefield"], None)}
    # Shown to every desk that may settle tickets, with no branch: 'Branch not chosen' on the console.
    assert [(t.id, t.branch_id, t.patient) for t in panel.tickets] == [(central, None, None)]
