"""The `platform.prompt_versions` id of a prompt this process runs, for `agent_runs.prompt_version_id`
(data LLD 3.2, 3.8; ADR-216).

A version is registered by operations with the content hash it was evaluated with (P6-S05), and a registered
row never changes (p005 `guard_prompt_version`), so a found id is kept for the life of the process. A version
not registered yet, or registered with a hash other than the text this process runs, gives None and is asked
again after `RETRY_S`: a run is then recorded without a version rather than with the wrong one.
"""

import time
import uuid
from collections.abc import Callable, Mapping
from typing import Final

import structlog
from sqlalchemy import column, select, table

from clinic.assistant.prompts.registry import Prompt
from clinic.shared.db.unit_of_work import UnitOfWork

log = structlog.get_logger(__name__)

RETRY_S: Final = 300.0


class PromptVersionIds:
    def __init__(
        self,
        platform_schema: str,
        content_sha256: Mapping[tuple[str, int], str],
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """`content_sha256`: the hex content hash (`registry.hashes`) of each prompt this process runs."""
        versions = table(
            "prompt_versions",
            column("id"),
            column("content_sha256"),
            column("prompt_key"),
            column("version"),
            schema=platform_schema,
        )
        self._versions = versions
        self._columns = select(versions.c.id, versions.c.content_sha256)
        self._content = {key: bytes.fromhex(value) for key, value in content_sha256.items()}
        self._clock = clock
        self._found: dict[tuple[str, int], uuid.UUID] = {}
        self._asked: dict[tuple[str, int], float] = {}

    async def id_of(self, uow: UnitOfWork, prompt: Prompt) -> uuid.UUID | None:
        key = (prompt.key, prompt.version)
        if (found := self._found.get(key)) is not None:
            return found
        asked = self._asked.get(key)
        if asked is not None and self._clock() - asked < RETRY_S:
            return None
        self._asked[key] = self._clock()
        query = self._columns.where(
            self._versions.c.prompt_key == prompt.key, self._versions.c.version == prompt.version
        )
        row = (await uow.session.execute(query)).first()
        if row is None:
            return None
        if bytes(row.content_sha256) != self._content.get(key):
            log.warning("prompt_version_hash_mismatch", prompt_version=prompt.version_id)
            return None
        found = uuid.UUID(str(row.id))
        self._found[key] = found
        return found
