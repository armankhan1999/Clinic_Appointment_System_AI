"""P4-S01-AC2, AC3 and AC4's first half (P4-S01-T03) against Postgres with forced row-level security, as the
app role: the relay publishes committed outbox rows in commit order per aggregate and marks them, an outage of
the queue loses nothing and raises the alert, and a crash between send and mark publishes the event again
under the same id.

The queue is the local adapter behind its port. What consumers do with the repeated message is P4-S01-T04
(test_consumer_dedupe.py).
"""

import asyncio
import signal
import statistics
from collections import defaultdict
from collections.abc import AsyncIterator, Callable, Sequence
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID, uuid7

import pytest
from sqlalchemy import Connection, event, func, select, text, update

from clinic.config import DbTarget, Settings, WorkerSettings
from clinic.db.models import OutboxEvent
from clinic.entrypoints import relaying
from clinic.entrypoints.lifecycle import Drain
from clinic.entrypoints.relaying import RelayLoop
from clinic.entrypoints.startup import load_settings
from clinic.entrypoints.worker import relay_and_consume
from clinic.shared.db import POOLED_ROUTE, DbRouter, UnitOfWork
from clinic.shared.events import APPOINTMENT_BOOKED
from clinic.shared.local_object_store import LocalObjectStore
from clinic.shared.messaging import relay as relay_module
from clinic.shared.messaging.consumer import Handler
from clinic.shared.messaging.envelope import Envelope, parse_envelope
from clinic.shared.messaging.local_queue import LocalQueue
from clinic.shared.messaging.producer import QueueProducer
from clinic.shared.messaging.queue import OutgoingMessage
from clinic.shared.messaging.relay import OutboxRelay
from clinic.shared.messaging.subscriptions import Subscription
from clinic.shared.observability import configure_logging
from clinic.shared.outbox import DomainEvent
from clinic.shared.tenancy import Actor, TenantContext

from ..unit.messaging_doubles import FakeClock, log_events
from ..unit.test_lifecycle import free_port
from ..unit.test_worker_polling import until

QUEUE = "events-ordered"
TENANT_A = UUID("00000000-0000-7000-8000-0000000000a1")
TENANT_B = UUID("00000000-0000-7000-8000-0000000000b2")


class Crash(BaseException):
    """The relay's process is gone: no handler of the code under test may run on it."""


class Queue(LocalQueue):
    """The local queue, out of reach while `down`, and a process that dies `after_send`."""

    down = False
    after_send: Callable[[], None] = staticmethod(lambda: None)

    async def send(self, queue: str, message: OutgoingMessage) -> str:
        if self.down:
            raise ConnectionError("the queue is out of reach")
        sent = await super().send(queue, message)
        self.after_send()
        return sent

    async def drain(self) -> list[Envelope]:
        envelopes: list[Envelope] = []
        while messages := await self.receive(QUEUE, max_messages=1, wait_seconds=0):
            envelopes.append(parse_envelope(messages[0].body))
            assert messages[0].attributes["tenant_id"] == str(envelopes[-1].tenant_id)
            await self.delete(QUEUE, messages[0].receipt)
        return envelopes


def never() -> bool:
    return False


async def never_called(_envelope: Envelope, _uow: UnitOfWork) -> None:
    raise AssertionError


def relayed_to(handler: Handler, name: str = "tests.relay") -> Subscription:
    return Subscription(name=name, queue=QUEUE, events=(APPOINTMENT_BOOKED,), handler=handler)


def context(tenant_id: UUID) -> TenantContext:
    return TenantContext(
        tenant_id=tenant_id,
        actor=Actor(kind="system", audit_id="tests.relay"),
        source="job",
        request_id=f"req-relay-{tenant_id.hex[-4:]}",
    )


@pytest.fixture(autouse=True)
def json_logs() -> None:
    configure_logging("INFO")


@pytest.fixture
async def router(settings: Settings, clean_db: None) -> AsyncIterator[DbRouter]:
    router = DbRouter.from_settings(settings, DbTarget.test(settings))
    yield router
    await router.dispose()


@pytest.fixture
def queue() -> Queue:
    return Queue()


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def new_relay(queue: Queue, router: DbRouter, clock: FakeClock, tmp_path: Path) -> Callable[[], OutboxRelay]:
    """Each call is another worker process: it remembers nothing of the relays before it."""
    producer = QueueProducer(port=queue, objects=LocalObjectStore(tmp_path))
    handlers = [relayed_to(never_called)]
    return lambda: OutboxRelay(producer=producer, subscriptions=handlers, router=router, clock=clock)


