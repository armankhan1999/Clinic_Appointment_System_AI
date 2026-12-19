"""The outbox relay: publishes committed `outbox_events` rows, one message for each handler that subscribes to
the event (P4-S01-T03; ADR-208; backend LLD 8.3). The worker runs it in a loop (clinic.entrypoints.relaying).

Order. One relay at a time serves a tenant, under a transaction-level advisory lock, and reads its due rows in
id order: ids are UUIDv7 and a use case locks its aggregate before it writes, so that is each aggregate's
commit order (P4-S01-AC2). A row that cannot be sent holds back the later rows of its aggregate and of its
message group, and no others.

Nothing is lost. A row is marked published in the transaction that read it, after a queue took the message of
every handler. A crash in between sends it again under the same event id, and consumers drop the duplicate
(P4-S01-AC4). A row that was not sent stays due: its `next_attempt_at` is never moved, so it stays ahead of
the rows behind it, and "due for more than five minutes" means what it says in every process
(`OutboxRelay.overdue`). When to try again is remembered in this process only.

Not here: `platform.platform_outbox_events` (LLD 8.3), which clinic_app may not read; the Valkey notice for
live updates (LLD 8.6).
"""

import asyncio
import time
from collections.abc import Callable, Sequence
from datetime import timedelta
from typing import Final
from uuid import UUID

import structlog
from sqlalchemy import Select, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from clinic.db.models import OutboxEvent
from clinic.shared.db import DbRouter, UnitOfWork, is_database_unreachable
from clinic.shared.db.due_tenants import outbox_due_tenants, schema_of
from clinic.shared.events import UnregisteredEventError, event_schema
from clinic.shared.messaging.backoff import retry_delay
from clinic.shared.messaging.producer import QueueProducer
from clinic.shared.messaging.subscriptions import Subscription
from clinic.shared.observability import bind_entry_point, new_request_id, safe_exception_fields
from clinic.shared.tenancy import Actor, TenantContext, tenant_scope

log = structlog.get_logger(__name__)

BATCH_ROWS: Final = 100  # read at once, and published at most per visit to a tenant (LLD 8.3)
# How far one visit looks behind rows that are held back, so that 100 of them cannot hide a tenant's others.
MAX_BATCHES: Final = 10
TENANTS_PER_PASS: Final = 1000  # the lookup's own limit
# The rows are locked and the transaction is open while they are sent. Both together stay well inside the app
# role's idle_in_transaction_session_timeout of 30 s (infrastructure/db/bootstrap.sql).
SEND_TIMEOUT_S: Final = 5.0
SEND_BUDGET_S: Final = 15.0
QUEUE_RETRY_S: Final = 1.0
UNSENDABLE_RETRY_S: Final = 300.0
TENANT_RETRY_S: Final = 30.0
_MAX_ATTEMPTS: Final = 32_767  # outbox_events.attempts is a smallint
_ACTOR: Final = Actor(kind="system", audit_id="outbox-relay")

type Clock = Callable[[], float]


class EventSender:
    """Sends rows to the handlers of their type and remembers what failed and when to try it again.

    A failure does not say whether the queue or the row is at fault, so both wait: the queue QUEUE_RETRY_S,
    the row longer each time. Another row then finds out, so an outage costs one try a second and a few rows
    that a queue refuses cannot keep it closed for the others.
    """

    def __init__(
        self,
        producer: QueueProducer,
        subscriptions: Sequence[Subscription],
        *,
        clock: Clock = time.monotonic,
    ) -> None:
        self._producer = producer
        self._subscriptions = subscriptions
        self._clock = clock
        self._rows: dict[UUID, float] = {}  # event id: not before
        self._queues: dict[str, float] = {}  # a queue whose last send failed: not before

    async def send(self, row: OutboxEvent, held: set[str]) -> bool:
        """Whether `row` is now on its way to every handler of its type.

        `held` names the aggregates and message groups with an earlier row that is not; the caller keeps one
        set for all the rows it reads in one transaction, in id order.
        """
        keys = {f"aggregate:{row.aggregate_id}", f"group:{row.fifo_group or row.aggregate_id}"}
        if held.isdisjoint(keys) and await self._to_every_handler(row):
            self._rows.pop(row.id, None)
            return True
        held |= keys
        return False

    def forget_past(self) -> None:
        """Drop the pauses that are over, so rows that another relay published are not remembered for ever."""
        now = self._clock()
        self._rows = {event_id: until for event_id, until in self._rows.items() if until > now}

    async def _to_every_handler(self, row: OutboxEvent) -> bool:
        if self._rows.get(row.id, 0.0) > self._clock():
            return False
        try:
            event_schema(row.event_type, row.event_version)
        except UnregisteredEventError as exc:
            return self._unsendable(row, exc)
        handlers = [each for each in self._subscriptions if each.gets(row.event_type)]
        if any(self._queues.get(each.queue, 0.0) > self._clock() for each in handlers):
            return False
        for each in handlers:
            queue = each.queue
            try:
                async with asyncio.timeout(SEND_TIMEOUT_S):
                    await self._producer.publish(queue, row, each.name)
            except ValueError as exc:  # the row cannot become a message: too large, or not well formed
                return self._unsendable(row, exc)
            except Exception as exc:  # whatever a queue's client raises
                return self._failed(row, queue, exc)
            if self._queues.pop(queue, None) is not None:
                log.info("outbox_queue_recovered", queue=queue)
        return True

    def _failed(self, row: OutboxEvent, queue: str, exc: Exception) -> bool:
        _note_failure(row, exc)
        if queue not in self._queues:
            log.error("outbox_queue_failing", queue=queue, **safe_exception_fields(exc))
        self._queues[queue] = self._clock() + QUEUE_RETRY_S
        self._rows[row.id] = self._queues[queue] + retry_delay(row.attempts)
        return False

    def _unsendable(self, row: OutboxEvent, exc: Exception) -> bool:
        _note_failure(row, exc)
        self._rows[row.id] = self._clock() + UNSENDABLE_RETRY_S
        log.error(
            "outbox_event_unsendable",
            event_id=str(row.id),
            event_type=row.event_type,
            event_version=row.event_version,
            attempts=row.attempts,
            **safe_exception_fields(exc),
        )
        return False


