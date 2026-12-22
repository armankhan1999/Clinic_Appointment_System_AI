"""A WhatsApp status event moves submitted template versions only (E03-S04-AC3; review of E03-S04-T02).

An edit returns a version to draft and drops its Meta id, so a late event for the earlier submission can never
mark the new, unreviewed text approved.
"""

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from clinic.channels.app.templates import Templates, Version, apply_status
from clinic.channels.infra.models import ChannelAccount, MessageTemplate
from clinic.channels.infra.whatsapp.templates import TemplateStatusChange
from clinic.identity.app.access import Access, RoleGrant, StaffPrincipal
from clinic.shared.db.unit_of_work import UnitOfWork
from clinic.shared.origin import Origin
from clinic.shared.ports import AuditEntry
from clinic.shared.tenancy import current_tenant

from .test_consent_at_send import _tenant

WABA = "1234567890"
META_ID = "9876543210"
ORIGIN = Origin(ip="203.0.113.7", user_agent="template-test")


class KeptAudit:
    def __init__(self) -> None:
        self.entries: list[AuditEntry] = []

    def write(self, session: AsyncSession, entry: AuditEntry) -> None:
        self.entries.append(entry)


def manager() -> StaffPrincipal:
    grant = RoleGrant("chain_admin", frozenset({"channels.manage"}), None)
    return StaffPrincipal(
        uuid.uuid7(),
        "asha",
        "Asha Rao",
        "chain_admin",
        uuid.uuid7(),
        current_tenant().tenant_id,
        Access([grant]),
    )


async def template_in(sessions: async_sessionmaker[AsyncSession], status: str) -> uuid.UUID:
    account_id, template_id = uuid.uuid7(), uuid.uuid7()
    async with sessions() as session, session.begin():
        await _tenant(session)
        session.add(
            ChannelAccount(
                id=account_id,
                channel="whatsapp",
                provider="meta_whatsapp_cloud",
                external_account_id="1029384756",
                business_account_id=WABA,
                status="setup",
            )
        )
        await session.flush()
        session.add(
            MessageTemplate(
                id=template_id,
                channel_account_id=account_id,
                name="reminder",
                locale="en",
                category="utility",
                body_text="Your visit is soon.",
                approval_status=status,
                provider_template_id=META_ID,
            )
        )
    return template_id


async def late_approval(sessions: async_sessionmaker[AsyncSession]) -> bool:
    async with UnitOfWork(sessions, current_tenant()) as uow:
        return await apply_status(uow, WABA, TemplateStatusChange(META_ID, "approved", None))


async def state(sessions: async_sessionmaker[AsyncSession], template_id: uuid.UUID) -> tuple[str, str | None]:
    async with UnitOfWork(sessions, current_tenant()) as uow:
        row = (
            await uow.session.execute(
                select(MessageTemplate.approval_status, MessageTemplate.provider_template_id).where(
                    MessageTemplate.id == template_id
                )
            )
        ).one()
    return row.approval_status, row.provider_template_id


async def test_a_late_approval_after_an_edit_leaves_the_template_in_draft(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    template_id = await template_in(session_factory, "rejected")
    templates = Templates(session_factory, KeptAudit())

    edited = await templates.update(
        manager(), template_id, Version("en", "Your visit is tomorrow.", ()), ORIGIN, 1
    )

    assert edited.approval_status == "draft"
    assert await late_approval(session_factory) is False
    assert await state(session_factory, template_id) == ("draft", None)


async def test_a_draft_that_still_holds_an_old_meta_id_is_not_moved(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    template_id = await template_in(session_factory, "draft")

    assert await late_approval(session_factory) is False
    assert await state(session_factory, template_id) == ("draft", META_ID)


async def test_a_submitted_version_takes_the_event(session_factory: async_sessionmaker[AsyncSession]) -> None:
    template_id = await template_in(session_factory, "submitted")

    assert await late_approval(session_factory) is True
    assert (await state(session_factory, template_id))[0] == "approved"
