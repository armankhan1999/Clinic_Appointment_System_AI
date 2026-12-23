"""The rollouts of versioned AI files that the tenant in context may run (p005; data LLD 3.2).

The app role reads `platform.prompt_rollouts` joined to `platform.prompt_versions`: row-level security shows
a tenant its own rollouts and those for every tenant only, and the query asks for no other. Only active and
completed rollouts can apply (`domain.cohorts.chosen`).
"""

import uuid
from collections.abc import Collection

from sqlalchemy import column, or_, select, table

from clinic.assistant.domain.cohorts import Rollout
from clinic.shared.db.unit_of_work import UnitOfWork


class RolloutStore:
    def __init__(self, platform_schema: str) -> None:
        self._rollouts = table(
            "prompt_rollouts",
            column("prompt_version_id"),
            column("tenant_id"),
            column("percent"),
            column("status"),
            column("ended_at"),
            schema=platform_schema,
        )
        self._versions = table(
            "prompt_versions",
            column("id"),
            column("prompt_key"),
            column("version"),
            column("content_sha256"),
            schema=platform_schema,
        )

    async def read(self, uow: UnitOfWork, keys: Collection[str]) -> dict[str, list[Rollout]]:
        tenant: uuid.UUID = uow.context.tenant_id
        r, v = self._rollouts.c, self._versions.c
        rows = await uow.session.execute(
            select(
                v.prompt_key, v.id, v.version, v.content_sha256, r.tenant_id, r.percent, r.status, r.ended_at
            )
            .select_from(self._rollouts.join(self._versions, v.id == r.prompt_version_id))
            .where(
                v.prompt_key.in_(tuple(keys)),
                r.status.in_(("active", "completed")),
                or_(r.tenant_id.is_(None), r.tenant_id == tenant),
            )
        )
        found: dict[str, list[Rollout]] = {key: [] for key in keys}
        for row in rows:
            found[row.prompt_key].append(
                Rollout(
                    row.version,
                    bytes(row.content_sha256),
                    row.tenant_id,
                    row.percent,
                    row.status,
                    row.ended_at,
                    row.id,
                )
            )
        return found