async def commit(
    router: DbRouter, tenant_id: UUID, *appointments: UUID, due: timedelta | None = None
) -> list[UUID]:
    """One transaction that books each appointment; `due` moves its rows' due time, from now."""
    async with UnitOfWork(router, context(tenant_id)) as uow:
        ids = [
            uow.outbox.add(
                DomainEvent.of(
                    APPOINTMENT_BOOKED,
                    appointment,
                    {
                        "appointment_id": appointment,
                        "patient_id": uuid7(),
                        "doctor_id": uuid7(),
                        "start": datetime(2030, 1, 7, 9, 30, tzinfo=UTC),
                        "source": "staff",
                    },
                )
            )
            for appointment in appointments
        ]
        if due is not None:
            await uow.session.flush()
            await change(uow, ids, next_attempt_at=func.now() + due)
    return ids


async def change(uow: UnitOfWork, ids: Sequence[UUID], **values: Any) -> None:
    await uow.session.execute(update(OutboxEvent).where(OutboxEvent.id.in_(ids)).values(**values))


async def rows_of(router: DbRouter, tenant_id: UUID) -> dict[UUID, OutboxEvent]:
    async with UnitOfWork(router, context(tenant_id)) as uow:
        return {row.id: row for row in await uow.session.scalars(select(OutboxEvent))}


def by_aggregate(envelopes: Sequence[Envelope]) -> dict[UUID, list[UUID]]:
    grouped: dict[UUID, list[UUID]] = defaultdict(list)
    for envelope in envelopes:
        grouped[envelope.aggregate_id].append(envelope.event_id)
    return dict(grouped)


@asynccontextmanager
async def running(relay: OutboxRelay) -> AsyncIterator[RelayLoop]:
    loop, drain = RelayLoop(relay), Drain()
    task = asyncio.create_task(loop.run(drain))
    try:
        yield loop
        drain.request("test")
        await asyncio.wait_for(task, 30)
    finally:
        task.cancel()
        await asyncio.wait({task})


async def test_ac2_rows_are_published_in_commit_order_per_aggregate_and_marked(
    router: DbRouter, queue: Queue, new_relay: Callable[[], OutboxRelay]
) -> None:
    appointments = {TENANT_A: [uuid7(), uuid7()], TENANT_B: [uuid7(), uuid7()]}
    expected: dict[UUID, list[UUID]] = defaultdict(list)
    for _ in range(3):  # three commits per tenant, each with an event of both its appointments
        for tenant_id, pair in appointments.items():
            for appointment, event_id in zip(pair, await commit(router, tenant_id, *pair), strict=True):
                expected[appointment].append(event_id)
    [later] = await commit(router, TENANT_A, uuid7(), due=timedelta(hours=1))

    relay = new_relay()
    assert await relay.publish_due(stopping=never) == 12

    published = await queue.drain()
    assert by_aggregate(published) == expected
    assert {each.aggregate_id: each.tenant_id for each in published} == {
        appointment: tenant_id for tenant_id, pair in appointments.items() for appointment in pair
    }
    rows = await rows_of(router, TENANT_A) | await rows_of(router, TENANT_B)
    waiting = rows.pop(later)
    assert (waiting.published_at, waiting.attempts) == (None, 0)  # it is not due yet
    assert len(rows) == 12
    assert all(row.published_at is not None for row in rows.values())
    assert {(row.attempts, row.last_error) for row in rows.values()} == {(1, None)}
    assert await relay.publish_due(stopping=never) == 0
    assert await queue.drain() == []


async def test_ac2_the_running_relay_keeps_the_lag_under_5_seconds(
    router: DbRouter, queue: Queue, new_relay: Callable[[], OutboxRelay]
) -> None:
    """Measured by the database, from the start of the booking's transaction to the mark. One tenant, because
    the database is remote: each visit to a tenant takes about a second from here."""
    written: list[UUID] = []
    async with running(new_relay()):
        for _ in range(20):
            written += await commit(router, TENANT_A, uuid7())
            await asyncio.sleep(0.2)
        deadline = asyncio.get_running_loop().time() + 20
        rows: dict[UUID, OutboxEvent] = {}
        while not rows or any(row.published_at is None for row in rows.values()):
            assert asyncio.get_running_loop().time() < deadline
            await asyncio.sleep(0.5)
            rows = await rows_of(router, TENANT_A)
    lags = [
        (row.published_at - row.next_attempt_at).total_seconds() for row in rows.values() if row.published_at
    ]
    assert len(lags) == len(written) == 20
    p95 = statistics.quantiles(lags, n=20, method="inclusive")[-1]
    print(f"relay lag p50 {statistics.median(lags):.2f} s, p95 {p95:.2f} s, max {max(lags):.2f} s")
    assert p95 < 5


