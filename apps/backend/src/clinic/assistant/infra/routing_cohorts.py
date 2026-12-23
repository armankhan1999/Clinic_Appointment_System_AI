"""The `routing.models` version of the tenant in context, from the prompt registry (P6-S02-T03, P6-S02-AC3;
data LLD 3.2; backend LLD 9.9).

The app role reads the tenant's own and the shared rollouts of `routing.models` (p005: row-level security
shows a tenant nothing else; the query also says so). `domain.cohorts.chosen` picks the rollout. A version is
used only when this process has its file, the file's hash is the one registered, and one model call still
fits the turn budget; otherwise the version the code ships with applies and the mismatch is logged. Answers
are kept per tenant for `TTL_S`, so a promotion or a rollback reaches every process within that time.
"""

import time
import uuid
from collections import OrderedDict
from collections.abc import Callable
from typing import Final

import structlog
from sqlalchemy import column, or_, select, table

from clinic.assistant.domain.cohorts import Rollout, chosen
from clinic.assistant.prompts.registry import PromptError, hashes
from clinic.assistant.prompts.routing import ROUTING_KEY, RoutingTable, RoutingTableError, load_routing
from clinic.shared.db.unit_of_work import UnitOfWork

log = structlog.get_logger(__name__)

TTL_S: Final = 30.0
MAX_TENANTS: Final = 10_000


class RoutingCohorts:
    def __init__(
        self,
        platform_schema: str,
        default: RoutingTable,
        *,
        turn_budget_s: float | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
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
        self.default = default
        self._budget = turn_budget_s
        self._clock = clock
        self._known: OrderedDict[uuid.UUID, tuple[float, RoutingTable]] = OrderedDict()
        self._tables: dict[int, tuple[bytes, RoutingTable]] = {}  # versions whose hash was checked

    async def table(self, uow: UnitOfWork) -> RoutingTable:
        tenant = uow.context.tenant_id
        now = self._clock()
        known = self._known.get(tenant)
        if known is not None and now - known[0] < TTL_S:
            self._known.move_to_end(tenant)
            return known[1]
        rollout = chosen(ROUTING_KEY, tenant, await self._read(uow, tenant))
        found = self.default if rollout is None else self._usable(rollout)
        self._known[tenant] = (now, found)
        self._known.move_to_end(tenant)
        while len(self._known) > MAX_TENANTS:
            self._known.popitem(last=False)
        return found

    async def _read(self, uow: UnitOfWork, tenant: uuid.UUID) -> list[Rollout]:
        r, v = self._rollouts.c, self._versions.c
        rows = await uow.session.execute(
            select(v.version, v.content_sha256, r.tenant_id, r.percent, r.status, r.ended_at)
            .select_from(self._rollouts.join(self._versions, v.id == r.prompt_version_id))
            .where(
                v.prompt_key == ROUTING_KEY,
                r.status.in_(("active", "completed")),
                or_(r.tenant_id.is_(None), r.tenant_id == tenant),
            )
        )
        return [
            Rollout(
                row.version, bytes(row.content_sha256), row.tenant_id, row.percent, row.status, row.ended_at
            )
            for row in rows
        ]

    def _usable(self, rollout: Rollout) -> RoutingTable:
        if rollout.version == self.default.version:
            return self.default
        verified = self._tables.get(rollout.version)
        if verified is not None and verified[0] == rollout.content_sha256:
            return verified[1]
        try:
            file_sha256, _ = hashes(ROUTING_KEY, rollout.version, ())
            if bytes.fromhex(file_sha256) != rollout.content_sha256:
                log.warning("routing_version_hash_mismatch", routing_version=rollout.version)
                return self.default
            routing = load_routing(rollout.version, timeout_override=self.default.timeout_override)
            if self._budget is not None:
                routing.require_turn_budget(self._budget)
        except (PromptError, RoutingTableError) as exc:
            log.warning("routing_version_unusable", routing_version=rollout.version, reason=str(exc))
            return self.default
        self._tables[rollout.version] = (rollout.content_sha256, routing)
        return routing
