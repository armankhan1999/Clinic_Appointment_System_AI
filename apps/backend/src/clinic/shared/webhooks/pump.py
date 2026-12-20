"""Announce the webhook events the gateway stored, and purge old ones (P4-S04-T04, T05; backend LLD 7.6, 8.4;
RC-INT).

In the cloud the gateway sends each stored row to its inbox queue at once, and the minute's `inbox.sweep` job
announces what that send missed. The gateway cannot reach this machine's in-process queue (decision D-70), so
the worker announces every row: each pass asks which tenants have rows still `received` (revision 0029),
and stages one `webhook.received` event per row in that tenant's outbox, which the relay then publishes to
the handlers of the inbox queues. A row is announced again only after `again_after`, in case its message was
lost; the handler locks the row and leaves it alone once its processing has ended, so a repeat does nothing.

Once a day it applies RC-INT for every tenant with something to clear (`inbox.purge`).
"""

import asyncio
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from contextlib import asynccontextmanager
from datetime import timedelta
from typing import Final

import structlog
from sqlalchemy.ext.asyncio import AsyncEngine

from clinic.shared.db import DbRouter
from clinic.shared.db.due_tenants import inbox_due_tenants, inbox_purge_tenants
from clinic.shared.db.unit_of_work import UnitOfWork
from clinic.shared.observability import bind_entry_point, new_request_id, safe_exception_fields
from clinic.shared.tenancy import Actor, TenantContext, tenant_scope
from clinic.shared.webhooks.inbox import ROW_DAYS, PurgeCounts, announce, pending, purge

log = structlog.get_logger(__name__)

PUMP_ACTOR: Final = Actor(kind="system", audit_id="inbox-pump")
TENANTS_PER_PASS: Final = 200
ROWS_PER_TENANT: Final = 100
ANNOUNCE_EVERY_S: Final = 1.0
AGAIN_AFTER_S: Final = 60.0  # the inbox.sweep interval (backend LLD 7.6)
PURGE_EVERY_S: Final = 24 * 3600.0
_FAILURE_PAUSE_S: Final = 5.0

# The tenants with work on one database: (engine) -> tenant ids.
type TenantLookup = Callable[[AsyncEngine], Awaitable[Sequence[uuid.UUID]]]


async def _due(engine: AsyncEngine) -> Sequence[uuid.UUID]:
    return await inbox_due_tenants(engine, behind=timedelta(0), limit=TENANTS_PER_PASS)


async def _purge_due(engine: AsyncEngine) -> Sequence[uuid.UUID]:
    return await inbox_purge_tenants(
        engine, clear_after=timedelta(0), delete_after=timedelta(days=ROW_DAYS), limit=TENANTS_PER_PASS
    )


class InboxPump:
    def __init__(
        self,
        router: DbRouter,
        *,
        due: TenantLookup = _due,
        purge_due: TenantLookup = _purge_due,
        clock: Callable[[], float] = time.monotonic,
        again_after_s: float = AGAIN_AFTER_S,
    ) -> None:
        self._router = router
        self._due = due
        self._purge_due = purge_due
        self._clock = clock
        self._again_after_s = again_after_s
        self._announced: dict[uuid.UUID, float] = {}

    async def announce_due(self) -> int:
        """One pass over every database: the number of rows announced."""
        now = self._clock()
        self._announced = {key: at for key, at in self._announced.items() if now - at < self._again_after_s}
        total = 0
        for route in self._router.routes:
            for tenant_id in await self._due(self._router.engine_for(route)):
                async with self._unit_of_work(route, tenant_id, "inbox.announce") as uow:
                    rows = await pending(uow, older_than=timedelta(0), limit=ROWS_PER_TENANT)
                    fresh = [row for row in rows if row.id not in self._announced]
                    announce(uow, fresh)
                for row in fresh:
                    self._announced[row.id] = now
                total += len(fresh)
        if total:
            log.info("inbox_announced", rows=total)
        return total

    async def purge_due(self) -> PurgeCounts:
        cleared = deleted = 0
        for route in self._router.routes:
            for tenant_id in await self._purge_due(self._router.engine_for(route)):
                async with self._unit_of_work(route, tenant_id, "inbox.purge") as uow:
                    counts = await purge(uow)
                cleared += counts.payloads_cleared
                deleted += counts.rows_deleted
        log.info("inbox_purged", payloads_cleared=cleared, rows_deleted=deleted)
        return PurgeCounts(cleared, deleted)

    @asynccontextmanager
    async def _unit_of_work(self, route: str, tenant_id: uuid.UUID, entry: str) -> AsyncIterator[UnitOfWork]:
        ctx = TenantContext(
            tenant_id=tenant_id, actor=PUMP_ACTOR, source="job", request_id=new_request_id(), db_route=route
        )
        with bind_entry_point(entry), tenant_scope(ctx):
            async with UnitOfWork(self._router, ctx) as uow:
                yield uow

    async def run(
        self, stopping: Callable[[], bool], *, sleep: Callable[[float], Awaitable[None]] = asyncio.sleep
    ) -> None:
        """Announce every second and purge once a day until `stopping()`; a failed pass is logged, retried."""
        next_purge = self._clock()
        while not stopping():
            try:
                await self.announce_due()
                if self._clock() >= next_purge:
                    await self.purge_due()
                    next_purge = self._clock() + PURGE_EVERY_S
            except Exception as exc:  # the worker outlives a database outage
                log.error("inbox_pump_failed", **safe_exception_fields(exc))
                await sleep(_FAILURE_PAUSE_S)
                continue
            await sleep(ANNOUNCE_EVERY_S)
