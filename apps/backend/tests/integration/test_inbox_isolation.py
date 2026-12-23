"""A conversation is read and answered only inside its tenant and the caller's branches (E10-S07-AC5, CTL-15,
CTL-16): another tenant's or another branch's conversation is 404, the same as one that does not exist, and
the miss is logged as security.cross_tenant_denied. Claim is first-wins and stops the assistant (E03-S05-AC3).

Real database, the real Inbox; the conversation is made as tenant 1 by test_consent_at_send's helpers.
"""

import uuid
from typing import Any

import pytest
from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from clinic.channels.app.channel_accounts import ChannelAccounts
from clinic.channels.app.inbox import Inbox
from clinic.channels.domain.errors import ConversationClaimed, ConversationNotClaimed
from clinic.channels.infra.models import ChannelAccount, Conversation, Message
from clinic.channels.infra.telegram import TelegramBotApi
from clinic.compliance.infra.audit_log import SqlAuditWriter
from clinic.db.models import AuditLog, StaffUser
from clinic.identity.app.access import Access, RoleGrant, StaffPrincipal
from clinic.shared.db.unit_of_work import UnitOfWork
from clinic.shared.errors import NotFound
from clinic.shared.origin import Origin
from clinic.shared.tenancy import TENANT_1_MAIN_BRANCH_ID, Actor, TenantContext, current_tenant, tenant_scope

from .test_consent_at_send import World, _tenant, world
from .test_tenant_foundation import TENANT_B_ID

ORIGIN = Origin(ip="203.0.113.7", user_agent="isolation-test")
INBOX_PERMISSIONS = frozenset({"conversations.read", "conversations.reply"})


def staff(
    branch: uuid.UUID | None, *, tenant: uuid.UUID | None = None, user: uuid.UUID | None = None
) -> StaffPrincipal:
    grant = RoleGrant("front_desk", INBOX_PERMISSIONS, branch)
    return StaffPrincipal(
        user or uuid.uuid7(),
        "riya",
        "Riya Sen",
        "receptionist",
        uuid.uuid7(),
        tenant or current_tenant().tenant_id,
        Access([grant]),
    )


async def conversation_at_main_branch(w: World) -> uuid.UUID:
    message_id = await w.notice(
        "telegram", kind="reminder", reason="reminder", urgency="normal", chain=["telegram"], status="queued"
    )
    async with UnitOfWork(w.factory, current_tenant()) as uow:
        found = await uow.session.scalar(select(Message.conversation_id).where(Message.id == message_id))
        assert found is not None
        await uow.session.execute(
            update(Conversation).where(Conversation.id == found).values(branch_id=TENANT_1_MAIN_BRANCH_ID)
        )
        return found


def inbox(w: World, denied: list[dict[str, Any]]) -> Inbox:
    def security_log(event: str, **fields: Any) -> None:
        denied.append({"event": event, **fields})

    return Inbox(
        w.factory, w.crypto, w.outbound, SqlAuditWriter(b"made-up-audit-key"), b"made-up-cursor-secret",
        security_log=security_log,
    )  # fmt: skip


@pytest.fixture
async def setup(session_factory: async_sessionmaker[AsyncSession]) -> tuple[World, uuid.UUID]:
    w = await world(session_factory)
    return w, await conversation_at_main_branch(w)


async def test_staff_of_the_branch_read_the_transcript(setup: tuple[World, uuid.UUID]) -> None:
    w, conversation = setup
    view = await inbox(w, []).conversation(staff(TENANT_1_MAIN_BRANCH_ID), conversation, ORIGIN)
    assert view.id == conversation
    assert [line.text for line in view.messages] == ["Your visit is at 10:30."]


async def test_another_branch_gets_404_and_the_miss_is_logged(setup: tuple[World, uuid.UUID]) -> None:
    w, conversation = setup
    denied: list[dict[str, Any]] = []
    other_branch = staff(uuid.uuid7())
    with pytest.raises(NotFound):
        await inbox(w, denied).conversation(other_branch, conversation, ORIGIN)
    with pytest.raises(NotFound):
        await inbox(w, denied).claim(other_branch, conversation, ORIGIN)
    assert [entry["event"] for entry in denied] == ["security.cross_tenant_denied"] * 2
    assert denied[0]["entity"] == "conversation"


async def test_another_tenant_gets_404_even_with_every_branch(setup: tuple[World, uuid.UUID]) -> None:
    w, conversation = setup
    denied: list[dict[str, Any]] = []
    other = TenantContext(
        tenant_id=TENANT_B_ID, actor=Actor("staff", "isolation"), source="staff", request_id="req-isolation"
    )
    with tenant_scope(other), pytest.raises(NotFound):
        await inbox(w, denied).conversation(staff(None, tenant=TENANT_B_ID), conversation, ORIGIN)
    assert [entry["event"] for entry in denied] == ["security.cross_tenant_denied"]


async def add_staff_user(w: World, name: str) -> uuid.UUID:
    user = uuid.uuid7()
    async with w.factory() as session, session.begin():
        await _tenant(session)
        session.add(
            StaffUser(
                id=user,
                username=f"inbox-{user.hex[-12:]}",
                display_name=name,
                password_hash="x",
                role="receptionist",
            )
        )
    return user


