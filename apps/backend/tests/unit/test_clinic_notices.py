"""P4-S01-T05: the worker sends clinic notices with tenant 1's bot only, and within a time limit, so that the
handler's transaction is not left idle until clinic_app's 30-second limit ends it."""

import asyncio
from uuid import UUID

import pytest

from clinic.domain.messages import Reply
from clinic.entrypoints.notices import TenantOneSender
from clinic.services.reminders import DeliveryError
from clinic.shared.tenancy import TENANT_1_ID, Actor, TenantContext, tenant_scope

OTHER_TENANT = UUID("00000000-0000-7000-8000-0000000000b2")


class Bot:
    def __init__(self, delay: float = 0.0) -> None:
        self.delay = delay
        self.sent: list[int] = []

    async def send(self, chat_id: int, reply: Reply) -> None:
        await asyncio.sleep(self.delay)
        self.sent.append(chat_id)


def as_tenant(tenant_id: UUID) -> TenantContext:
    return TenantContext(
        tenant_id=tenant_id,
        actor=Actor(kind="system", audit_id="tests.notices"),
        source="job",
        request_id="r-1",
    )


async def test_tenant_one_s_notices_go_out_through_its_bot() -> None:
    bot = Bot()
    with tenant_scope(as_tenant(TENANT_1_ID)):
        await TenantOneSender(bot).send(42, Reply("Your appointment is cancelled."))
    assert bot.sent == [42]


async def test_another_tenant_s_notice_is_never_sent_with_tenant_one_s_bot() -> None:
    bot = Bot()
    with tenant_scope(as_tenant(OTHER_TENANT)), pytest.raises(DeliveryError):
        await TenantOneSender(bot).send(42, Reply("Your appointment is cancelled."))
    assert bot.sent == []


async def test_a_send_that_takes_too_long_counts_as_failed() -> None:
    bot = Bot(delay=1.0)
    with tenant_scope(as_tenant(TENANT_1_ID)), pytest.raises(DeliveryError):
        await TenantOneSender(bot, limit_s=0.01).send(42, Reply("Your appointment is cancelled."))
    assert bot.sent == []