async def test_ac3_a_ten_minute_outage_raises_the_alert_and_loses_nothing(
    router: DbRouter,
    queue: Queue,
    clock: FakeClock,
    new_relay: Callable[[], OutboxRelay],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(relaying, "LAG_CHECK_S", 0.2)
    appointments = [uuid7() for _ in range(3)]
    expected: dict[UUID, list[UUID]] = defaultdict(list)
    for due in (timedelta(minutes=-10), timedelta(minutes=-9), None):  # written through the whole outage
        ids = await commit(router, TENANT_A, *appointments, due=due)
        for appointment, event_id in zip(appointments, ids, strict=True):
            expected[appointment].append(event_id)
    queue.down = True
    relay = new_relay()
    async with running(relay) as loop:
        for _ in range(60):
            clock.now += 1
            await asyncio.sleep(0.1)
        assert await relay.overdue(300) == 1
        assert await relay.overdue(660) == 0
        assert loop.report()["outbox_relay"]["lag_over_seconds"] == 300
        rows = await rows_of(router, TENANT_A)
        assert all(row.published_at is None for row in rows.values())
        assert {row.last_error for row in rows.values()} <= {None, "ConnectionError"}
        assert max(row.attempts for row in rows.values()) >= 2  # it keeps trying
        # The row in front is the oldest of its appointment; what is behind it was never tried.
        assert all(rows[ids[-1]].attempts == 0 for ids in expected.values())

        queue.down = False
        clock.now += 60
        for _ in range(100):
            if all(row.published_at for row in (await rows_of(router, TENANT_A)).values()):
                break
        await until(lambda: loop.report()["outbox_relay"]["lag_over_seconds"] == 0, within=10)
    assert by_aggregate(await queue.drain()) == expected
    events = [
        (e["event"], e["level"])
        for e in log_events(capsys.readouterr().out)
        if e["event"].startswith("outbox_") and e["event"] != "outbox_published"
    ]
    assert events.count(("outbox_lag", "critical")) == 1
    assert events.count(("outbox_queue_failing", "error")) == 1
    assert events.index(("outbox_queue_recovered", "info")) > events.index(("outbox_lag", "critical"))
    assert events[-1] == ("outbox_lag_over", "info")


async def test_ac4_a_crash_between_send_and_mark_publishes_the_event_again_under_the_same_id(
    router: DbRouter, queue: Queue, new_relay: Callable[[], OutboxRelay]
) -> None:
    appointment = uuid7()
    first, second = await commit(router, TENANT_A, appointment), await commit(router, TENANT_A, appointment)

    def die() -> None:
        raise Crash

    queue.after_send = die
    with pytest.raises(Crash):
        await new_relay().publish_due(stopping=never)
    assert [each.event_id for each in await queue.drain()] == first  # sent
    rows = await rows_of(router, TENANT_A)
    assert [row.published_at for row in rows.values()] == [None, None]  # but not marked

    queue.after_send = lambda: None
    assert await new_relay().publish_due(stopping=never) == 2
    assert [each.event_id for each in await queue.drain()] == first + second
    assert rows[first[0]].idempotency_key == str(first[0])


async def test_relays_of_several_workers_share_the_tenants_and_send_each_row_once(
    router: DbRouter, queue: Queue, new_relay: Callable[[], OutboxRelay], settings: Settings
) -> None:
    for tenant_id in (TENANT_A, TENANT_B):
        await commit(router, tenant_id, *(uuid7() for _ in range(4)))
    counts = await asyncio.gather(*(new_relay().publish_due(stopping=never) for _ in range(3)))
    assert sum(counts) == 8
    assert len({each.event_id for each in await queue.drain()}) == 8

    # While another relay serves A, this one goes on to B. Its rows may already be referenced by a consumer
    # that was faster than a relay's commit (a foreign key takes FOR KEY SHARE); that must not stop it.
    await commit(router, TENANT_A, uuid7())
    [theirs] = await commit(router, TENANT_B, uuid7())
    async with UnitOfWork(router, context(TENANT_A)) as a, UnitOfWork(router, context(TENANT_B)) as b:
        key = f"outbox-relay:{settings.db_test_schema}:{TENANT_A}"
        taken = text("select pg_try_advisory_xact_lock(hashtextextended(:key, 0))")
        assert (await a.session.execute(taken, {"key": key})).scalar_one()
        referenced = select(OutboxEvent.id).where(OutboxEvent.id == theirs)
        await b.session.execute(referenced.with_for_update(read=True, key_share=True))
        assert await asyncio.wait_for(new_relay().publish_due(stopping=never), 8) == 1
    assert [each.event_id for each in await queue.drain()] == [theirs]


async def test_a_row_that_something_else_has_locked_is_waited_for_not_overtaken(
    router: DbRouter, queue: Queue, new_relay: Callable[[], OutboxRelay]
) -> None:
    """With SKIP LOCKED the second event of the appointment would go out first."""
    appointment = uuid7()
    first, second = await commit(router, TENANT_A, appointment), await commit(router, TENANT_A, appointment)
    async with UnitOfWork(router, context(TENANT_A)) as other:
        await change(other, first, attempts=3)
        running_pass = asyncio.create_task(new_relay().publish_due(stopping=never))
        await asyncio.sleep(2)
        assert not running_pass.done()
    assert await running_pass == 2
    assert [each.event_id for each in await queue.drain()] == first + second


async def test_a_visit_is_bounded_and_looks_behind_the_rows_that_are_held_back(
    router: DbRouter,
    queue: Queue,
    new_relay: Callable[[], OutboxRelay],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(relay_module, "BATCH_ROWS", 3)
    stuck, other = uuid7(), uuid7()
    held = await commit(router, TENANT_A, *[stuck] * 5)
    behind = await commit(router, TENANT_A, *[other] * 4)
    async with UnitOfWork(router, context(TENANT_A)) as uow:  # a newer release's event, not known here
        await change(uow, held[:1], event_version=9)
    relay = new_relay()
    assert [await relay.publish_due(stopping=never) for _ in range(3)] == [3, 1, 0]
    assert [each.event_id for each in await queue.drain()] == behind
    rows = await rows_of(router, TENANT_A)
    assert {row.id for row in rows.values() if row.published_at is None} == set(held)
    assert (rows[held[0]].last_error, rows[held[1]].last_error) == ("UnregisteredEventError", None)


async def test_a_tenant_whose_visit_fails_does_not_stop_the_others_and_is_tried_again(
    router: DbRouter,
    queue: Queue,
    clock: FakeClock,
    new_relay: Callable[[], OutboxRelay],
    capsys: pytest.CaptureFixture[str],
) -> None:
    [mine] = await commit(router, TENANT_A, uuid7(), due=timedelta(minutes=-1))  # so it is visited first
    [other] = await commit(router, TENANT_B, uuid7())
    engine = router.engine_for(POOLED_ROUTE).sync_engine

    def break_tenant_a(
        _conn: Connection, _cursor: object, statement: str, parameters: Any, *_: object
    ) -> None:
        if "FOR NO KEY UPDATE" in statement and any(str(value) == str(TENANT_A) for value in parameters):
            raise RuntimeError("row of +12025550150 is broken")

    event.listen(engine, "before_cursor_execute", break_tenant_a)
    relay = new_relay()
    assert [await relay.publish_due(stopping=never) for _ in range(3)] == [1, 0, 0]
    event.remove(engine, "before_cursor_execute", break_tenant_a)
    assert [each.event_id for each in await queue.drain()] == [other]
    clock.now += relay_module.TENANT_RETRY_S
    assert await relay.publish_due(stopping=never) == 1
    assert [each.event_id for each in await queue.drain()] == [mine]
    output = capsys.readouterr().out
    [line] = [e for e in log_events(output) if e["event"] == "outbox_relay_tenant_failed"]  # not every pass
    assert (line["level"], line["tenant_id"], line["error"]) == ("error", str(TENANT_A), "RuntimeError")
    assert "2025550150" not in output


async def test_the_worker_carries_a_committed_event_to_its_handler_and_stops_on_sigterm(
    router: DbRouter, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The worker's own wiring: its relay publishes into the queue that its poll loops read."""
    monkeypatch.setenv("LOCAL_OBJECT_DIR", str(tmp_path))
    monkeypatch.setenv("WORKER_HEALTH_PORT", str(free_port()))
    [event_id] = await commit(router, TENANT_A, uuid7())
    seen: list[tuple[UUID, int]] = []

    async def handler(envelope: Envelope, uow: UnitOfWork) -> None:
        visible = await uow.session.scalar(select(func.count()).select_from(OutboxEvent))
        seen.append((envelope.event_id, visible or 0))  # its own tenant's
        signal.raise_signal(signal.SIGTERM)

    settings = load_settings("worker", WorkerSettings)
    work = relay_and_consume(settings, [QUEUE], [relayed_to(handler)], router)
    assert await asyncio.wait_for(work, 60) == 0
    assert seen == [(event_id, 1)]
    [row] = (await rows_of(router, TENANT_A)).values()
    assert (row.published_at is not None, row.attempts) == (True, 1)