async def test_first_claim_wins_and_only_the_claimer_replies(setup: tuple[World, uuid.UUID]) -> None:
    w, conversation = setup
    service = inbox(w, [])
    first = staff(TENANT_1_MAIN_BRANCH_ID, user=await add_staff_user(w, "Riya Sen"))
    second = staff(TENANT_1_MAIN_BRANCH_ID, user=await add_staff_user(w, "Kabir Rao"))
    await service.claim(first, conversation, ORIGIN)
    with pytest.raises(ConversationClaimed):
        await service.claim(second, conversation, ORIGIN)
    with pytest.raises(ConversationNotClaimed):
        await service.reply(second, conversation, "Hello", ORIGIN, idempotency_key="reply-key-0001")
    view = await service.conversation(first, conversation, ORIGIN)
    assert (view.ai_active, view.assigned_to_me) == (False, True)


async def test_the_reply_goes_to_this_conversation_signed_with_a_first_name_and_both_steps_are_audited(
    setup: tuple[World, uuid.UUID],
) -> None:
    """E10-S07-AC2, AC6 (CTL-37, CTL-57): the reply is queued on the claimed conversation only, to its own
    contact, as staff with the sender's id and their first name only; a retry with the same key sends nothing
    more; the claim and the reply are each one audit row."""
    w, conversation = setup
    service = inbox(w, [])
    riya = staff(TENANT_1_MAIN_BRANCH_ID, user=await add_staff_user(w, "Riya Sen"))
    await service.claim(riya, conversation, ORIGIN)
    sent = await service.reply(
        riya, conversation, "Your report is ready.", ORIGIN, idempotency_key="reply-0002"
    )
    again = await service.reply(
        riya, conversation, "Your report is ready.", ORIGIN, idempotency_key="reply-0002"
    )

    assert again == sent
    async with UnitOfWork(w.factory, current_tenant()) as uow:
        rows = (
            await uow.session.execute(
                select(
                    Message.id, Message.conversation_id, Message.sender_kind, Message.sender_staff_user_id
                ).where(Message.direction == "outbound", Message.sender_kind == "staff")
            )
        ).all()
        audit = (
            await uow.session.execute(
                select(AuditLog.action, AuditLog.args_json)
                .where(AuditLog.entity_id == str(conversation))
                .order_by(AuditLog.ts, AuditLog.id)
            )
        ).all()
    assert [tuple(row) for row in rows] == [(sent, conversation, "staff", riya.user_id)]
    view = await service.conversation(riya, conversation, ORIGIN)
    assert [line.text for line in view.messages if line.sender_kind == "staff"] == [
        "Riya: Your report is ready."
    ]
    assert [action for action, _ in audit] == ["handoff.claimed", "conversation.staff_replied"]
    assert audit[1][1]["message_id"] == str(sent)
    assert "Your report is ready." not in str(audit)  # the audit names the message; it never copies its text


class NoRoutes:
    async def tenant_of(self, session: AsyncSession, channel: str, external_key: str) -> uuid.UUID | None:
        return None


async def test_a_branch_user_sees_only_their_branch_channel_accounts(setup: tuple[World, uuid.UUID]) -> None:
    """E03-S01-AC5 with CTL-16: branch B's WhatsApp number is not found for a user of the main branch."""
    w, _ = setup
    branch_b = uuid.uuid7()
    async with w.factory() as session, session.begin():
        await _tenant(session)
        await session.execute(
            text(
                "insert into branches (id, code, name, kind, address, city, state_code, pincode, phone) "
                "values (:b, 'north', 'North', 'clinic', '12 MG Road', 'Pune', 'MH', '411001', "
                "'+912000000001')"
            ),
            {"b": branch_b},
        )
        await session.execute(
            update(ChannelAccount)
            .where(ChannelAccount.id == w.accounts["telegram"])
            .values(branch_id=TENANT_1_MAIN_BRANCH_ID)
        )
        await session.execute(
            update(ChannelAccount)
            .where(ChannelAccount.id == w.accounts["whatsapp"])
            .values(branch_id=branch_b)
        )
    denied: list[dict[str, Any]] = []

    def security_log(event: str, **fields: Any) -> None:
        denied.append({"event": event, **fields})

    accounts = ChannelAccounts(
        w.factory,
        w.crypto,
        SqlAuditWriter(b"made-up-audit-key"),
        TelegramBotApi("https://api.telegram.invalid"),
        NoRoutes(),
        webhook_keys=(),
        hooks_base_url=None,
        security_log=security_log,
    )
    reader = StaffPrincipal(
        uuid.uuid7(), "riya", "Riya Sen", "receptionist", uuid.uuid7(), current_tenant().tenant_id,
        Access([RoleGrant("front_desk", frozenset({"channels.read"}), TENANT_1_MAIN_BRANCH_ID)]),
    )  # fmt: skip
    assert [view.id for view in await accounts.list(reader)] == [w.accounts["telegram"]]
    with pytest.raises(NotFound):
        await accounts.get(reader, w.accounts["whatsapp"], ORIGIN)
    assert [entry["event"] for entry in denied] == ["security.cross_tenant_denied"]