def _note_failure(row: OutboxEvent, exc: Exception) -> None:
    row.attempts = min(row.attempts + 1, _MAX_ATTEMPTS)
    row.last_error = type(exc).__name__


class OutboxRelay:
    """`subscriptions` are those of the whole release, also when this worker reads only some of the queues.

    `router`'s engines must carry no tenant-context guard: the lookup of due tenants has no tenant."""

    def __init__(
        self,
        *,
        producer: QueueProducer,
        subscriptions: Sequence[Subscription],
        router: DbRouter,
        clock: Clock = time.monotonic,
    ) -> None:
        self._sender = EventSender(producer, subscriptions, clock=clock)
        self._router = router
        self._clock = clock
        self._tenants: dict[UUID, float] = {}  # a tenant whose visit failed: not before

    async def publish_due(self, *, stopping: Callable[[], bool]) -> int:
        """One pass over every tenant with due rows; returns how many rows were published.

        Raises when the database does not answer. Once `stopping()`, it ends after the row being sent.
        """
        self._sender.forget_past()
        published = 0
        for route in self._router.routes:
            for tenant_id in await self._due_tenants(route, timedelta(0)):
                if stopping():
                    return published
                if self._tenants.get(tenant_id, 0.0) <= self._clock():
                    published += await self._visit(route, tenant_id, stopping)
        return published

    async def overdue(self, seconds: float) -> int:
        """How many tenants have an unpublished row that has been due for more than `seconds`."""
        behind = timedelta(seconds=seconds)
        return sum([len(await self._due_tenants(route, behind)) for route in self._router.routes])

    async def _due_tenants(self, route: str, behind: timedelta) -> Sequence[UUID]:
        return await outbox_due_tenants(self._router.engine_for(route), behind=behind, limit=TENANTS_PER_PASS)

    async def _visit(self, route: str, tenant_id: UUID, stopping: Callable[[], bool]) -> int:
        ctx = TenantContext(
            tenant_id=tenant_id, actor=_ACTOR, source="job", request_id=new_request_id(), db_route=route
        )
        with bind_entry_point("relay.outbox"), tenant_scope(ctx):
            try:
                async with UnitOfWork(self._router, ctx) as uow:
                    # The database's schemas share one space of advisory locks, so the key names its own.
                    key = f"outbox-relay:{schema_of(self._router.engine_for(route))}:{tenant_id}"
                    published = await self._publish(uow.session, key, stopping)
            except Exception as exc:
                # Set aside even when the database is at fault: this tenant comes first in the next pass too,
                # and a visit that always fails must not keep the others from theirs.
                self._tenants[tenant_id] = self._clock() + TENANT_RETRY_S
                if is_database_unreachable(exc):
                    raise
                log.error("outbox_relay_tenant_failed", **safe_exception_fields(exc))
                return 0
            self._tenants.pop(tenant_id, None)
            if published:
                log.info("outbox_published", count=published)
            return published

    async def _publish(self, session: AsyncSession, key: str, stopping: Callable[[], bool]) -> int:
        lock = select(func.pg_try_advisory_xact_lock(func.hashtextextended(key, 0)))
        if not await session.scalar(lock):
            return 0  # another relay is serving this tenant
        finish_by = self._clock() + SEND_BUDGET_S
        held: set[str] = set()
        sent: list[UUID] = []
        last: UUID | None = None
        for _ in range(MAX_BATCHES):
            rows = (await session.scalars(_due_rows(after=last))).all()
            for row in rows:
                if stopping() or len(sent) == BATCH_ROWS or self._clock() >= finish_by:
                    return await _mark_published(session, sent)
                if await self._sender.send(row, held):
                    sent.append(row.id)
            if len(rows) < BATCH_ROWS:
                break
            last = rows[-1].id
        return await _mark_published(session, sent)


def _due_rows(*, after: UUID | None) -> Select[OutboxEvent]:
    """The next rows in id order, locked. The unit of work adds the tenant.

    Not SKIP LOCKED: the advisory lock keeps other relays out, and skipping a row that something else holds
    would let the later events of its aggregate overtake it. FOR NO KEY UPDATE lets a consumer that is faster
    than this transaction's commit insert rows that reference the event.
    """
    rows = select(OutboxEvent).where(
        OutboxEvent.published_at.is_(None), OutboxEvent.next_attempt_at <= func.now()
    )
    if after is not None:
        rows = rows.where(OutboxEvent.id > after)
    return rows.order_by(OutboxEvent.id).limit(BATCH_ROWS).with_for_update(key_share=True)


async def _mark_published(session: AsyncSession, sent: Sequence[UUID]) -> int:
    if sent:
        await session.execute(
            update(OutboxEvent)
            .where(OutboxEvent.id.in_(sent))
            .values(
                # Not now(), which is when this transaction began, before the sends.
                published_at=func.clock_timestamp(),
                attempts=func.least(OutboxEvent.attempts + 1, _MAX_ATTEMPTS),
                last_error=None,
            )
            .execution_options(synchronize_session=False)
        )
    return len(sent)
