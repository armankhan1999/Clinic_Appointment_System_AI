"""`agent_runs.prompt_version_id` names the registered version only when its hash is the text this process
runs (data LLD 3.2, 3.8): read by the app role from the platform registry of p005."""

import uuid

from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession, async_sessionmaker

from clinic.assistant.infra.prompt_versions import RETRY_S, PromptVersionIds
from clinic.assistant.prompts.registry import hashes, load_prompt
from clinic.assistant.wiring import CHAT_PROMPT, KNOWLEDGE_PROMPT, chat_registry
from clinic.config import Settings
from clinic.shared.db.unit_of_work import UnitOfWork
from clinic.shared.tenancy import current_tenant

from ..test_platform_prompts import REGISTER, REPORT, owner

__all__ = ["owner"]  # the fixture this module uses


async def test_the_registered_version_with_the_running_hash_is_named_and_another_hash_is_not(
    settings: Settings, owner: AsyncConnection, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    booking, knowledge = load_prompt(*CHAT_PROMPT), load_prompt(*KNOWLEDGE_PROMPT)
    running = {
        (p.key, p.version): hashes(p.key, p.version, chat_registry().specs)[1] for p in (booking, knowledge)
    }
    now = [0.0]
    ids = PromptVersionIds(settings.db_test_platform_schema, running, clock=lambda: now[0])

    async def named() -> tuple[uuid.UUID | None, uuid.UUID | None]:
        async with UnitOfWork(session_factory, current_tenant()) as uow:
            return await ids.id_of(uow, booking), await ids.id_of(uow, knowledge)

    assert await named() == (None, None)  # nothing registered yet
    registered = uuid.uuid7()
    for key, version, sha256, row_id in (
        (booking.key, booking.version, bytes.fromhex(running[(booking.key, booking.version)]), registered),
        (knowledge.key, knowledge.version, b"\x00" * 32, uuid.uuid7()),
    ):
        await owner.execute(
            REGISTER,
            {
                "id": row_id, "key": key, "version": version, "sha256": sha256,
                "source": f"assistant/prompts/{key}/v{version:03}.md@0f1e2d3", "status": "evaluated",
                "report": REPORT,
            },
        )  # fmt: skip
    assert await named() == (None, None)  # asked again only after the retry interval
    now[0] += RETRY_S + 1
    assert await named() == (registered, None)
